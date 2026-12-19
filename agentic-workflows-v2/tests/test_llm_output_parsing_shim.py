"""The old ``agentic_v2.engine.llm_output_parsing`` path re-exports the moved parser."""

from __future__ import annotations

import pytest

from agentic_v2 import llm_output_parsing as new
from agentic_v2.engine import llm_output_parsing as old


@pytest.mark.parametrize("name", old.__all__)
def test_old_path_exposes_the_same_object(name: str) -> None:
    assert getattr(old, name) is getattr(new, name)
