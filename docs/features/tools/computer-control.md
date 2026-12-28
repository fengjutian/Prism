# 授权电脑操作与屏幕视觉理解

> 状态：**已实现**（默认关闭：`settings.computer_enabled = False`，打开后才注册工具）
> 关联：[ai-chat-backlog.md](../planning/ai-chat-backlog.md)（backlog 编号 233 / 234）、
> [hitl.md](../workflows/hitl.md)（键鼠操作走的人工审批链）、
> [goal-driven-execution.md](../agents/goal-driven-execution.md)（风险闸会把键鼠列为高风险动作）

## 1. 这组能力是什么

平台第一次有了「手」：截屏能把**用户真实桌面**的内容读回模型，
键鼠注入能把模型的动作送到用户面前。

这是平台上执行权限最高的一档能力。与其它工具相比有两点本质不同：

- 作用域是**用户的桌面**，不是工作区——它能碰到网银、编辑器、聊天软件；
- 动作是**不可撤销的**——点错了就是点错了。

所以治理姿态先立住，再谈功能。

## 2. 治理姿态

| 姿态 | 落地方式 |
|---|---|
| 默认关闭 | `settings.computer_enabled = False` 时**一个工具都不注册**（`ensure_computer_tools` 直接返回空） |
| 必须有授权 | 没有有效授权时，截屏与键鼠一律拒绝（`AuthorizationError` → 403） |
| 授权有界 | 绑定窗口（标题子串匹配）、带有效期（TTL 上限 3600 秒）、可显式撤销 |
| 作用域分离 | `screen`（看屏幕）与 `input`（键鼠）**分开授权**——能看屏幕不等于能敲键盘 |
| 平台白名单是上限 | `settings.computer_allowed_windows` 非空时，签发时与执行时**各查一次** |
| 键鼠恒需人批 | `computer.click` / `computer.type` / `computer.key` 恒为 `requires_approval=True` |
| 截图不外传 | 原始 PNG 只留在平台侧（产物 / 内存），不进日志明文 |
| 审批人看得见要做什么 | 审批记录存**真实参数**——审批通过后平台用它重放这次调用，存脱敏值会让工具按脱敏后的参数执行 |

授权的状态机：

```text
申请 ──▶ 有效 ──┬──▶ 过期（TTL 到期，自动失效）
  ▲             └──▶ 撤销（显式作废，立即失效）
  │
  └── 撤销 / 重新申请
```

四条失效路径，任何一条命中都让授权**立刻不可用**：
`grant_not_found`（查无此授权）、`grant_revoked`（已撤销）、`grant_expired`（已过期）、
`scope_mismatch`（作用域不符）、`window_not_allowed`（窗口不在范围内）。

授权表在**进程内存**里，按租户隔离。进程重启即失效——这是刻意的：
一条活过重启的桌面操作授权，本身就不该被允许。

## 3. 八个工具

| 工具 | 作用 | 需要授权 | 需要人批 |
|---|---|---|---|
| `computer.list_windows` | 列出顶层窗口（标题 / 类名 / 进程号 / 位置 / 前台标记） | 否 | 跟随 `computer_require_approval` |
| `computer.screenshot` | 截整屏或指定窗口当前显示的内容 | `screen` | 跟随 `computer_require_approval` |
| `computer.analyze` | 对截图做视觉理解（文字 / 控件 / 表格 / 异常 / 不确定区域） | `screen` | 跟随 `computer_require_approval` |
| `computer.authorize` | 申请一条有界授权 | — | 跟随 `computer_require_approval` |
| `computer.revoke` | 撤销一条授权 | — | 跟随 `computer_require_approval` |
| `computer.click` | 鼠标点击 | `input` | **恒需** |
| `computer.type` | 输入文本 | `input` | **恒需** |
| `computer.key` | 按键 / 组合键 | `input` | **恒需** |

`computer.authorize` 走的是**普通工具审批链**（`requires_approval=True` 时）：
模型申请授权 → 运行挂起 → 人看到「申请 input 作用域、窗口 [Notepad]、TTL 300 秒」
→ 批准 → 授权签发 → 结果（`grant_id`）回灌给模型 → 模型用 `grant_id` 操作。

这条链子很关键：**模型不能给自己发授权**。授权必须经过人。

## 4. 屏幕视觉理解（234）

截图本身没有意义——模型得看懂它，才谈得上「按截图里的按钮」。
但模型网关在 harness 里，工具层拿不到，直接 import 会形成环
（网关调工具、工具回调网关）。

所以视觉理解用**回调注入**：

```text
工具层（computer.analyze）          vision.py                  harness
  capture_screen() ──▶ PNG ──▶  analyze_screen(png, prompt) ──▶ 注册的分析器
                                                                  │
                                                          gateway.generate(
                                                              messages=[…, image_urls=[data:image/png;base64,…]]
                                                          )
                                                                  │
                                                     固定结构 {text, controls, tables,
                                                     anomalies, uncertain, raw}
```

分析器在 harness 里注册（`HarnessRun._register_screen_analyzer`），
能力总开关关着时不注册。

结果结构固定：不论模型返回什么，出去都有同一组字段，缺字段补空列表，
下游（提示词拼装、审计、界面展示）不用到处判空。

模型没按 JSON 返回时**不丢内容**：原文进 `text`，并在 `uncertain` 里标明
「未经结构化」——模型描述的内容通常仍然有用，谎称「没有内容」才是错的。

提示词明确要求「只描述看得见的东西，看不清就写进 uncertain」。
这一点比「尽量多识别」重要：模型编出来的控件会让后续的键鼠操作打空。

## 5. 截图不进模型上下文

`computer.screenshot` 返回 `image_url`（data URI），但**原始 PNG 不会进上下文**：
工具结果超过 `tool_result_offload_chars`（默认 4000 字符）会被旁路成
「产物引用 + 切片」。这是平台的既有机制，对所有工具一视同仁。

所以：

- 想让**模型**看懂屏幕 → 用 `computer.analyze`（截图只在平台内部流转，不进上下文）；
- 想让**人**看到截图 → 截图产物落在产物存储里，界面可下载。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 包入口与错误类型 | `backend/app/services/computer/__init__.py` |
| 窗口枚举（Win32 `EnumWindows` 等） | `backend/app/services/computer/windows.py` |
| 截屏与 PNG 编码（**无第三方依赖**） | `backend/app/services/computer/capture.py` |
| 键鼠注入（`SendInput`） | `backend/app/services/computer/input.py` |
| 授权模型（有界 / 可撤销 / 按租户隔离） | `backend/app/services/computer/authorization.py` |
| 视觉理解契约（回调注入） | `backend/app/services/computer/vision.py` |
| 八个工具的定义、注册与执行 | `backend/app/services/tooling/builtin/computer.py` |
| 网关接线（注册兜底 + 执行分发） | `backend/app/services/tooling/core/gateway.py` |
| 启动播种 | `backend/app/services/skills_catalog/builtin_skills.py` |
| 视觉分析器注册 | `backend/app/services/agents/runtime/agent_harness.py` |
| 配置 | `backend/app/core/config.py`（`computer_*` 六个开关） |

### 6.1 为什么不用 Pillow

PNG 编码只用 `zlib` + `struct` 自己写（约 40 行）：签名 + IHDR + IDDR + IDAT + IEND，
每块带 CRC32，扫描线统一用 `Up` 滤波。

原因：`Pillow` 在本仓只是 `matplotlib` 的**传递依赖**，没有声明。
「恰好装在环境里」不等于「可以 import」——依赖要显式声明，否则哪天上游换了
matplotlib，屏幕能力就跟着断。

同理，图像库能省的那点代码不值得引入一个未声明的依赖。

### 6.2 BGRA → RGB 是个真陷阱

GDI 的 32 位 DIB 内存是 **BGRA**，而 PNG color type 2 要的是 **RGB** 且无 alpha。
直搬会红蓝互换。用一次切片重排解决：

```python
rgb[0::3] = bgra[2::4]   # R
rgb[1::3] = bgra[1::4]   # G
rgb[2::3] = bgra[0::4]   # B
```

实测：GDI `FillRect` 画纯红读回 `00 00 ff 00` → 重排后是 `(255, 0, 0)`。

## 7. 配置

| 配置 | 默认 | 含义 |
|---|---|---|
| `computer_enabled` | `False` | 总开关。关着时工具一个都不注册 |
| `computer_max_screen_edge` | `1920` | 截图最长边上限（像素），超出等比缩小 |
| `computer_max_capture_bytes` | `32MB` | 单次截屏的字节上限，超出**拒绝**而不是截断 |
| `computer_authorize_ttl_seconds` | `300` | 授权默认有效期（签发时还会被 `MAX_TTL_SECONDS=3600` 封顶） |
| `computer_require_approval` | `True` | 只读工具（截屏 / 分析 / 申请 / 撤销）是否逐次人批 |
| `computer_allowed_windows` | `""` | 平台窗口白名单（逗号分隔，标题子串匹配）。非空时是**硬边界** |

## 8. 已知边界

- **绝对坐标只按主屏归一化**：多显示器下副屏与负坐标会偏移；
- **UAC 提权窗口不在本进程桌面**：截不到；
- **DPI 缩放下抓的是物理像素**：坐标与屏幕上的逻辑坐标可能对不上；
- **截的是「屏幕上被遮挡后的样子」**：不是窗口自身的渲染内容
  （后者需要 `PrintWindow`，部分应用会返回黑图）；
- **授权表在进程内存**：进程重启即失效；
- **视觉分析器是全局一个槽位**：并发运行时后注册的会占住它，
  另一个运行的分析请求会明确返回 `run_mismatch` 而不是拿错模型去看屏幕。

## 9. 验收

- `backend/tests/tools/test_computer.py`：授权状态机与四条失效路径、
  作用域分离、平台白名单的签发与执行两次校验、PNG 编码的字节级正确性、
  BGRA→RGB 重排、按键名解析、非 Windows 平台的优雅降级。
- `backend/tests/agents/test_screen_vision.py`：视觉回复的解析与收口
  （合法 JSON、缺字段、非 JSON 原文兜底、空回复）。
