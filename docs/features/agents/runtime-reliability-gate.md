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

同一工作流的 `reliability` 任务单独运行四套模拟评测。模型恢复套件分别模拟首次响应超时、429 和 503，每项应调用模拟模型两次并成功恢复。模拟评测和稳定性用例存在覆盖重合，两个报告分别统计。

## 更新清单

先用 `python -m pytest --collect-only -q` 查看实际节点标识，再把新增或更名的标识逐行写入 `backend/evals/runtime-gate.txt`，不要在清单中添加注释或空行。用上面的三个命令验证变更。评审移除或替换的用例时，应检查相同故障是否仍有覆盖。
