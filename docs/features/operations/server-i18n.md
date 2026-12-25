# 服务端 i18n（面向用户的文案按语言翻译）

> 对标对象：Octop `src/octop/i18n` + `api/routers/i18n`（对照基线见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) 的「国际化 i18n」一行）
> 状态：**已实现（默认关闭）** —— 开关 `SERVER_I18N_ENABLED` 打开后，错误文案与审计 reason
> 按「服务端语言偏好 > `Accept-Language` > 默认中文」翻译；关着时行为与从前逐字节一致。

## 开发时检查新增缺译

安装前端依赖和后端开发依赖后，在仓库根目录用后端虚拟环境执行 `python scripts/check_i18n.py`。
默认比较工作区与 HEAD。检查已提交的分支时，将环境变量 `I18N_BASE` 设为目标分支或提交号。
CI 对 PR 使用目标分支提交，对 main 推送使用推送前提交。检查器从 Git 快照读取旧源码和词表，不运行旧代码。

- 前端按文件、问题类型、文案及出现次数比较。检查静态 t/tr 中文键、JSX 直接中文、双语三元表达式、重复键和数字占位符。动态键、间接传入的文案须人工验证。组件迁移到新文件时需一并修复其命中的问题。
- 后端按缺译键集合比较，覆盖 AppError、provider_error、审计 reason、兜底响应以及 gateway 源码。单独执行 pytest 时另有数量上限，提交前应运行完整增量检查。
- 修复时同步更新 `frontend/src/preferences/english.ts` 或 `backend/app/i18n/en.json`。用 `node --test frontend/scripts/check-i18n.test.mjs` 验证前端检查器。

## 1. 问题

界面能切英文，报错还是中文。

前端早就做了 i18n：`frontend/src/preferences/english.ts` 是一张 688 条的
`[中文原文, English]` 表，`frontend/src/preferences/translator.ts:16` 用 i18next 加载它
（`keySeparator: false`，**中文原文即 key**），`frontend/src/preferences/Preferences.tsx:12`
把语言存到服务端偏好表的 `"language"` 键。

后端**零 i18n 机制**：错误文案直接硬编码在业务代码里。AST 扫 `backend/app/**/*.py` 的规模：

| 位置 | 条数（去重） |
|---|---|
| `AppError` 的 message | 446 |
| 错误处理器的兜底文案 | 3 |
| 审计 `record(reason=...)` | 94 |
| **去重合计** | **543**（其中 205 条是 f-string 模板） |

这些文案分布在 80 多个文件里，逐处改写不现实（改一处忘一处 = 一半用户看到中文报错）。

两条硬约束：

- **`AppError.code` 是对外契约**——客户端按 `code` 分支（`not_found` / `forbidden` …），
  不能随语言变；
- **开关关着时错误响应体必须逐字节不变**——否则一上线就是行为变更。

## 2. 根因

缺的不是「翻译库」，是**一层消息层**：错误文案写在调用点上，没有集中的出口，
所以要么逐处改文案，要么在**唯一出口**统一翻译。

前端能逐处改（它只有界面文案，且集中在组件里），后端不能——`AppError` 有 446 处。
所以杠杆点必须落在 `AppError` 的构造上：**在那儿查一次表，446 处调用点一处都不用动**。

这也决定了另外两个选择：

- **词表是数据，不是代码**：放在 `backend/app/i18n/en.json`（`{"中文原文": "English"}`），
  与前端词表同构（中文原文即 key），不引入任何第三方翻译依赖；
- **语言从哪来**：请求头只能代表「浏览器语言」，而用户在本仓里存过语言偏好
  （服务端偏好表的 `"language"` 键），偏好应当优先于请求头。

## 3. 方案

### 3.1 唯一出口：`AppError.__init__`

`backend/app/core/errors.py:72`：

```python
localized = translate(message)
super().__init__(localized)
self.code = code          # ← 不变：客户端按 code 分支的契约
self.message = localized
```

`translate()` 在 `backend/app/core/i18n.py:228`：

- 开关关着 → 原样返回（恒等映射）；
- 目标语言是中文 → 原样返回；
- 词表里有 → 返回译文；
- **词表里没有 → 原样返回中文**，永远不抛错、永远不返回空串
  （翻译失败不能把请求搞挂）。

兜底文案与 `HTTPException` 的 `detail` 走 `backend/app/api/error_handlers.py:60`
的同一个 `translate()`；`AppError` 的 message 在构造时已翻过，这里再翻一次是幂等的
（译文是英文，不是词表里的中文键）。

### 3.2 词表

`backend/app/i18n/en.json`，格式 `{"中文原文": "English"}`，键就是后端源码里的中文原文。
生成方式是**机器生成**，不是手写：

1. AST 扫 `backend/app/**/*.py`，收集上表三类文案（字面量 + f-string 模板）；
2. 先从前端 `frontend/src/preferences/english.ts` 导入**能对上的部分**——
   实测 543 条里只有 5 条对得上（前端词表是界面文案，后端是错误文案，重合极少），
   对得上的以**前端为准**，保证界面与后端同一套口径；
3. 其余由机器翻译补齐，翻译后逐条校验：非空、译文里没有残留中文、
   占位符集合不变、技术标识（`EXECUTOR_COMMAND`、`mcp.json`、`JWT` …）没丢；
   校验不通过的条目**直接不收**（宁可留中文，也不给错译文）。

当前词表 **542 条**（候选 543 条，1 条因占位符是复杂表达式、
机器翻译把表达式里的中文也改了而校验不过，没收）。

> ⚠️ 设计稿（[gap-closing-plan.md](../planning/gap-closing-plan.md) §1.3）原以为「从 english.ts 机器导入能覆盖大部分」，
> 实测只覆盖 5/543，所以词表才需要机器翻译补齐。

> ⚠️ 英文是**机器翻译**的产物，个别地方会直译得有点生（比如「隔离执行器」被译成
> quarantine executor）。词表是纯数据文件，直接改 `backend/app/i18n/en.json` 里的值即可，
> 改完不用动任何代码；`backend/tests/platform/test_i18n.py` 的完整性检查只管「键还在不在」，
> 不管译文好不好。

### 3.3 f-string 模板（205 条）

带变量的文案（「API Key 名称 `{name}` 已存在」）没法按整串查表。做法：

- 词表里这类条目的 key 就是**模板原文**（`{name}`、`{key!r}`、`{count:>3}` 原样保留）；
- 运行时先按整串精确匹配，匹配不上再把模板编译成正则
  （字面量 `re.escape`，占位符变成捕获组），按**字面量长度倒序**逐个试——
  更具体的模板先匹配，避免宽松模板抢走；
- 命中后把捕获到的值**按占位符名字**回填进英文模板（名字匹配，模板里换了顺序也不怕）；
- 回填不完整（有占位符没填上）就**放弃翻译、回落中文**。

### 3.4 语言从哪来：优先级

`backend/app/core/i18n.py:115`：

```
服务端偏好 Preference["language"]  >  Accept-Language 头  >  默认中文
```

- **偏好**：按**人**存（`Preference` 主键是 tenant_id + user_id + key，见
  `backend/app/services/identity/preferences.py:113`），所以同一个人换几把密钥登录看到的是同一份语言偏好。
  读取在 `backend/app/core/i18n.py:265`，写入 contextvar 在 `backend/app/core/i18n.py:292`。
- **请求头**：`Accept-Language` 解析在 `backend/app/core/i18n.py:83`——按 q 值从高到低取第一个
  受支持的（`q=0` 跳过），`"zh-CN"` / `"zh_CN"` / `"zh"` 都归一到 `"zh"`
  （`backend/app/core/i18n.py:66`；前端存 `"zh-CN"`、后端模板目录用 `"zh"`，两套命名并存，
  这里统一到短码）。
- **默认**：`zh`（`backend/app/core/i18n.py:42`）。

contextvar 放在 `backend/app/core/request_context.py:20`（请求头来的）与
`backend/app/core/request_context.py:24`（服务端偏好来的）。中间件在
`backend/app/api/middleware.py:50` 写请求头解析结果，在 `backend/app/api/middleware.py:110`
**成对 reset**——不 reset 会把上一个请求的语言带给下一个。

### 3.5 开关

`backend/app/core/config.py:475` 的 `server_i18n_enabled`（默认 **False**）。

关着时 `translate()` 是恒等映射：错误响应体与从前**逐字节**相同（`backend/tests/platform/test_i18n.py`
用精确字节比对钉住这一点）。

### 3.6 审计 reason

`backend/app/services/audit/service.py:51` 同样查表——审计视图是给人看的，界面是英文时 reason 也该是英文。

> ⚠️ **预期行为**：审计 `reason` 进了哈希链（`backend/app/services/audit/chain.py`），
> 所以**同类操作在不同语言下哈希不同**。这是有意的：审计记录本身也是语言的一部分，
> 翻译后的 reason 与原文是两条不同的记录。测试
> `test_audit_hash_depends_on_the_reason_language` 钉住了这个行为。

### 3.7 词表完整性（防漂移）

`backend/tests/platform/test_i18n.py` 用 AST 扫后端源码，断言**词表里的每个 key 都真的存在于源码**，
方向是「词表 → 源码」：源码改了文案而词表没跟上，测试就红。

## 4. 边界

- **开关默认关**：不主动开的话，行为与从前逐字节一致。
- **查不到就原样返回中文**：不是所有文案都有译文（尤其是模板占位符复杂的、
  机器翻译校验不过的），这些在英文界面下仍然是中文——这是刻意的：宁可给中文，不给错译文。
- **`code` 不随语言变**；只有 `message` 变。
- **只翻「面向用户的文案」**：人设档案（`backend/app/services/persona/mbti_profiles.py`）、
  工作流 DSL（`packages/workflow-dsl/src/prism_workflow_dsl/__init__.py`）这些是**内容数据**，不是文案，不进词表。
- **渠道文案不翻**：`backend/app/services/channels/`（以及渠道网关包
  `packages/gateway/src/prism_gateway/`）里那些是**发给平台用户**的
  （钉钉 / 企业微信用户的），与界面语言是两个受众，本次一律保持中文。
- **服务端偏好需要接线**（见 §6）：没接线之前，只有 `Accept-Language` 生效。

## 5. 明确不做

- **不做 ICU 消息格式**（复数、性别、日期格式化）——错误文案用不上，引入依赖不值。
- **不做按请求体 / 查询参数传语言**——语言是「这次调用用哪种语言」，请求头 + 服务端偏好两条路够了。
- **不做词表热更新 / 运行时改词表**——词表是仓库里的数据文件，改了发版。
- **不做内容数据的翻译**（人设、DSL、提示词模板、知识库正文）。
- **不做渠道消息的翻译**（另立受众，另做策略）。
- **不引入第三方翻译依赖**（babel / fastapi-babel 等）——词表是数据，运行时零依赖。
- **不改前端**：前端词表已在本仓维护，服务端词表从它导入，不做双份维护。

## 6. 接线说明（需要仓库统一接线的一步）

服务端偏好要盖过 `Accept-Language`，必须在**鉴权解析出「人」之后**把偏好写进 contextvar。
这一步要落在鉴权依赖里（`backend/app/api/deps.py` 的 `get_principal()`），
在本仓属于共享文件，本次改动没有动它。接线方式（两行）：

```python
# backend/app/api/deps.py 顶部
from app.core.i18n import apply_preference_locale

# get_principal() 里，resolve_principal_user(db, principal) 之后：
principal = resolve_principal_user(db, principal)
# 服务端语言偏好优先于 Accept-Language（见 docs/features/operations/server-i18n.md）
apply_preference_locale(db, principal.user_id)
```

接上之后，`backend/tests/platform/test_i18n.py` 里那条
`test_server_preference_wins_over_accept_language` 会自动从「跳过」变成「断言」。

另外两处**共享文件**也需要统一接线：

- `docs/features/README.md`：把本文加进功能索引（否则 `scripts/check_docs_contract.py`
  的「功能文档索引」检查会报「文档没有进索引」）；
- `docs/features/planning/octop-feature-inventory.md:211`：把「国际化 i18n」那一行的状态从
  🟡（后端消息保持原语言）更新为已实现。
