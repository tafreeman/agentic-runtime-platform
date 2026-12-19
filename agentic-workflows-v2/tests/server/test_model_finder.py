import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentic_v2.server.routes.model_finder import (
    HardwareOverrideRequest,
    SystemProfile,
    get_system_profile,
    score_model,
    sorted_candidates,
)
from tests._server_test_helpers import make_configured_app


def _profile(ram_gb: float) -> SystemProfile:
    return SystemProfile(
        os="test",
        architecture="x86_64",
        cpu_name="Test CPU",
        cpu_cores_logical=8,
        cpu_max_mhz=3200,
        ram_gb=ram_gb,
        estimated_cinebench_r23_multi=15000,
        estimated_tokens_per_second_7b_q4=8.0,
        performance_tier="mainstream",
        notes=[],
    )


def test_sorted_candidates_defaults_to_downloads_then_metadata() -> None:
    models = sorted_candidates(_profile(32), "swe", "downloads")

    assert models[0].downloads >= models[1].downloads
    assert all("swe" in model.categories for model in models)


def test_fit_score_marks_underpowered_profile_as_not_runnable() -> None:
    model = sorted_candidates(_profile(4), "biomed", "downloads")[0]
    fit_score, runnable, reason = score_model(model, _profile(4))

    assert fit_score < 60
    assert runnable is False
    assert "below minimum" in reason


def test_fit_sort_promotes_best_local_fit() -> None:
    models = sorted_candidates(_profile(8), "all", "fit")

    assert models[0].fit_score >= models[-1].fit_score


class TestHardwareOverrideParsing:
    """Malformed hardware-override values must degrade, never crash the probe."""

    @pytest.fixture(autouse=True)
    def _fresh_profile_cache(self):
        """get_system_profile is lru_cache(maxsize=1)-d; isolate every test."""
        get_system_profile.cache_clear()
        yield
        get_system_profile.cache_clear()

    @staticmethod
    def _install_override(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
    ) -> None:
        override = tmp_path / "hardware_override.yaml"
        override.write_text(body, encoding="utf-8")
        monkeypatch.setenv("HARDWARE_OVERRIDE_PATH", str(override))

    def test_malformed_system_tops_falls_back_to_accelerator_total(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators:
  - kind: gpu
    name: Test GPU
    tops: 40
    memory_gb: 16
system_tops: not-a-number
""",
        )

        profile = get_system_profile()

        # ValueError path: the unparseable override is ignored and the
        # computed accelerator total wins.
        assert profile.system_tops == 40.0

    def test_boolean_system_tops_falls_back_to_accelerator_total(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # bool is an int subclass (float(True) == 1.0), so without an explicit
        # guard a YAML `system_tops: true` would silently mean 1.0 TOPS.
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators:
  - kind: gpu
    name: Test GPU
    tops: 40
    memory_gb: 16
system_tops: true
""",
        )

        profile = get_system_profile()

        assert profile.system_tops == 40.0

    def test_mapping_system_tops_without_accelerators_yields_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A YAML mapping raises TypeError in float(); with no accelerators
        # (explicit empty list keeps the test off the live hardware probes)
        # there is no computed total either, so the field stays None.
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators: []
system_tops:
  nested: true
""",
        )

        profile = get_system_profile()

        assert profile.system_tops is None

    def test_numeric_string_system_tops_is_honored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators: []
system_tops: "45.5"
""",
        )

        profile = get_system_profile()

        assert profile.system_tops == 45.5

    def test_recommendations_route_degrades_on_malformed_override(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The route serves recommendations instead of 500ing on bad config."""
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators: []
system_tops: definitely-not-a-number
""",
        )

        response = client.get("/api/model-finder/recommendations")

        assert response.status_code == 200
        payload = response.json()
        assert payload["profile"]["system_tops"] is None
        assert payload["models"]

    def test_legacy_negative_accelerator_override_degrades(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Pre-bounds override files may persist negative accelerator values.

        Accelerator now rejects negatives at the API boundary (ge=0), so
        the loader must degrade those persisted fields to None instead
        of letting ValidationError 500 the profile/recommendations
        routes.
        """
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators:
  - kind: gpu
    name: Legacy GPU
    memory_gb: -8
    tops: -40
""",
        )

        profile_response = client.get("/api/model-finder/profile")

        assert profile_response.status_code == 200
        accelerators = profile_response.json()["accelerators"]
        assert len(accelerators) == 1
        assert accelerators[0]["name"] == "Legacy GPU"
        assert accelerators[0]["memory_gb"] is None
        assert accelerators[0]["tops"] is None

    def test_legacy_negative_scalar_override_is_inert_everywhere(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A bad persisted scalar must be ignored by BOTH consumers.

        Before the loader-side sanitizer, a pre-bounds ``ram_gb: -4`` made
        GET /profile-override report ``override: null`` while
        get_system_profile() still consumed -4 for fit scoring — the
        override looked unset but silently corrupted recommendations.
        """
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: -4
accelerators: []
""",
        )

        profile = client.get("/api/model-finder/profile")
        assert profile.status_code == 200
        # The bad field falls back to the live probe (which may report 0.0
        # in CI where psutil is absent, but never the persisted negative);
        # the good field still applies.
        assert profile.json()["ram_gb"] >= 0
        assert profile.json()["cpu_cores_logical"] == 8

        state = client.get("/api/model-finder/profile-override")
        assert state.status_code == 200
        override = state.json()["override"]
        # Consistent story: the surviving field is reported, the bad one
        # is gone — not the all-or-nothing null of the unsanitized path.
        assert override is not None
        assert override["cpu_cores_logical"] == 8
        assert override["ram_gb"] is None

    def test_boolean_accelerator_yaml_override_degrades(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A persisted boolean tops must degrade to None, not claim 1.0 TOPS."""
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators:
  - kind: npu
    name: Bool NPU
    tops: true
""",
        )

        response = client.get("/api/model-finder/profile")

        assert response.status_code == 200
        payload = response.json()
        assert payload["accelerators"][0]["tops"] is None
        assert payload["system_tops"] is None

    @pytest.mark.parametrize(
        "line",
        [
            "cpu_max_mhz: .inf",
            "cpu_max_mhz: 1e400",
            "ram_gb: .nan",
            "ram_gb: .inf",
            "system_tops: .inf",
        ],
    )
    def test_non_finite_scalar_override_is_inert(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        line: str,
    ) -> None:
        """A persisted inf/nan used to 500 /profile until the file was deleted."""
        self._install_override(
            tmp_path, monkeypatch, f"cpu_cores_logical: 8\n{line}\naccelerators: []\n"
        )

        profile = client.get("/api/model-finder/profile")

        assert profile.status_code == 200
        payload = profile.json()
        assert payload["cpu_cores_logical"] == 8
        assert math.isfinite(payload["ram_gb"])
        for field in ("cpu_max_mhz", "system_tops"):
            assert payload[field] is None or math.isfinite(payload[field])
        state = client.get("/api/model-finder/profile-override")
        assert state.status_code == 200
        field = line.split(":", 1)[0]
        assert state.json()["override"][field] is None

    def test_non_finite_accelerator_override_is_inert(
        self,
        client: TestClient,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._install_override(
            tmp_path,
            monkeypatch,
            """
cpu_cores_logical: 8
ram_gb: 32
accelerators:
  - kind: npu
    name: Inf NPU
    tops: .inf
    memory_gb: .nan
""",
        )

        response = client.get("/api/model-finder/profile")

        assert response.status_code == 200
        payload = response.json()
        assert payload["accelerators"][0]["tops"] is None
        assert payload["accelerators"][0]["memory_gb"] is None
        assert payload["system_tops"] is None

    @pytest.mark.parametrize(
        "payload",
        [
            {"cpu_max_mhz": math.inf},
            {"ram_gb": math.nan},
            {"system_tops": math.inf},
            {"accelerators": [{"kind": "gpu", "name": "g", "memory_gb": math.inf}]},
            {"accelerators": [{"kind": "npu", "name": "n", "tops": math.nan}]},
        ],
    )
    def test_override_request_rejects_non_finite_values(
        self, payload: dict[str, object]
    ) -> None:
        """The API model refuses inf/nan instead of persisting them."""
        with pytest.raises(ValidationError):
            HardwareOverrideRequest.model_validate(payload)

    def test_put_with_infinity_persists_nothing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A JSON ``Infinity`` used to be written to disk and 500 /profile after.

        The PUT itself still gets a 500 rather than a 422: FastAPI's default
        validation handler cannot JSON-encode the ``inf`` it echoes back. That
        is app-wide and tracked separately; what matters here is that nothing
        reaches the override file.
        """
        override = tmp_path / "hardware_override.yaml"
        monkeypatch.setenv("HARDWARE_OVERRIDE_PATH", str(override))
        client = TestClient(make_configured_app(), raise_server_exceptions=False)

        response = client.put(
            "/api/model-finder/profile-override",
            content='{"cpu_max_mhz": Infinity}',
            headers={"content-type": "application/json"},
        )

        assert response.status_code != 200
        assert not override.exists()
        assert client.get("/api/model-finder/profile").status_code == 200
