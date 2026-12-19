"""The provider helpers live in ``agentic_v2.models``; the old path re-exports them."""

from __future__ import annotations

from agentic_v2.langchain import model_utils as old_path
from agentic_v2.models import model_utils as new_path


def test_old_path_exports_are_the_new_objects() -> None:
    assert old_path.__all__
    for name in old_path.__all__:
        assert getattr(old_path, name) is getattr(new_path, name), name
