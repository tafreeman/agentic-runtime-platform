"""Characterization tests pinning ``ExpressionEvaluator._eval_node`` behaviour.

``_eval_node`` is the sandbox's interpreter. These tests drive it directly with
hand-built AST nodes (bypassing ``_validate_ast``) to pin the exact exception
class and message for every rejected node, plus evaluation order.
"""

from __future__ import annotations

import ast
from typing import Any

import pytest

from agentic_v2.engine import ExecutionContext
from agentic_v2.engine.expressions import ExpressionEvaluator, _coalesce


def _ev() -> ExpressionEvaluator:
    return ExpressionEvaluator(ExecutionContext())


def _node(src: str) -> ast.expr:
    return ast.parse(src, mode="eval").body


def _run(src: str, env: dict[str, Any] | None = None) -> Any:
    return _ev()._eval_node(_node(src), env or {})


@pytest.mark.parametrize(
    ("src", "name"),
    [
        ("lambda: 1", "Lambda"),
        ("[x for x in y]", "ListComp"),
        ("{x for x in y}", "SetComp"),
        ("{x: 1 for x in y}", "DictComp"),
        ("(x for x in y)", "GeneratorExp"),
        ("a if b else c", "IfExp"),
        ("f'{a}'", "JoinedStr"),
        ("a[1:2]", None),  # slice is rejected inside the Subscript, as Slice
        ("(y := 1)", "NamedExpr"),
        ("a @ b", None),  # MatMult rejected as an operator, not an element
    ],
)
def test_node_types_outside_allow_list_are_rejected(src: str, name: str | None) -> None:
    env = {"a": [1, 2, 3], "b": 1, "c": 2, "y": [1]}
    with pytest.raises(ValueError) as exc:
        _ev()._eval_node(_node(src), env)
    if name is not None:
        assert str(exc.value) == f"Unsupported expression element: {name}"
    elif src.startswith("a["):
        assert str(exc.value) == "Unsupported expression element: Slice"
    else:
        assert str(exc.value) == "Unsupported binary operator: MatMult"


def test_await_and_starred_are_rejected_by_type_name() -> None:
    for node, name in (
        (ast.Await(value=ast.Constant(1)), "Await"),
        (ast.Starred(value=ast.Constant(1), ctx=ast.Load()), "Starred"),
    ):
        with pytest.raises(
            ValueError, match=f"^Unsupported expression element: {name}$"
        ):
            _ev()._eval_node(node, {})  # type: ignore[arg-type]


def test_unknown_ast_subclass_is_rejected() -> None:
    class Weird(ast.expr):
        pass

    with pytest.raises(ValueError, match="^Unsupported expression element: Weird$"):
        _ev()._eval_node(Weird(), {})


def test_constant_and_name_resolution() -> None:
    assert _run("5") == 5
    assert _run("x", {"x": "v"}) == "v"
    with pytest.raises(NameError, match="^name 'nope' is not defined$"):
        _run("nope")


def test_dunder_name_and_attribute_messages() -> None:
    with pytest.raises(
        ValueError, match="^Dunder name reference is not allowed: '__x'$"
    ):
        _run("__x", {"__x": 1})
    with pytest.raises(
        ValueError, match="^Dunder attribute access is not allowed: '__class__'$"
    ):
        _run("a.__class__", {"a": 1})


def test_dunder_attribute_checked_before_object_evaluated() -> None:
    # The attribute guard fires before the base is evaluated, so an undefined
    # base does not surface as NameError.
    with pytest.raises(ValueError, match="Dunder attribute access"):
        _run("missing.__class__")


def test_attribute_on_dict_and_object_and_missing() -> None:
    from agentic_v2.engine.expressions import _NullSafe

    assert _run("a.k", {"a": {"k": 1}}) == 1
    assert isinstance(_run("a.nope", {"a": {"k": 1}}), _NullSafe)
    assert isinstance(_run("a.real", {"a": object()}), _NullSafe)
    assert _run("a.real", {"a": type("O", (), {"real": 7})()}) == 7


def test_subscript_semantics() -> None:
    from agentic_v2.engine.expressions import _NullSafe

    env = {"d": {"k": 1}, "l": [10, 20], "t": (1,), "s": "abc"}
    assert _run("d['k']", env) == 1
    assert isinstance(_run("d['z']", env), _NullSafe)
    assert _run("l[1]", env) == 20
    assert isinstance(_run("l[2]", env), _NullSafe)
    assert isinstance(_run("l[-1]", env), _NullSafe)
    assert isinstance(_run("l['x']", env), _NullSafe)
    assert _run("t[0]", env) == 1
    assert isinstance(_run("s[0]", env), _NullSafe)


def test_binop_unsupported_operators_name_the_operator() -> None:
    for src, op in (
        ("1 ** 2", "Pow"),
        ("1 // 2", "FloorDiv"),
        ("1 << 2", "LShift"),
        ("1 & 2", "BitAnd"),
    ):
        with pytest.raises(ValueError, match=f"^Unsupported binary operator: {op}$"):
            _run(src)


def test_binop_operator_checked_before_operands_evaluated() -> None:
    with pytest.raises(ValueError, match="Unsupported binary operator: Pow"):
        _run("undefined ** 2")


def test_sequence_multiply_cap() -> None:
    assert _run("'ab' * 3") == "ababab"
    assert _run("2 * [1]") == [1, 1]
    assert _run("'a' * -1") == ""
    with pytest.raises(
        ValueError, match=r"^Sequence multiply exceeds maximum allowed size \("
    ):
        _run("'a' * 99999999")
    with pytest.raises(ValueError, match="Sequence multiply exceeds"):
        _run("99999999 * (1, 2)")
    # bool is an int subclass: True * 'a' is a legitimate multiply
    assert _run("True * 'a'") == "a"


def test_unary_ops_and_unsupported() -> None:
    assert _run("-x", {"x": 2}) == -2
    assert _run("+x", {"x": 2}) == 2
    assert _run("not x", {"x": 0}) is True
    with pytest.raises(ValueError, match="^Unsupported unary operator: Invert$"):
        _run("~x", {"x": 1})


def test_boolop_short_circuit_and_value_semantics() -> None:
    assert _run("0 and undefined") == 0
    assert _run("1 or undefined") == 1
    assert _run("1 and 2 and 3") == 3
    assert _run("0 or '' or 'z'") == "z"
    assert _run("0 or ''") == ""
    with pytest.raises(NameError):
        _run("1 and undefined")


def test_boolop_unknown_operator_rejected() -> None:
    node = ast.BoolOp(op=ast.Add(), values=[ast.Constant(1)])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="^Unsupported boolean operator: Add$"):
        _ev()._eval_node(node, {})


def test_compare_chain_semantics_and_short_circuit() -> None:
    assert _run("1 < 2 < 3") is True
    assert _run("1 < 3 < 2") is False
    assert _run("1 > 2 < undefined") is False  # short-circuits before evaluating
    assert _run("'a' in 'abc'") is True
    assert _run("'z' not in ['a']") is True
    assert _run("x is None", {"x": None}) is True
    assert _run("x is not None", {"x": None}) is False


def test_compare_unsupported_operator() -> None:
    node = ast.Compare(
        left=ast.Constant(1), ops=[ast.Add()], comparators=[ast.Constant(2)]
    )
    with pytest.raises(ValueError, match="^Unsupported comparison operator: Add$"):
        _ev()._eval_node(node, {})


def test_call_only_coalesce() -> None:
    env = {"coalesce": _coalesce, "a": None, "b": 3}
    assert _run("coalesce(a, b)", env) == 3
    with pytest.raises(
        ValueError, match="^Only coalesce\\(\\) may be called in expressions; got "
    ):
        _run("other(1)", {"other": len})
    with pytest.raises(ValueError, match="Only coalesce"):
        _run("a.upper()", {"a": "s"})


def test_call_callee_resolved_before_args_and_keywords_ignored() -> None:
    # Callee rejected before the (undefined) argument is evaluated.
    with pytest.raises(ValueError, match="Only coalesce"):
        _run("other(undefined)", {"other": len})
    # Keyword arguments are not evaluated or forwarded.
    assert _run("coalesce(None, 4, k=undefined)", {"coalesce": _coalesce}) == 4


def test_container_displays() -> None:
    assert _run("[1, x]", {"x": 2}) == [1, 2]
    assert _run("(1, x)", {"x": 2}) == (1, 2)
    assert _run("{1, x}", {"x": 2}) == {1, 2}
    assert _run("{'a': x}", {"x": 2}) == {"a": 2}


def test_dict_unpacking_rejected() -> None:
    with pytest.raises(
        ValueError, match=r"^dict unpacking \(\*\*\) is not supported in expressions$"
    ):
        _run("{**x}", {"x": {}})


def test_dict_value_evaluated_before_key() -> None:
    # ``d[key_expr] = value_expr`` evaluates the right-hand side first.
    with pytest.raises(NameError, match="'v_undefined'"):
        _run("{k_undefined: v_undefined}")


def test_ast_subclass_instances_are_dispatched_like_base_class() -> None:
    """``isinstance`` semantics: a subclass of an allowed node type is handled."""

    class MyConst(ast.Constant):
        pass

    assert _ev()._eval_node(MyConst(value=9), {}) == 9
