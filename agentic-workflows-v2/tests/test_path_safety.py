"""Tests for path safety helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_v2.settings import get_settings
from agentic_v2.utils import (
    resolve_prompt_path as exported_resolve_prompt_path,
)
from agentic_v2.utils import (
    validate_sandbox_path as exported_validate_sandbox_path,
)
from agentic_v2.utils.path_safety import (
    ensure_within_base,
    is_within_base,
    resolve_prompt_path,
    validate_sandbox_path,
)


class TestIsWithinBase:
    """Tests for is_within_base."""

    def test_child_path_is_within_base(self, tmp_path: Path) -> None:
        """A child file resolves as within the base directory."""
        child = tmp_path / "subdir" / "file.txt"
        child.parent.mkdir(parents=True, exist_ok=True)
        child.touch()
        assert is_within_base(child, tmp_path) is True

    def test_exact_base_path_is_within(self, tmp_path: Path) -> None:
        """The base directory itself is within itself."""
        assert is_within_base(tmp_path, tmp_path) is True

    def test_parent_traversal_rejected(self, tmp_path: Path) -> None:
        """../../etc/passwd is NOT within the base."""
        malicious = tmp_path / ".." / ".." / "etc" / "passwd"
        assert is_within_base(malicious, tmp_path) is False

    def test_relative_path_within_base(self, tmp_path: Path) -> None:
        """Relative path ./subdir/file.txt resolves correctly."""
        subdir = tmp_path / "subdir"
        subdir.mkdir()
        target = subdir / "file.txt"
        target.touch()
        # Use a path that includes a redundant "./" segment
        relative = tmp_path / "." / "subdir" / "file.txt"
        assert is_within_base(relative, tmp_path) is True

    def test_deeply_nested_traversal_rejected(self, tmp_path: Path) -> None:
        """./a/../../b/../../../etc is rejected."""
        nested = tmp_path / "a" / ".." / ".." / "b" / ".." / ".." / ".." / "etc"
        assert is_within_base(nested, tmp_path) is False

    def test_symlink_traversal_rejected(self, tmp_path: Path) -> None:
        """Symlink that escapes base is rejected (after resolve())."""
        # Create a target outside the base
        outside = tmp_path.parent / "outside_target"
        outside.mkdir(exist_ok=True)
        outside_file = outside / "secret.txt"
        outside_file.write_text("secret")

        # Create a symlink inside base pointing outside
        link = tmp_path / "escape_link"
        try:
            link.symlink_to(outside)
        except OSError:
            pytest.skip("Cannot create symlinks on this platform")

        secret_via_link = link / "secret.txt"
        assert is_within_base(secret_via_link, tmp_path) is False

        # Cleanup
        outside_file.unlink(missing_ok=True)
        outside.rmdir()

    def test_sibling_directory_rejected(self, tmp_path: Path) -> None:
        """A sibling directory is not within the base."""
        base = tmp_path / "project"
        base.mkdir()
        sibling = tmp_path / "other" / "file.txt"
        assert is_within_base(sibling, base) is False


class TestEnsureWithinBase:
    """Tests for ensure_within_base."""

    def test_valid_path_returns_resolved(self, tmp_path: Path) -> None:
        """Valid path returns a resolved Path object."""
        child = tmp_path / "sub" / "file.txt"
        child.parent.mkdir(parents=True, exist_ok=True)
        child.touch()

        result = ensure_within_base(child, tmp_path)
        assert isinstance(result, Path)
        assert result.is_absolute()
        assert result == child.resolve()

    def test_traversal_raises_value_error(self, tmp_path: Path) -> None:
        """Path traversal raises ValueError with descriptive message."""
        malicious = tmp_path / ".." / ".." / "etc" / "passwd"
        with pytest.raises(ValueError, match="Path escapes base directory"):
            ensure_within_base(malicious, tmp_path)

    def test_error_message_includes_original_path(self, tmp_path: Path) -> None:
        """The ValueError message includes the offending path."""
        bad_path = tmp_path / ".." / ".." / "secret"
        with pytest.raises(ValueError) as exc_info:
            ensure_within_base(bad_path, tmp_path)
        assert "secret" in str(exc_info.value)


class TestPathInputValidation:
    """Inputs rejected before any resolution is attempted."""

    @pytest.mark.parametrize("bad", ["", "   ", "\t"])
    def test_empty_or_blank_path_rejected(self, bad: str, tmp_path: Path) -> None:
        """An empty or whitespace-only path is not a path."""
        with pytest.raises(ValueError, match="must not be empty"):
            ensure_within_base(bad, tmp_path)
        with pytest.raises(ValueError, match="must not be empty"):
            is_within_base(bad, tmp_path)

    def test_null_byte_rejected(self, tmp_path: Path) -> None:
        """A null byte would truncate the path inside the C layer."""
        with pytest.raises(ValueError, match="null bytes"):
            ensure_within_base(str(tmp_path / "file\0.txt"), tmp_path)

    def test_leading_whitespace_is_preserved(self, tmp_path: Path) -> None:
        """Whitespace can be legal in a filename — validation must not strip it.

        Only a *leading* space is asserted: Windows silently drops
        trailing spaces when creating a file, so a trailing-space
        assertion would be testing the filesystem rather than this
        module.
        """
        spaced = tmp_path / " padded.txt"
        try:
            spaced.touch()
        except OSError:
            pytest.skip("Filesystem rejects leading whitespace in names")

        result = ensure_within_base(spaced, tmp_path)
        assert result.name.startswith(" ")


class TestResolvePromptPath:
    """Tests for resolve_prompt_path."""

    def test_reexported_from_utils_package(self) -> None:
        """resolve_prompt_path is re-exported from agentic_v2.utils."""
        assert exported_resolve_prompt_path is resolve_prompt_path

    @pytest.mark.parametrize("bad", ["", "   ", "\t", "\n"])
    def test_rejects_blank_strings(self, bad: str, tmp_path: Path) -> None:
        """Empty or whitespace-only prompt paths raise ValueError."""
        with pytest.raises(
            ValueError, match="Prompt path must not be empty or whitespace-only."
        ):
            resolve_prompt_path(bad, tmp_path)

    def test_rejects_null_bytes(self, tmp_path: Path) -> None:
        """Prompt paths containing null bytes raise ValueError."""
        with pytest.raises(
            ValueError, match="Prompt path must not contain null bytes."
        ):
            resolve_prompt_path("coder\0.md", tmp_path)

    def test_rejects_absolute_paths(self, tmp_path: Path) -> None:
        """Absolute prompt paths are rejected even when inside base_dir."""
        inside_file = tmp_path / "coder.md"
        inside_file.write_text("prompt", encoding="utf-8")
        outside_file = tmp_path.parent / "secret.md"

        with pytest.raises(ValueError, match="Prompt path must be relative"):
            resolve_prompt_path(str(inside_file), tmp_path)
        with pytest.raises(ValueError, match="Prompt path must be relative"):
            resolve_prompt_path(str(outside_file), tmp_path)

    @pytest.mark.parametrize(
        "traversal",
        ["../secret.md", "nested/../coder.md", "../../etc/passwd"],
    )
    def test_rejects_parent_traversal(self, traversal: str, tmp_path: Path) -> None:
        """Prompt paths containing '..' parts raise ValueError."""
        with pytest.raises(
            ValueError, match="Prompt path must not contain parent traversal"
        ):
            resolve_prompt_path(traversal, tmp_path)

    def test_rejects_symlink_escape(self, tmp_path: Path) -> None:
        """A symlink inside base_dir pointing outside raises ValueError."""
        prompts_dir = tmp_path / "prompts"
        prompts_dir.mkdir()
        outside_file = tmp_path / "secret.md"
        outside_file.write_text("secret", encoding="utf-8")

        link = prompts_dir / "escape.md"
        try:
            link.symlink_to(outside_file)
        except OSError:
            pytest.skip("Cannot create symlinks on this platform")

        with pytest.raises(ValueError, match="Path escapes base directory"):
            resolve_prompt_path("escape.md", prompts_dir)

    @pytest.mark.parametrize("base_ref", [".", "./"])
    def test_rejects_base_directory_equality(
        self, base_ref: str, tmp_path: Path
    ) -> None:
        """Paths that resolve to base_dir itself raise ValueError."""
        with pytest.raises(
            ValueError,
            match="Prompt path must reference a file inside prompts directory",
        ):
            resolve_prompt_path(base_ref, tmp_path)

    def test_resolves_valid_top_level_and_nested_paths(self, tmp_path: Path) -> None:
        """Valid relative top-level and nested prompt paths resolve inside base_dir."""
        nested = tmp_path / "judges" / "plan_judge_verification.md"
        nested.parent.mkdir(parents=True)
        nested.write_text("Nested prompt", encoding="utf-8")

        resolved_nested = resolve_prompt_path(
            "judges/plan_judge_verification.md", tmp_path
        )
        assert isinstance(resolved_nested, Path)
        assert resolved_nested == nested.resolve()

        resolved_future = resolve_prompt_path("judges/future_prompt.md", tmp_path)
        assert resolved_future == (tmp_path / "judges" / "future_prompt.md").resolve()


class TestValidateSandboxPath:
    """Tests for validate_sandbox_path."""

    def test_reexported_from_utils_package(self) -> None:
        """validate_sandbox_path is re-exported from agentic_v2.utils."""
        assert exported_validate_sandbox_path is validate_sandbox_path

    def test_valid_path_with_explicit_base_dir(self, tmp_path: Path) -> None:
        """Valid path inside explicit base_dir returns (resolved_path, base_dir)."""
        target = tmp_path / "nested" / "file.txt"
        target.parent.mkdir(parents=True)
        target.write_text("ok", encoding="utf-8")

        resolved, active_base = validate_sandbox_path(target, base_dir=str(tmp_path))
        assert resolved == target.resolve()
        assert active_base == str(tmp_path)

    def test_escaping_path_with_explicit_base_dir_raises(self, tmp_path: Path) -> None:
        """Escaping path raises ValueError from ensure_within_base."""
        outside = tmp_path / ".." / "escape.txt"
        with pytest.raises(ValueError, match="Path escapes base directory"):
            validate_sandbox_path(outside, base_dir=str(tmp_path))

    @pytest.mark.parametrize("empty_base", [None, ""])
    def test_explicit_empty_base_fails_closed_even_when_settings_set(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        empty_base: str | None,
    ) -> None:
        """Explicit None/'' base_dir fails closed without falling back to settings."""
        monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
        get_settings.cache_clear()
        try:
            with pytest.raises(ValueError, match="custom empty root error"):
                validate_sandbox_path(
                    tmp_path / "file.txt",
                    base_dir=empty_base,
                    empty_base_error="custom empty root error",
                )
        finally:
            get_settings.cache_clear()

    def test_omitted_base_dir_reads_settings_at_call_time(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When base_dir is omitted, AGENTIC_FILE_BASE_DIR is read from settings."""
        monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(tmp_path))
        get_settings.cache_clear()
        try:
            target = tmp_path / "inside.txt"
            resolved, active_base = validate_sandbox_path(str(target))
            assert resolved == target.resolve()
            assert active_base == str(tmp_path)
        finally:
            get_settings.cache_clear()

    def test_omitted_base_dir_fails_closed_when_settings_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When base_dir is omitted and settings are unset, raises empty_base_error."""
        monkeypatch.delenv("AGENTIC_FILE_BASE_DIR", raising=False)
        get_settings.cache_clear()
        try:
            with pytest.raises(ValueError, match="AGENTIC_FILE_BASE_DIR must be set"):
                validate_sandbox_path(tmp_path / "inside.txt")
            with pytest.raises(ValueError, match="tools require sandbox root"):
                validate_sandbox_path(
                    tmp_path / "inside.txt",
                    empty_base_error="tools require sandbox root",
                )
        finally:
            get_settings.cache_clear()
