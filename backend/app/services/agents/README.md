# Agent 服务目录

按功能从对应子包导入，包入口不加载运行时或注册工具。例如：

```python
from app.services.agents.runtime.agent_runtime import AgentRuntime
from app.services.agents.planning import goal_plan
```

| 子包 | 职责 | 模块 |
| --- | --- | --- |
| [catalog](catalog/) | Agent 配置、版本、发布、模板、头像和专家市场 | [agent_releases](catalog/agent_releases.py)、[agent_templates](catalog/agent_templates.py)、[agent_versions](catalog/agent_versions.py)、[avatars](catalog/avatars.py)、[default_agent](catalog/default_agent.py)、[expert_market](catalog/expert_market.py)、[expert_meta](catalog/expert_meta.py) |
| [runtime](runtime/) | 运行入口、Harness 适配、会话控制及运行生命周期 | [agent_runtime](runtime/agent_runtime.py)、[agent_harness](runtime/agent_harness.py)、[chat_control](runtime/chat_control.py)、[chat_limits](runtime/chat_limits.py)、[run_context](runtime/run_context.py)、[run_finalization](runtime/run_finalization.py)、[run_preparation](runtime/run_preparation.py)、[run_state](runtime/run_state.py)、[task_assist](runtime/task_assist.py) |
| [tools](tools/) | 工具装载、执行、能力检查和风险控制 | [run_tools](tools/run_tools.py)、[run_tool_execution](tools/run_tool_execution.py)、[capability_plan](tools/capability_plan.py)、[capability_readiness](tools/capability_readiness.py)、[risk_gate](tools/risk_gate.py) |
| [planning](planning/) | 任务拆解、阶段推进、目标计划持久化与交接 | [autonomous_plan](planning/autonomous_plan.py)、[continuation](planning/continuation.py)、[delivery_plan](planning/delivery_plan.py)、[goal_loop](planning/goal_loop.py)、[goal_plan](planning/goal_plan.py)、[goal_plans](planning/goal_plans.py)、[task_tree](planning/task_tree.py)、[work_handoff](planning/work_handoff.py) |
| [delivery](delivery/) | 交付检查、阶段验收、项目进度及复核 | [artifact_checks](delivery/artifact_checks.py)、[completion_gate](delivery/completion_gate.py)、[delivery_checks](delivery/delivery_checks.py)、[feature_audit](delivery/feature_audit.py)、[online_review](delivery/online_review.py)、[project_watch](delivery/project_watch.py)、[stage_acceptance](delivery/stage_acceptance.py)、[task_review](delivery/task_review.py) |
| [collaboration](collaboration/) | 子 Agent、批量编排、专家推荐与团队任务 | [batch_plan](collaboration/batch_plan.py)、[dependency_files](collaboration/dependency_files.py)、[distributed_slots](collaboration/distributed_slots.py)、[expert_intelligence](collaboration/expert_intelligence.py)、[subagents](collaboration/subagents.py)、[subagent_quality](collaboration/subagent_quality.py)、[team_jobs](collaboration/team_jobs.py)、[team_runtime](collaboration/team_runtime.py) |
| [recovery](recovery/) | 检查点、暂停、故障恢复和无人值守 | [run_checkpoint](recovery/run_checkpoint.py)、[run_pause](recovery/run_pause.py)、[task_recovery](recovery/task_recovery.py)、[unattended](recovery/unattended.py) |
| [models](models/) | 模型路由、评估调用与语义缓存 | [execution_policy](models/execution_policy.py)、[model_eval](models/model_eval.py)、[semantic_cache](models/semantic_cache.py) |
