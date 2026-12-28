import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.agents.runtime import agent_harness
from app.services.tooling.workspace.local_directory import move_local_file
from app.services.tooling.workspace.move_policy import move_error


@pytest.mark.parametrize("target", ["probe_copy.htm", "a.HTML", "a.txt", "a.json"])
def test_binary_move_blocked_before_approval_and_on_replay(monkeypatch, target):
    args = {"path": "out/A.VSDX", "destination": target, "purpose": "检查文件"}
    ctx = SimpleNamespace(turn=1)
    state = SimpleNamespace(recorder=Mock())
    monkeypatch.setattr(agent_harness, "invalidate", Mock())
    monkeypatch.setattr(agent_harness, "pause_boundary", AsyncMock())
    inspect = Mock()
    monkeypatch.setattr(agent_harness.risk_gate, "inspect", inspect)
    hooks = agent_harness._Hooks(None, None, ctx, state)
    call = SimpleNamespace(name="local_directory.move", arguments=args)
    result = asyncio.run(hooks.before_tool_call(ctx, call))
    assert result.error_code == ErrorCode.POLICY_DENIED
    inspect.assert_not_called()
    with pytest.raises(AppError) as caught:
        move_local_file(args, grant_key="unused")
    assert caught.value.code == ErrorCode.POLICY_DENIED


def test_move_purpose_required_only_for_new_agent_calls():
    args = {"path": "out/A.vsdx", "destination": "final/B.vsdx"}
    assert move_error(args) is None
    assert move_error(args, require_purpose=True)
    assert move_error({**args, "purpose": "   "}, require_purpose=True)
    assert not move_error({**args, "purpose": "将审批流程图整理到交付目录"}, require_purpose=True)
