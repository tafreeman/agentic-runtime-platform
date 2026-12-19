"""The old underscore names stay importable and point at the public names."""

from agentic_v2.contracts import chat as contracts_chat
from agentic_v2.core import tenant
from agentic_v2.tools.builtin import shell_ops
from agentic_v2.workflows import run_logger


def test_shell_ops_aliases() -> None:
    assert shell_ops._split_command is shell_ops.split_command
    assert shell_ops._shell_policy_error is shell_ops.shell_policy_error


def test_chat_contract_alias() -> None:
    assert (
        contracts_chat._validate_image_data_url
        is contracts_chat.validate_image_data_url
    )


def test_tenant_runs_dir_alias() -> None:
    assert tenant._DEFAULT_RUNS_DIR is tenant.DEFAULT_RUNS_DIR
    assert run_logger.DEFAULT_RUNS_DIR is tenant.DEFAULT_RUNS_DIR
