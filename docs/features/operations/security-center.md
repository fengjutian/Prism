# 安全中心设计与使用

## 第一阶段 · 本地检查

维护者在仓库根目录使用后端开发环境运行。默认只检查 backend/app 的 Python 文件。可传入多个文件或目录，也可显式加入 npm 项目配置和已有的依赖审计结果。命令不联网、不加载项目代码、不保存报告。

```powershell
backend/.venv/Scripts/python.exe scripts/check_security.py
backend/.venv/Scripts/python.exe scripts/check_security.py --json backend/app --npmrc frontend/.npmrc --pip-report pip.json --npm-report npm.json
```

第二条是组合示例，仅提供实际存在的文件。使用 CI 的 dependency-audit 对应工具生成 JSON（pip-audit 加 -f json，npm audit --omit=dev 加 --json）。生成报告可能访问外部服务，请使用获准的依赖源。导入时自行核对版本和生成时间，工具无法验证报告与当前提交是否一致。现有 CI 策略保持不变。

|来源|检查范围|处理建议|
|---|---|---|
|Ruff S105、S106、S107|疑似硬编码口令|确认用途，真实凭据移入密钥管理并轮换|
|Ruff S103、S501、S113|文件权限、TLS 校验、请求超时|收紧权限，启用校验，设置超时|
|NPMRC001|显式关闭 strict-ssl 的配置行|恢复证书校验，配置受信任 CA|
|PIP001、NPM001|pip-audit dependencies 中的公告条数、npm audit v2 metadata 中受影响的包数|查看原报告，评估升级并复测|

配置按行检查，不合并环境变量、全局设置或覆盖顺序。依赖结果按来源汇总，每个有发现的来源产生一条记录，count 单位见表。不同来源不去重。跳过的 Python 包使结果不完整。

## 验收与报告

- 保留 complete、findings 和代码位置字段。新增 sources、errors，记录实际请求的来源及失败原因。每条记录带规则、优先级和处理建议。优先级用于分配复核顺序，不代表已确认漏洞或 CVSS 评分。
- 退出码 0 表示所选检查完成且无发现，1 表示需要复核，2 表示检查不完整，优先于 1。一个来源失败时保留其他来源结果。
- 不输出源码、配置值、包名或原始错误。报告含本地路径，按内部资料管理。
- 使用 python -m unittest discover -s scripts -p "test*security*.py" 验证正常、告警、缺失、格式错误及脱敏场景。

## 后续阶段

1. 报告管理。按提交、规则和位置跟踪首次及最近发现、负责人、例外到期时间和复核状态。先观察再配置 CI 阻断阈值。
2. Agent 治理。验证子任务权限收敛、敏感工具审批、工作空间隔离和沙箱资源限制。使用隔离测试夹具，运行时策略单独验收。
3. 管理界面。按工作空间授权查询趋势和处理记录，审计导出和例外审批。默认隐藏路径细节。

本阶段不提供在线扫描接口，不判定业务授权、运行时隔离或前端源码是否安全。无发现仅适用于已执行的规则。
