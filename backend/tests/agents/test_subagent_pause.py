"""子代理遇到人工暂停：暂停要向父运行冒泡，回答后按链续跑。

两条断言：
1. 子运行暂停时，**父运行也暂停在同一次 spawn 调用上**（异常带着父 run_id 抛出）；
2. 审批端点续跑子运行后，用子运行的最终回答续跑父运行——否则父运行会永远等下去。
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import Conversation, Message, Run, ToolApproval, now_utc
from app.services.agents.collaboration import subagents
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.governance.approvals import ApprovalRequired


def test_subagent_pause_bubbles_to_parent(client, agent, monkeypatch):
    child = client.post("/api/v1/agents", json={"name": "子 Agent"}).json()

    with SessionLocal() as db:
        db.add(Run(id="run_parent", agent_id=agent["id"], status="running"))
        db.add(Run(id="run_child", agent_id=child["id"], status="waiting_approval"))
        db.add(
            ToolApproval(
                run_id="run_child",
                invocation_id="inv_1",
                agent_id=child["id"],
                tool_name="ask_user_question",
                call_id="call_ask",
                arguments={"questions": [{"question": "用哪个方案？"}]},
                status="pending",
                steps=[],
                current_step=0,
            )
        )
        db.commit()
        approval_id = db.scalar(select(ToolApproval.id))

    async def fake_respond(self, db, conversation, text, **kwargs):
        assert kwargs.get("parent_run_id") == "run_parent"
        raise ApprovalRequired(
            run_id="run_child",
            approval_id=approval_id,
            tool_name="ask_user_question",
            iteration=1,
        )

    monkeypatch.setattr(AgentRuntime, "respond", fake_respond)

    with SessionLocal() as db, pytest.raises(ApprovalRequired) as caught:
        asyncio.run(
            subagents.run_subagent(
                db,
                arguments={"agent_id": child["id"], "task": "帮我确认方案"},
                parent_run_id="run_parent",
            )
        )

    # 抛给父运行的是「父运行 id + 子审批 id」：父运行据此暂停在 spawn 调用上。
    assert caught.value.run_id == "run_parent"
    assert caught.value.approval_id == approval_id
    assert caught.value.tool_name == subagents.SPAWN_TOOL_NAME

    with SessionLocal() as db:
        # 子运行保持等待：审批通过后还要继续跑它。
        assert db.get(Run, "run_child").status == "waiting_approval"
        assert db.get(ToolApproval, approval_id).status == "pending"


def test_answer_resumes_child_then_parent(client, agent, monkeypatch):
    with SessionLocal() as db:
        parent_conversation = Conversation(agent_id=agent["id"], title="父会话")
        child_conversation = Conversation(agent_id=agent["id"], title="子会话")
        db.add_all([parent_conversation, child_conversation])
        db.flush()
        parent_input = Message(conversation_id=parent_conversation.id, role="user", content="parent input")
        child_input = Message(conversation_id=child_conversation.id, role="user", content="child input")
        db.add_all([parent_input, child_input])
        db.flush()
        db.add(
            Run(
                id="run_parent",
                agent_id=agent["id"],
                conversation_id=parent_conversation.id,
                status="waiting_approval",
                checkpoint=[
                    {
                        "role": "assistant",
                        "_checkpoint_user_message_id": parent_input.id,
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_spawn",
                                "type": "function",
                                "function": {"name": subagents.SPAWN_TOOL_NAME, "arguments": "{}"},
                            }
                        ],
                    }
                ],
            )
        )
        db.add(
            Run(
                id="run_child",
                agent_id=agent["id"],
                conversation_id=child_conversation.id,
                parent_run_id="run_parent",
                status="waiting_approval",
                checkpoint=[
                    {"role": "user", "content": child_input.content, "_checkpoint_user_message_id": child_input.id}
                ],
            )
        )
        db.add(
            ToolApproval(
                run_id="run_child",
                agent_id=agent["id"],
                conversation_id=child_conversation.id,
                tool_name="ask_user_question",
                call_id="call_ask",
                arguments={"questions": [{"question": "用哪个方案？"}]},
                status="pending",
                steps=[],
                current_step=0,
            )
        )
        db.commit()
        approval_id = db.scalar(select(ToolApproval.id))
        parent_conversation_id = parent_conversation.id
        child_conversation_id = child_conversation.id

    resumed: list[tuple[str, dict | None, str | None]] = []

    async def fake_resume(self, db, run, *, decision, actor, outcome=None, approved_call_id=None, reason=None):
        resumed.append((run.id, outcome.result if outcome is not None else None, approved_call_id))
        conversation_id = parent_conversation_id if run.id == "run_parent" else child_conversation_id
        user = Message(conversation_id=conversation_id, role="user", content="u", created_at=now_utc())
        answer = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=f"done:{run.id}",
            created_at=now_utc(),
        )
        db.add_all([user, answer])
        db.flush()
        return user, answer

    monkeypatch.setattr(AgentRuntime, "resume", fake_resume)

    response = client.post(
        f"/api/v1/approvals/{approval_id}/answer",
        json={"answers": [{"question": "用哪个方案？", "answer": "方案 A"}]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item[0] for item in resumed] == ["run_child", "run_parent"]
    # 父运行拿到的 spawn 结果就是子运行的最终回答
    assert resumed[1][1]["answer"] == "done:run_child"
    assert resumed[1][2] == "call_spawn"
    assert body["run_id"] == "run_parent"
    assert body["assistant_message"]["content"] == "done:run_parent"
