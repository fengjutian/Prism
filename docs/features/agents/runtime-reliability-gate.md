# Agent 运行时可靠性检查

在安装后端开发依赖后，从 `backend` 目录执行以下命令。Windows PowerShell 也需要保留清单参数外的引号。

```sh
python -m pytest -q tests/execution/test_runtime_gate.py
python -m pytest -q --junitxml=stability.xml "@evals/runtime-gate.txt"
python -m app.evals.runtime_gate stability.xml
```

清单使用完整 pytest 节点标识，包含参数化用例的参数名。检查覆盖进程崩溃、并发接管、工具响应丢失、跨 Run 防重、预算、父子任务取消、执行器回收和模型隔离。强制退出测试只操作专门启动的测试子进程。

## 如何读报告

GitHub Actions 的 Runtime reliability 工作流在 `stability` 任务上传 `stability.xml`。检查要求至少 60 个不同标识，逐项匹配测试模块和名称。漏跑、重复、替换、失败、错误、跳过均会导致检查失败。正常通过时工作流摘要按测试文件显示数量。

同一工作流的 `reliability` 任务单独运行四套模拟评测。模型恢复套件分别模拟首次响应超时、429、500、502 和 503，每项应调用模拟模型两次并成功恢复。模拟评测和稳定性用例存在覆盖重合，两个报告分别统计。

## 执行权和循环检测

共享数据库中的执行器任务每次领取都会生成独立的执行权标识。心跳和完成写入校验标识及租约有效期。旧任务失去续租资格后不能写回结果。该约束只保护执行器队列，无法撤销外部系统已接收的写入。Agent 的本机进程断点恢复仍按原策略执行。

搜索工具在连续单调用轮次中比较查询、筛选条件和结果。它识别中英文常见检索前缀、大小写、空白和全半角差异，忽略结果中的请求标识和耗时。连续四次没有进展时提醒模型，八次后停止。结果或翻页参数变化会重置计数。将重复调用限制设为 0 可以关闭这项检测。

## 故障注入

`app.evals.faults.FaultPlan` 为每个场景单独计数。通过 `Fault(target="network", attempt=2, kind="disconnect")` 声明在第二次调用 `plan.hit("network")` 时断连。场景结束时调用 `plan.verify()`，漏触发的规则会导致失败。模型、工具、网络、数据库、Worker 支持的故障类型见 `Fault.validate_target`。模型套件沿用 `mock_model_faults`，其他目标需要在测试适配器中显式调用。生产接口不会接收故障注入指令。

门禁清单现有 74 项。除清单外，CI 还运行完整的模型网关和协议测试，包括客户端错误、限流退避、熔断、备用模型、流中断、无效 JSON 和配额拒绝，结果保存在 `models.xml`。

## 持续运行与资源监测

在后端虚拟环境中安装 `psutil==7.2.2` 后，从 `backend` 运行：

```sh
python -m app.evals.soak --seconds 7200 --output soak.jsonl
```

Runtime endurance 工作流支持手动运行，计划于每周日北京时间 03:17 执行两小时。它在独立进程中以五路并发运行真实 Agent 循环，采用离线模型和工具，每五次注入一次工具超时。预热后约每十秒记录一行 JSON。相对基线，RSS 增长超过 64 MiB、Python 跟踪内存超过 8 MiB、句柄或文件描述符增加超过 4、线程增加超过 2，或出现额外异步任务、子进程时退出失败。报告保留触发告警的样本。该测试不覆盖在线模型、真实集群和数据库连接池。

## 更新清单

先用 `python -m pytest --collect-only -q` 查看实际节点标识，再把新增或更名的标识逐行写入 `backend/evals/runtime-gate.txt`，不要在清单中添加注释或空行。用上面的三个命令验证变更。评审移除或替换的用例时，应检查相同故障是否仍有覆盖。
