# 执行验收、模型路由和截图对比

## 自动拆解

后端默认启用 `AUTO_ACCEPTANCE=true`。主任务同时包含执行动词和至少三个分句时，运行时尝试自动规划并复核。只读和分析请求、子任务、已有专属知识复核的请求不走这条自动路径。超过 8000 字符的输入不自动拆解。关闭自动模式仍可使用会话中的独立复核。

规划器从目标中提取至多 24 条验收标准，每条最多 300 字。超出范围时，复核会标记未完整核对。模型返回的覆盖编号缺项时，自动模式最多额外修复一次。运行时保留最近 12 条经过内容审核的工具结果摘要，每条至多 800 字，供复核使用。运行中心可查看验收标准、覆盖情况和复核结论。覆盖编号是模型的判断，具体工具验收以执行记录为准。

## 配置模型

路由默认留空。下例适用于本地目录已注册对应别名且允许这些模型处理任务数据的部署。在后端环境中设置后重启服务。

```dotenv
EXECUTION_MODEL_ROUTES={"default":{"local:deepseek:deepseek-flash":{"planning":"local:deepseek:deepseek-v4-pro","review":"local:deepseek:deepseek-v4-pro","execution":"local:deepseek:deepseek-v4-pro"}}}
```

最外层是租户 ID，第二层是当前 Agent 的模型别名。规划和复核分别使用 `planning` 和 `review`。连续两次工具失败、第二次补跑或复核要求修复时，后续执行可升级到 `execution`，每次运行最多升级一次。可选 `vision` 用于有图像输入的请求，目标模型需声明视觉能力。缺少精确匹配的目标时沿用原模型。模型调用经过已有网关和配额控制，额外调用会产生费用。排查路由时查看 `task.model_routed` 和 `task.route_unavailable`。

## 截图验收

向 `browser.compare_screenshots` 提供同尺寸 PNG 产物的 `before` 和 `after`。动态页面可另传 `baseline_repeat`，即同视口、同滚动位置、同一原站稍后拍摄的独立截图。工具按两张原站截图的变化自动识别动态像素。只传两张图时不排除任何区域。

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| SCREENSHOT_CHANNEL_TOLERANCE | 8 | RGB 最大单通道差值不超过此值时忽略 |
| SCREENSHOT_CHANGED_LIMIT | 0.01 | 稳定区域允许变化的像素比例 |
| SCREENSHOT_DYNAMIC_LIMIT | 0.10 | 动态像素占全图的比例上限 |

动态比例超限时即使其余区域一致也不通过。原始差异图和 `changed_ratio` 保留全部差异，验收使用 `stable_changed_ratio` 和 `within_tolerance`。动态区域只表示无法按静态像素核对，关键内容仍需单独验证。

## 真实模型对照评测

在后端目录单独运行下列 PowerShell 命令。评测使用临时应用数据库，读取指定模型目录，向实际供应商发送合成任务并产生真实费用。不要把访问密钥写入测试文件。

```powershell
$env:PRISM_LIVE_CATALOG = (Resolve-Path .local/model-catalog.sqlite3).Path
$env:PRISM_LIVE_BASE = "local:deepseek:deepseek-flash"
$env:PRISM_LIVE_STRONG = "local:deepseek:deepseek-v4-pro"
.venv/Scripts/python -m pytest tests/agents/test_live_execution.py -q -s
```

同一任务分别用基础模型和分阶段路由执行。测试检查实际 echo 调用结果、答案中的算式、验收标准、复核结论及路由事件。未指定评测目录时默认跳过。该用例衡量端到端链路可用性，不能代表复杂网站复刻的成功率。
