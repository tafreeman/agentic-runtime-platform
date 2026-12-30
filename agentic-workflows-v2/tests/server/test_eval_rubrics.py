"""Route tests for GET /api/eval/rubrics (registered workflow rubrics)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentic_v2.server.routes import evaluation_routes


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(evaluation_routes.router, prefix="/api")
    return TestClient(app)


class TestListEvaluationRubrics:
    def test_lists_registered_rubrics_from_bundled_workflows(self) -> None:
        client = _make_client()
        response = client.get("/api/eval/rubrics")

        assert response.status_code == 200
        payload = response.json()
        assert "rubrics" in payload
        ids = {item["id"] for item in payload["rubrics"]}
        assert "code_review_v1" in ids
        assert "bug_resolution_v1" in ids
        for item in payload["rubrics"]:
            assert item["id"]
            assert item["label"]

    def test_helper_discovers_deduplicates_and_skips_invalid_files(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "alpha.yaml").write_text(
            "name: alpha_flow\nevaluation:\n  rubric_id: alpha_v1\n",
            encoding="utf-8",
        )
        (tmp_path / "beta.yml").write_text(
            "name: beta_flow\nevaluation:\n  rubric_id: beta_v1\n",
            encoding="utf-8",
        )
        (tmp_path / "duplicate.yaml").write_text(
            "name: dup_flow\nevaluation:\n  rubric_id: alpha_v1\n",
            encoding="utf-8",
        )
        (tmp_path / "no_eval.yaml").write_text(
            "name: plain_flow\nsteps: []\n",
            encoding="utf-8",
        )
        (tmp_path / "broken.yaml").write_text(
            "evaluation: [unterminated\n",
            encoding="utf-8",
        )
        (tmp_path / "README.md").write_text("# ignore\n", encoding="utf-8")

        rubrics = evaluation_routes._list_registered_rubrics(definitions_dir=tmp_path)

        assert [r.id for r in rubrics] == ["alpha_v1", "beta_v1"]
        assert rubrics[0].workflow == "alpha_flow"
        assert rubrics[0].label == "alpha_v1 (alpha_flow)"
        assert rubrics[1].workflow == "beta_flow"

    def test_helper_returns_empty_for_missing_directory(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist"
        assert evaluation_routes._list_registered_rubrics(definitions_dir=missing) == []
