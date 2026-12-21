# OAOS Quality Gates

`oaos-quality-gates` 是与业务代码解耦的质量门禁执行内核。它提供：

- 可验证的 `Gate`、`GateResult` 与 `GateSummary` 数据模型；
- 失败后继续执行其余门禁的顺序 runner；
- 进程执行和时钟注入，便于快速、确定性的单元测试；
- 带版本号的 JSON 报告，供 CI artifact 和 AI 差距分析使用。

模块不包含 open-agent-os 的目录或命令清单。项目特有配置保留在
`scripts/check_all.py` 适配层中。

## 开发

```bash
pip install -e "packages/quality-gates[test]"
pytest packages/quality-gates/tests
ruff check packages/quality-gates scripts/check_all.py
```

现有项目入口保持不变：

```bash
python scripts/check_all.py --fast --json-report .tmp-quality/report.json
```
