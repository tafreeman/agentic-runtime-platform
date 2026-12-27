"""SQLite sidecar metadata index for :class:`RunLogger`.

Stores one lightweight metadata row per JSON run file in a tenant-scoped
SQLite database (``.run_index.sqlite3``) so dashboard listings, summary
aggregations, and ``run_id`` lookups avoid parsing full step payloads on
warm reads.

Full JSON run files on disk remain the canonical source of truth:
- Reconciliation compares ``os.scandir()`` filenames, ``st_mtime_ns``, and
  ``st_size`` against indexed rows and parses only new or modified files.
- Non-run JSON artifacts (missing string ``status`` or ``workflow_name``)
  and unreadable/corrupt JSON files are recorded with ``is_valid_run = 0``
  so they are not re-parsed on every poll.
- If the SQLite index file is missing, unreadable, or corrupt, it is
  automatically deleted and rebuilt from the JSON files on disk.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

INDEX_FILENAME = ".run_index.sqlite3"
_SCHEMA_VERSION = 1
_BUSY_TIMEOUT_MS = 5000
_CONNECT_TIMEOUT_S = 5.0
_JSON_SUFFIX = ".json"

_T = TypeVar("_T")

_CREATE_SCHEMA_SQL = """\
CREATE TABLE IF NOT EXISTS runs (
    file_path         TEXT PRIMARY KEY,
    filename          TEXT NOT NULL,
    mtime_ns          INTEGER NOT NULL,
    file_size         INTEGER NOT NULL,
    is_valid_run      INTEGER NOT NULL,
    run_id            TEXT,
    workflow_name     TEXT,
    status            TEXT,
    success_rate      REAL,
    total_duration_ms REAL,
    step_count        INTEGER,
    failed_step_count INTEGER,
    start_time        TEXT,
    start_epoch       REAL,
    end_time          TEXT,
    evaluation_score  REAL,
    evaluation_grade  TEXT,
    total_tokens      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_runs_run_id
    ON runs (run_id);
CREATE INDEX IF NOT EXISTS idx_runs_valid_workflow_filename
    ON runs (is_valid_run, workflow_name, filename DESC, file_path DESC);
CREATE INDEX IF NOT EXISTS idx_runs_valid_filename
    ON runs (is_valid_run, filename DESC, file_path DESC);
"""

_UPSERT_SQL = """\
INSERT OR REPLACE INTO runs (
    file_path,
    filename,
    mtime_ns,
    file_size,
    is_valid_run,
    run_id,
    workflow_name,
    status,
    success_rate,
    total_duration_ms,
    step_count,
    failed_step_count,
    start_time,
    start_epoch,
    end_time,
    evaluation_score,
    evaluation_grade,
    total_tokens
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _as_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _parse_start_epoch(start_raw: str | None) -> float | None:
    if not start_raw:
        return None
    try:
        dt = datetime.fromisoformat(start_raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _sum_step_tokens(steps: Any) -> int:
    if not isinstance(steps, list):
        return 0
    total = 0
    for step in steps:
        if not isinstance(step, dict):
            continue
        tokens = step.get("tokens_used")
        if isinstance(tokens, int) and not isinstance(tokens, bool):
            total += tokens
    return total


def extract_run_metadata(record: Any) -> dict[str, Any]:
    """Extract lightweight indexed metadata from a parsed JSON record."""
    if not isinstance(record, dict):
        return {
            "is_valid_run": 0,
            "run_id": None,
            "workflow_name": None,
            "status": None,
            "success_rate": None,
            "total_duration_ms": None,
            "step_count": None,
            "failed_step_count": None,
            "start_time": None,
            "start_epoch": None,
            "end_time": None,
            "evaluation_score": None,
            "evaluation_grade": None,
            "total_tokens": 0,
        }

    raw_run_id = record.get("run_id")
    run_id = raw_run_id if isinstance(raw_run_id, str) else None

    raw_workflow = record.get("workflow_name")
    workflow_name = raw_workflow if isinstance(raw_workflow, str) else None

    raw_status = record.get("status")
    status = raw_status if isinstance(raw_status, str) else None

    is_valid_run = 1 if (workflow_name is not None and status is not None) else 0

    raw_start = record.get("start_time")
    start_time = raw_start if isinstance(raw_start, str) else None
    raw_end = record.get("end_time")
    end_time = raw_end if isinstance(raw_end, str) else None

    extra = record.get("extra")
    evaluation = extra.get("evaluation") if isinstance(extra, dict) else None
    evaluation_score = (
        _as_float(evaluation.get("weighted_score"))
        if isinstance(evaluation, dict)
        else None
    )
    raw_grade = evaluation.get("grade") if isinstance(evaluation, dict) else None
    evaluation_grade = raw_grade if isinstance(raw_grade, str) else None

    return {
        "is_valid_run": is_valid_run,
        "run_id": run_id,
        "workflow_name": workflow_name,
        "status": status,
        "success_rate": _as_float(record.get("success_rate")),
        "total_duration_ms": _as_float(record.get("total_duration_ms")),
        "step_count": _as_int(record.get("step_count")),
        "failed_step_count": _as_int(record.get("failed_step_count")),
        "start_time": start_time,
        "start_epoch": _parse_start_epoch(start_time),
        "end_time": end_time,
        "evaluation_score": evaluation_score,
        "evaluation_grade": evaluation_grade,
        "total_tokens": _sum_step_tokens(record.get("steps")),
    }


def _metadata_row_tuple(
    file_path: str,
    filename: str,
    mtime_ns: int,
    file_size: int,
    meta: dict[str, Any],
) -> tuple[Any, ...]:
    return (
        file_path,
        filename,
        mtime_ns,
        file_size,
        meta["is_valid_run"],
        meta["run_id"],
        meta["workflow_name"],
        meta["status"],
        meta["success_rate"],
        meta["total_duration_ms"],
        meta["step_count"],
        meta["failed_step_count"],
        meta["start_time"],
        meta["start_epoch"],
        meta["end_time"],
        meta["evaluation_score"],
        meta["evaluation_grade"],
        meta["total_tokens"],
    )


def _is_transient_lock_error(exc: sqlite3.DatabaseError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _scan_json_files(search_dirs: list[Path]) -> dict[str, tuple[str, int, int]]:
    """Return ``{file_path: (filename, mtime_ns, file_size)}`` across dirs."""
    found: dict[str, tuple[str, int, int]] = {}
    for directory in search_dirs:
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if not entry.name.endswith(_JSON_SUFFIX):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                    except OSError:
                        continue
                    found[entry.path] = (entry.name, st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return found


class RunMetadataIndex:
    """Tenant-scoped SQLite sidecar index for run metadata queries."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=_CONNECT_TIMEOUT_S)
        conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS}")
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        row = conn.execute("PRAGMA user_version").fetchone()
        version = int(row[0]) if row else 0
        if version == _SCHEMA_VERSION:
            return
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        if version != 0:
            conn.execute("DROP TABLE IF EXISTS runs")
        conn.executescript(_CREATE_SCHEMA_SQL)
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        conn.commit()

    def _reset_database(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{self._db_path}{suffix}")
            try:
                candidate.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug(
                    "Could not unlink %s during index reset: %s", candidate, exc
                )

    def _run_with_recovery(self, operation: Callable[[sqlite3.Connection], _T]) -> _T:
        """Execute *operation* against SQLite, rebuilding once on corruption."""
        for attempt in range(2):
            conn: sqlite3.Connection | None = None
            try:
                conn = self._connect()
                self._ensure_schema(conn)
                return operation(conn)
            except sqlite3.DatabaseError as exc:
                if _is_transient_lock_error(exc) or attempt > 0:
                    raise
                logger.warning(
                    "Run metadata index %s is unreadable or corrupt (%s); rebuilding",
                    self._db_path,
                    exc,
                )
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
                    conn = None
                self._reset_database()
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
        raise RuntimeError(
            "Unreachable: recovery loop exited without returning"
        )  # pragma: no cover

    def _reconcile_conn(
        self,
        conn: sqlite3.Connection,
        search_dirs: list[Path],
        loader: Callable[[Path], dict[str, Any]],
    ) -> None:
        disk_files = _scan_json_files(search_dirs)
        indexed: dict[str, tuple[int, int]] = {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT file_path, mtime_ns, file_size FROM runs")
        }

        removed = [(fp,) for fp in indexed if fp not in disk_files]
        to_upsert: list[tuple[Any, ...]] = []
        for fp, (filename, mtime_ns, file_size) in disk_files.items():
            if indexed.get(fp) == (mtime_ns, file_size):
                continue
            try:
                record = loader(Path(fp))
            except Exception as exc:
                logger.warning("Failed to load run %s: %s", filename, exc)
                meta = extract_run_metadata(None)
            else:
                meta = extract_run_metadata(record)
            to_upsert.append(
                _metadata_row_tuple(fp, filename, mtime_ns, file_size, meta)
            )

        if not removed and not to_upsert:
            return

        with conn:
            if removed:
                conn.executemany("DELETE FROM runs WHERE file_path = ?", removed)
            if to_upsert:
                conn.executemany(_UPSERT_SQL, to_upsert)

    def upsert_record(
        self,
        path: Path,
        record: dict[str, Any],
        *,
        create_if_missing: bool = False,
    ) -> None:
        """Insert or update the index row for a freshly written run file.

        When ``create_if_missing`` is ``False`` (the default), this is a no-op
        until the sidecar database has been created by a query.  Write-only
        directories (such as ``scripts/eval_gate.py --log-dir``) therefore
        remain JSON-only, while queried directories stay incrementally updated
        on every ``log()`` and ``annotate_run()``.
        """
        if not create_if_missing and not self._db_path.exists():
            return
        try:
            st = path.stat()
        except OSError as exc:
            logger.debug("Skipping index upsert for %s (stat failed): %s", path, exc)
            return

        row = _metadata_row_tuple(
            str(path),
            path.name,
            st.st_mtime_ns,
            st.st_size,
            extract_run_metadata(record),
        )

        def _op(conn: sqlite3.Connection) -> None:
            with conn:
                conn.execute(_UPSERT_SQL, row)

        self._run_with_recovery(_op)

    def summary(
        self,
        search_dirs: list[Path],
        loader: Callable[[Path], dict[str, Any]],
        *,
        workflow_name: str | None = None,
        cutoff_epoch: float,
    ) -> dict[str, Any]:
        """Compute aggregate statistics over indexed valid runs."""

        def _op(conn: sqlite3.Connection) -> dict[str, Any]:
            self._reconcile_conn(conn, search_dirs, loader)
            if workflow_name is not None:
                agg_row = conn.execute(
                    """
                    SELECT
                        COUNT(*),
                        COALESCE(SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0),
                        AVG(total_duration_ms),
                        COALESCE(
                            SUM(
                                CASE
                                    WHEN start_epoch IS NOT NULL AND start_epoch >= ?
                                    THEN total_tokens
                                    ELSE 0
                                END
                            ),
                            0
                        )
                    FROM runs
                    WHERE is_valid_run = 1 AND workflow_name = ?
                    """,
                    (cutoff_epoch, workflow_name),
                ).fetchone()
                workflows = [workflow_name] if agg_row and int(agg_row[0]) > 0 else []
            else:
                agg_row = conn.execute(
                    """
                    SELECT
                        COUNT(*),
                        COALESCE(SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0),
                        AVG(total_duration_ms),
                        COALESCE(
                            SUM(
                                CASE
                                    WHEN start_epoch IS NOT NULL AND start_epoch >= ?
                                    THEN total_tokens
                                    ELSE 0
                                END
                            ),
                            0
                        )
                    FROM runs
                    WHERE is_valid_run = 1
                    """,
                    (cutoff_epoch,),
                ).fetchone()
                workflows = [str(r[0]) for r in conn.execute("""
                        SELECT DISTINCT workflow_name
                        FROM runs
                        WHERE is_valid_run = 1
                        ORDER BY workflow_name ASC
                        """)]

            if not agg_row or int(agg_row[0]) == 0:
                return {"total_runs": 0}

            return {
                "total_runs": int(agg_row[0]),
                "success": int(agg_row[1]),
                "failed": int(agg_row[2]),
                "avg_duration_ms": (
                    float(agg_row[3]) if agg_row[3] is not None else None
                ),
                "workflows": workflows,
                "tokens_30d": int(agg_row[4]),
            }

        return self._run_with_recovery(_op)

    def list_summaries(
        self,
        search_dirs: list[Path],
        loader: Callable[[Path], dict[str, Any]],
        *,
        workflow_name: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return lightweight run summary dicts ordered newest-first."""

        def _op(conn: sqlite3.Connection) -> list[dict[str, Any]]:
            self._reconcile_conn(conn, search_dirs, loader)
            sql = """
                SELECT
                    filename,
                    run_id,
                    workflow_name,
                    status,
                    success_rate,
                    total_duration_ms,
                    step_count,
                    failed_step_count,
                    start_time,
                    end_time,
                    evaluation_score,
                    evaluation_grade
                FROM runs
                WHERE is_valid_run = 1
            """
            params: list[Any] = []
            if workflow_name is not None:
                sql += " AND workflow_name = ?"
                params.append(workflow_name)
            sql += " ORDER BY filename DESC, file_path DESC"
            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)

            rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "filename": row[0],
                    "run_id": row[1],
                    "workflow_name": row[2],
                    "status": row[3],
                    "success_rate": row[4],
                    "total_duration_ms": row[5],
                    "step_count": row[6],
                    "failed_step_count": row[7],
                    "start_time": row[8],
                    "end_time": row[9],
                    "evaluation_score": row[10],
                    "evaluation_grade": row[11],
                }
                for row in rows
            ]

        return self._run_with_recovery(_op)

    def resolve_by_run_id(
        self,
        search_dirs: list[Path],
        loader: Callable[[Path], dict[str, Any]],
        run_id_candidates: set[str],
    ) -> Path | None:
        """Resolve a logical ``run_id`` to its on-disk JSON file path."""
        if not run_id_candidates:
            return None

        ordered_candidates = sorted(run_id_candidates)
        first = ordered_candidates[0]
        second = ordered_candidates[1] if len(ordered_candidates) > 1 else first

        def _query_row(conn: sqlite3.Connection) -> tuple[str, int, int] | None:
            row = conn.execute(
                """
                SELECT file_path, mtime_ns, file_size
                FROM runs
                WHERE run_id = ? OR run_id = ?
                ORDER BY filename DESC, file_path DESC
                LIMIT 1
                """,
                (first, second),
            ).fetchone()
            if not row:
                return None
            return (str(row[0]), int(row[1]), int(row[2]))

        allowed_dirs = {str(d) for d in search_dirs}

        def _op(conn: sqlite3.Connection) -> Path | None:
            # Fast path: O(log N) indexed lookup verified against the single
            # matched file's stat metadata, avoiding a full directory scan on
            # warm lookups.
            row = _query_row(conn)
            if row is not None:
                candidate = Path(row[0])
                if str(candidate.parent) in allowed_dirs:
                    try:
                        st = candidate.stat()
                    except OSError:
                        st = None
                    if (
                        st is not None
                        and st.st_mtime_ns == row[1]
                        and st.st_size == row[2]
                        and candidate.is_file()
                    ):
                        return candidate

            # Cache miss or stale entry: reconcile against disk and retry once.
            self._reconcile_conn(conn, search_dirs, loader)
            row = _query_row(conn)
            if row is None:
                return None
            resolved = Path(row[0])
            return resolved if resolved.is_file() else None

        return self._run_with_recovery(_op)
