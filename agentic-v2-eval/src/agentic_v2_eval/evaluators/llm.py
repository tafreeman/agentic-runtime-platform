"""LLM-as-judge evaluator using choice-anchored rubrics.

Sends a templated prompt to an LLM, then extracts a discrete score by
matching the response against a set of predefined :class:`Choice` labels.
Registered as ``"llm"`` in the :class:`EvaluatorRegistry`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..interfaces import LLMClientProtocol
from .base import Evaluator, EvaluatorRegistry

__all__ = [
    "Choice",
    "STANDARD_CHOICES",
    "LLMClientProtocol",
    "LLMEvaluator",
    "match_choice",
]

logger = logging.getLogger(__name__)


@dataclass
class Choice:
    """A discrete scoring option mapping a label to a normalized score.

    Attributes:
        label: Display label emitted by the LLM (e.g. ``"3"``).
        score: Normalized float in ``[0.0, 1.0]``.
    """

    label: str  # e.g., "1", "2", "poor", "excellent"
    score: float  # Normalized 0.0-1.0


STANDARD_CHOICES = [
    Choice("1", 0.0),
    Choice("2", 0.25),
    Choice("3", 0.5),
    Choice("4", 0.75),
    Choice("5", 1.0),
]

# Lines at the end of a judge reply searched for a verdict label.
_VERDICT_TAIL_LINES = 3
# The scale part of a rating ("4/5", "4 out of 5"), which names no choice.
_RATING_SCALE_RE = re.compile(r"\s*(?:/|\bout\s+of\b)\s*\d+")


def match_choice(response: str, choices: Sequence[Choice]) -> Choice | None:
    """Return the choice a judge reply names as its verdict, or ``None``.

    An exact label on the last line wins. Otherwise the last line, then
    the last few lines, are searched for labels as whole words, so the
    ``2`` in "2 typos" or the ``1`` in "10" is not read as a rating, and
    the scale in "4/5" is ignored. A label inside a longer matched label
    ("agree" in "strongly agree") does not count. When a search finds two
    different labels, the reply is ambiguous and the next search runs;
    ``None`` means no unambiguous verdict.
    """
    lines = response.strip().lower().split("\n")
    last_line = lines[-1].strip()
    for choice in choices:
        if last_line == choice.label.lower():
            return choice
    for text in (last_line, "\n".join(lines[-_VERDICT_TAIL_LINES:])):
        found = _labels_in(_RATING_SCALE_RE.sub("", text), choices)
        if len(found) == 1:
            return found[0]
    return None


def _labels_in(text: str, choices: Sequence[Choice]) -> list[Choice]:
    """Return the choices whose label appears in ``text`` as whole words."""
    found = [
        choice
        for choice in choices
        if re.search(rf"(?<!\w){re.escape(choice.label.lower())}(?!\w)", text)
    ]
    labels = [choice.label.lower() for choice in found]
    return [
        choice
        for choice in found
        if not any(
            choice.label.lower() != other and choice.label.lower() in other
            for other in labels
        )
    ]


@EvaluatorRegistry.register("llm")
@dataclass
class LLMEvaluator(Evaluator):
    """LLM-based evaluator that scores outputs via choice-anchored prompts.

    Constructs a judge prompt from ``prompt_template`` and
    ``system_prompt``, sends it to the configured LLM, and maps the
    response to a normalized ``[0.0, 1.0]`` score using the ``choices``
    list.

    The judge model id and seed are recorded in every result dict under
    ``judge_model_id`` and ``judge_seed`` so that consecutive eval runs
    can be compared for judge drift. ``judge_seed`` is ``None`` when the
    client sets ``supports_seed = False``, as the ``tools.llm`` adapter
    does, because the seed never reaches the provider.

    Attributes:
        model_id: LLM model identifier for the judge.
        system_prompt: System-level instruction for the judge.
        prompt_template: User prompt with ``{{variable}}`` placeholders.
        choices: Ordered list of :class:`Choice` labels and scores.
        llm_client: Client satisfying :class:`LLMClientProtocol`.
        seed: Fixed RNG seed passed to the client for deterministic
            sampling.  Defaults to ``0``.  Clients that cannot forward it
            should set ``supports_seed = False`` so it is not recorded.
    """

    model_id: str
    system_prompt: str
    prompt_template: str
    choices: list[Choice]
    llm_client: LLMClientProtocol
    seed: int = 0

    def get_score_from_response(self, response: str) -> tuple[str, float] | None:
        """Extract score from LLM response using choice matching."""
        choice = match_choice(response, self.choices)
        return (choice.label, choice.score) if choice else None

    def evaluate(self, output: str, **kwargs: Any) -> dict[str, Any]:
        """Evaluate output using the LLM judge.

        Args:
            output: The completion/response to evaluate.
            **kwargs: Template variables (e.g., input, expected).
        """
        if not self.llm_client:
            return {
                "score": 0.0,
                "passed": False,
                "error": "No LLM client configured",
            }

        # Prepare variables
        variables = dict(kwargs)
        variables["completion"] = output

        # Template the prompt
        prompt = self.prompt_template
        for k, v in variables.items():
            prompt = prompt.replace(f"{{{{{k}}}}}", str(v))

        # Build full prompt
        full_prompt = ""
        if self.system_prompt:
            full_prompt += f"System: {self.system_prompt}\n\n"
        full_prompt += f"{prompt}"

        # Judge fingerprint included in every result for reproducibility
        # and judge-drift comparison across runs. A client that declares
        # it cannot send a seed gets ``None``: recording a seed the
        # provider never saw would claim reproducibility that is not there.
        sends_seed = getattr(self.llm_client, "supports_seed", True)
        judge_fingerprint: dict[str, Any] = {
            "judge_model_id": self.model_id,
            "judge_seed": self.seed if sends_seed else None,
        }

        try:
            response = self.llm_client.generate_text(
                model_name=self.model_id,
                prompt=full_prompt,
                temperature=0.0,
                seed=self.seed,
            )

            result = self.get_score_from_response(response)
            if result:
                choice_label, score = result
                return {
                    "score": score,
                    "passed": score > 0,
                    "label": choice_label,
                    "details": f"Matched choice: {choice_label}",
                    "raw_response": response,
                    **judge_fingerprint,
                }
            else:
                return {
                    "score": 0.0,
                    "passed": False,
                    "details": "No valid choice found in response",
                    "raw_response": response,
                    **judge_fingerprint,
                }

        except Exception as e:
            logger.error(f"LLM Evaluation failed: {e}")
            return {
                "score": 0.0,
                "passed": False,
                "error": str(e),
                "details": "Exception during execution",
                **judge_fingerprint,
            }
