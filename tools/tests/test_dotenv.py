"""Unit tests for ``tools.core._dotenv`` and consolidated caller integration."""

from __future__ import annotations

import builtins
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tools.core._dotenv import find_nearest_dotenv, load_dotenv_file

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestLoadDotenvFile:
    """Behavior tests for ``load_dotenv_file`` across all options."""

    def test_missing_file_is_noop(self, tmp_path: Path) -> None:
        load_dotenv_file(tmp_path / "does-not-exist.env")

    def test_directory_path_is_noop(self, tmp_path: Path) -> None:
        load_dotenv_file(tmp_path)

    def test_simple_key_value_and_equals_in_value(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "DOTENV_TEST_SIMPLE=hello\nDOTENV_TEST_EQ=a=b=c\n",
            encoding="utf-8",
        )
        monkeypatch.delenv("DOTENV_TEST_SIMPLE", raising=False)
        monkeypatch.delenv("DOTENV_TEST_EQ", raising=False)

        load_dotenv_file(env_file)

        assert os.environ.get("DOTENV_TEST_SIMPLE") == "hello"
        assert os.environ.get("DOTENV_TEST_EQ") == "a=b=c"

    def test_skips_blanks_comments_no_equals_and_empty_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "\n   \n# comment\nNO_EQUALS_HERE\n=missing_key\nDOTENV_TEST_OK=yes\n",
            encoding="utf-8",
        )
        monkeypatch.delenv("DOTENV_TEST_OK", raising=False)

        load_dotenv_file(env_file)

        assert os.environ.get("DOTENV_TEST_OK") == "yes"
        assert "" not in os.environ

    def test_does_not_overwrite_existing_env_var(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DOTENV_TEST_KEEP", "original")
        env_file = tmp_path / ".env"
        env_file.write_text("DOTENV_TEST_KEEP=overwritten\n", encoding="utf-8")

        load_dotenv_file(env_file)

        assert os.environ["DOTENV_TEST_KEEP"] == "original"

    def test_strips_matching_quotes_and_preserves_short_or_mismatched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            'DOTENV_Q_DOUBLE="double value"\n'
            "DOTENV_Q_SINGLE='single value'\n"
            'DOTENV_Q_EMPTY=""\n'
            'DOTENV_Q_ONE_DOUBLE="\n'
            "DOTENV_Q_ONE_SINGLE='\n"
            "DOTENV_Q_MISMATCH=\"mixed'\n",
            encoding="utf-8",
        )
        for key in (
            "DOTENV_Q_DOUBLE",
            "DOTENV_Q_SINGLE",
            "DOTENV_Q_EMPTY",
            "DOTENV_Q_ONE_DOUBLE",
            "DOTENV_Q_ONE_SINGLE",
            "DOTENV_Q_MISMATCH",
        ):
            monkeypatch.delenv(key, raising=False)

        load_dotenv_file(env_file)

        assert os.environ.get("DOTENV_Q_DOUBLE") == "double value"
        assert os.environ.get("DOTENV_Q_SINGLE") == "single value"
        assert os.environ.get("DOTENV_Q_EMPTY") == ""
        assert os.environ.get("DOTENV_Q_ONE_DOUBLE") == '"'
        assert os.environ.get("DOTENV_Q_ONE_SINGLE") == "'"
        assert os.environ.get("DOTENV_Q_MISMATCH") == "\"mixed'"

    def test_allow_export_true_strips_prefix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            'export DOTENV_EXP_1=alpha\nexport   DOTENV_EXP_2="beta"\n',
            encoding="utf-8",
        )
        monkeypatch.delenv("DOTENV_EXP_1", raising=False)
        monkeypatch.delenv("DOTENV_EXP_2", raising=False)

        load_dotenv_file(env_file, allow_export=True)

        assert os.environ.get("DOTENV_EXP_1") == "alpha"
        assert os.environ.get("DOTENV_EXP_2") == "beta"

    def test_allow_export_false_does_not_strip_export_prefix(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        raw_key = "export DOTENV_NOEXP"
        env_file = tmp_path / ".env"
        env_file.write_text(f"{raw_key}=alpha\n", encoding="utf-8")
        monkeypatch.delenv("DOTENV_NOEXP", raising=False)
        monkeypatch.delenv(raw_key, raising=False)

        load_dotenv_file(env_file, allow_export=False)

        assert "DOTENV_NOEXP" not in os.environ
        assert os.environ.get(raw_key) == "alpha"
        monkeypatch.delenv(raw_key, raising=False)

    def test_ignore_read_errors_controls_os_error_propagation(
        self, tmp_path: Path
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("DOTENV_ERR=1\n", encoding="utf-8")

        with (
            patch.object(Path, "read_text", side_effect=PermissionError("denied")),
            pytest.raises(PermissionError),
        ):
            load_dotenv_file(env_file, ignore_read_errors=False)

        with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            load_dotenv_file(env_file, ignore_read_errors=True)

    def test_encoding_errors_modes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_bytes(b"DOTENV_BYTES=ok\xff\n")

        monkeypatch.delenv("DOTENV_BYTES", raising=False)
        with pytest.raises(UnicodeDecodeError):
            load_dotenv_file(
                env_file, ignore_read_errors=False, encoding_errors="strict"
            )

        monkeypatch.delenv("DOTENV_BYTES", raising=False)
        load_dotenv_file(env_file, ignore_read_errors=True, encoding_errors="strict")
        assert "DOTENV_BYTES" not in os.environ

        monkeypatch.delenv("DOTENV_BYTES", raising=False)
        load_dotenv_file(env_file, encoding_errors="ignore")
        assert os.environ.get("DOTENV_BYTES") == "ok"

        monkeypatch.delenv("DOTENV_BYTES", raising=False)
        load_dotenv_file(env_file, encoding_errors="replace")
        assert os.environ.get("DOTENV_BYTES") == "ok\ufffd"


class TestFindNearestDotenv:
    """Behavior tests for ``find_nearest_dotenv``."""

    def test_finds_dotenv_in_start_directory(self, tmp_path: Path) -> None:
        dotenv = tmp_path / ".env"
        dotenv.write_text("A=1\n", encoding="utf-8")

        assert find_nearest_dotenv(tmp_path) == dotenv.resolve()

    def test_finds_dotenv_in_ancestor_directory(self, tmp_path: Path) -> None:
        dotenv = tmp_path / ".env"
        dotenv.write_text("A=1\n", encoding="utf-8")
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)

        assert find_nearest_dotenv(nested) == dotenv.resolve()

    def test_accepts_file_path_as_start(self, tmp_path: Path) -> None:
        dotenv = tmp_path / ".env"
        dotenv.write_text("A=1\n", encoding="utf-8")
        child_file = tmp_path / "sub" / "module.py"
        child_file.parent.mkdir(parents=True)
        child_file.write_text("", encoding="utf-8")

        assert find_nearest_dotenv(child_file) == dotenv.resolve()

    def test_respects_max_depth(self, tmp_path: Path) -> None:
        dotenv = tmp_path / ".env"
        dotenv.write_text("A=1\n", encoding="utf-8")
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)

        assert find_nearest_dotenv(nested, max_depth=2) is None
        assert find_nearest_dotenv(nested, max_depth=4) == dotenv.resolve()

    def test_ignores_directory_named_dotenv(self, tmp_path: Path) -> None:
        (tmp_path / ".env").mkdir()
        sub = tmp_path / "sub"
        sub.mkdir()

        assert find_nearest_dotenv(sub, max_depth=2) is None

    def test_returns_none_when_absent(self, tmp_path: Path) -> None:
        nested = tmp_path / "empty"
        nested.mkdir()

        assert find_nearest_dotenv(nested, max_depth=2) is None


class TestToolsCoreLazyExport:
    """Verify ``tools.core`` exposes dotenv helpers lazily."""

    def test_importing_tools_core_does_not_load_dotenv_module(self) -> None:
        script = "import sys, tools.core; " "print('tools.core._dotenv' in sys.modules)"
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            env=env,
            cwd=REPO_ROOT,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "False"

    def test_tools_core_exports_match_module_objects(self) -> None:
        import tools.core
        import tools.core._dotenv as dotenv_mod

        assert tools.core.load_dotenv_file is dotenv_mod.load_dotenv_file
        assert tools.core.find_nearest_dotenv is dotenv_mod.find_nearest_dotenv


class TestCallerIntegration:
    """Smoke tests confirming all consolidated callers load .env cleanly."""

    def test_model_bakeoff_and_bakeoff_tasks_load_dotenv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tools.llm import bakeoff_tasks, model_bakeoff

        assert model_bakeoff._load_dotenv is bakeoff_tasks._load_dotenv
        env_file = tmp_path / ".env"
        env_file.write_text("export DOTENV_BAKEOFF=ok\n", encoding="utf-8")
        monkeypatch.delenv("DOTENV_BAKEOFF", raising=False)

        model_bakeoff._load_dotenv(env_file)

        assert os.environ.get("DOTENV_BAKEOFF") == "ok"

    def test_run_local_concurrency_load_dotenv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tools.llm import run_local_concurrency

        env_file = tmp_path / ".env"
        env_file.write_text('export DOTENV_CONCURRENCY="ok"\n', encoding="utf-8")
        monkeypatch.delenv("DOTENV_CONCURRENCY", raising=False)

        run_local_concurrency._load_dotenv(env_file)

        assert os.environ.get("DOTENV_CONCURRENCY") == "ok"

    def test_run_deep_research_load_dotenv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        script_path = (
            REPO_ROOT / "agentic-workflows-v2" / "scripts" / "run_deep_research.py"
        )
        spec = importlib.util.spec_from_file_location("run_deep_research", script_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        env_file = tmp_path / ".env"
        env_file.write_text("export DOTENV_RESEARCH='ok'\n", encoding="utf-8")
        monkeypatch.delenv("DOTENV_RESEARCH", raising=False)

        module._load_dotenv(env_file)

        assert os.environ.get("DOTENV_RESEARCH") == "ok"

    def test_probe_config_fallback_without_python_dotenv(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tools.llm import probe_config

        env_file = tmp_path / ".env"
        env_file.write_bytes(b"DOTENV_PROBE_FALLBACK=val\xff\n")
        monkeypatch.delenv("DOTENV_PROBE_FALLBACK", raising=False)

        real_import = builtins.__import__

        def _block_dotenv(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "dotenv":
                raise ImportError("blocked for test")
            return real_import(name, *args, **kwargs)

        with (
            patch.object(probe_config, "find_nearest_dotenv", return_value=env_file),
            patch.object(builtins, "__import__", side_effect=_block_dotenv),
        ):
            probe_config._load_dotenv()

        assert os.environ.get("DOTENV_PROBE_FALLBACK") == "val\ufffd"
