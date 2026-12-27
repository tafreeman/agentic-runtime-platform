"""How the evaluators choose their judge model."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from agentic_v2_eval.adapters import LLMClientAdapter
from agentic_v2_eval.evaluators.pattern import PatternEvaluator
from agentic_v2_eval.evaluators.quality import COHERENCE, QualityEvaluator
from agentic_v2_eval.evaluators.standard import StandardEvaluator


class RecordingLLMClient:
    """Stands in for ``tools.llm.LLMClient`` and records the model it was sent."""

    def __init__(self) -> None:
        self.models: list[str] = []

    def generate_text(self, *, model_name: str, **_: Any) -> str:
        self.models.append(model_name)
        return "5"


def _pattern(client: Any, model: str | None) -> object:
    return PatternEvaluator(client).score_pattern(
        prompt_name="p",
        prompt_content="prompt",
        model_output="output",
        pattern="react",
        model=model,
    )


def _standard(client: Any, model: str | None) -> object:
    return StandardEvaluator(client).score_prompt(
        prompt_name="p", prompt_content="prompt", model=model
    )


def _quality(client: Any, model: str | None) -> object:
    return QualityEvaluator(client).evaluate(
        COHERENCE, inputs={}, output="output", model_override=model
    )


Score = Callable[[Any, str | None], object]
each_evaluator = pytest.mark.parametrize(
    "score", [_pattern, _standard, _quality], ids=["pattern", "standard", "quality"]
)


@each_evaluator
def test_no_judge_model_fails_before_calling_the_client(score: Score) -> None:
    llm = RecordingLLMClient()

    with pytest.raises(ValueError, match="No judge model given"):
        score(LLMClientAdapter(_llm_client_class=llm), None)

    assert llm.models == []


@each_evaluator
def test_client_default_model_is_the_judge(score: Score) -> None:
    llm = RecordingLLMClient()

    score(LLMClientAdapter(default_model="local:judge", _llm_client_class=llm), None)

    assert llm.models == ["local:judge"]


@each_evaluator
def test_explicit_model_beats_the_client_default(score: Score) -> None:
    llm = RecordingLLMClient()

    score(
        LLMClientAdapter(default_model="local:judge", _llm_client_class=llm),
        "local:other",
    )

    assert llm.models == ["local:other"]
