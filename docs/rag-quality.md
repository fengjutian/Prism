# 检索和 Agent 回归评测

以下命令在 backend 目录的测试环境执行。评测会创建密钥、Agent 和会话，请使用隔离测试数据库。

```sh
python -m pytest tests/platform/test_quality_gate.py tests/platform/test_managed_index.py tests/platform/test_evals.py
python -m app.evals --suite evals/baseline.json --suite evals/tools.json --json report.json
```

现有 CI 运行 pytest 和两个 JSON 套件。断言失败返回非零退出码。实际发布流水线需把这些检查设为必需。检索测试经知识库 HTTP 接口导入三组固定样本，要求 Recall@3 和 MRR@3 均为 1 并返回引用。该小样本用于发现回归，不能代表客户语料的实际准确率。

## 评测口径

- task_completion_rate 统计运行成功且全部用例断言通过的比例。
- expect.tool_results 按顺序比较工具名称和结果状态，包含预期拒绝。tool_accuracy 按标注用例统计，未校验参数语义。
- expect.reference_answers 是可接受答案列表。unsupported_answer_rate 表示去掉首尾空白后未精确命中的比例。适合封闭问答，同义改写也可能计为错误。开放回答需要额外的事实标注。
- usd_per_million 按输入、输出顺序配置每百万 token 的美元价格。known_cost_usd 只合计可计价样本，结合 priced_samples 阅读。设置 expect.max_cost_usd 后，缺少价格或 token 用量会失败。
- p95_latency_ms 使用消息请求耗时的最近秩分位数。expect.max_duration_ms 提供单例上限。未标注的指标返回 null。

## 本地版本化索引

CLI 仅供可信操作员使用。每个租户和库使用独立 SQLite 文件。不要把标准输入直接开放给远程用户。服务通过下述配置将本地索引接入现有知识库。

```sh
python -m app.services.knowledge_base.index_workspace demo.db tenant1 handbook
```

每次运行通过标准输入传入一行 JSON，按顺序分别运行。新库第一次构建的版本为 1，后续使用 build 输出的版本号。

```jsonl
{"action":"put","doc":"leave","content":"annual leave approval","source":"manual","readers":null}
{"action":"build"}
{"action":"activate","generation":1}
{"action":"search","query":"annual leave","principals":["staff"],"base_readers":["staff"],"rerank":false}
{"action":"sync","doc":"policy","path":"policy.txt"}
```

readers 为 null 时继承库权限，空数组拒绝全部访问，非空列表进一步收窄权限。检索同时检查当前和快照权限。content 为 null 表示逻辑删除，历史内容仍在本地库。检索结果含来源、文档版本、索引版本、段落序号和内容摘要值。

sync 首次导入已有 UTF-8 文件。再次同步时单侧变更自动传递，双侧冲突报错。通过 put 修改已关联文档时保持 source 为原文件的绝对 file URI 并保留 readers。同步不会传播删除。文件和数据库间没有跨资源事务，避免并发编辑。

切换嵌入配置后重新 build，再 activate。回滚时同时恢复旧模型配置和版本号。向量缓存以模型名称、维度和文本摘要区分，模型权重变化时应更换模型名称。构建仍扫描全部文档，查询在本地遍历授权分块。开启 rerank 会向已配置的重排服务发送查询和授权候选文本。

## 将索引绑定到知识库

先用真实租户 ID 和知识库 ID 构建文件，在后端环境中设置以下变量，将示例路径换为后端可读写的绝对路径并重启。

```dotenv
KNOWLEDGE_WORKSPACES='{"default":{"实际知识库ID":"D:/data/handbook.db"}}'
```

在知识库抽屉中选择「查看索引版本」，确认模型后切换。需要读权限、管理知识库权限和资源写授权。版本切换会影响整个库的后续检索。API 只接收库 ID 和版本号，路径由服务端配置决定。

已认证用户的普通检索测试和聊天自动召回会交替合并两套索引。聊天仍校验 Agent 白名单和库级资源权限。readers 可用 user:用户ID、key:凭据ID 和 role:角色名，任意一项匹配即通过该层。匿名、无身份的后台调用、元数据过滤查询、图谱和独立 knowledge_search 工具暂不使用托管索引。文件保留在原位置，不会随平台库删除自动清理。多副本部署需自行保证相同文件状态和版本切换一致性。

## 外部数据导入

在 backend 下执行以下命令之一。通过进程环境 KNOWLEDGE_SOURCE_URL 指定只读数据库连接或受信任 HTTPS 地址，后者可用 KNOWLEDGE_SOURCE_TOKEN 提供 Bearer 凭据。

```sh
python -m app.services.knowledge_base.enterprise_pull handbook.db default BASE_ID hr sql
python -m app.services.knowledge_base.enterprise_pull handbook.db default BASE_ID policies https
```

SQL 连接读取 knowledge_export 视图的 id、content、readers 列。HTTPS 返回 JSON 数组，例如 `[{"id":"leave","content":"年假说明","readers":["role:admin"]}]`。readers 必填，null 继承库权限，空数组禁止访问。显式 content 为 null 时逻辑删除，省略记录不删除。导入会生成待切换版本，收紧权限或删除会立即影响已激活的旧版本。请限制导入账户的权限，避免将个人凭据可见的内容按全库权限发布。

## 多副本共享快照

把构建和导入操作集中在一个可信工作区。全部后端副本使用同一个 REDIS_URL 主节点，并将目标知识库的 KNOWLEDGE_WORKSPACES 路径改为字符串 redis。例如 `{"default":{"BASE_ID":"redis"}}`。Redis 必须限制写入权限、开启持久化并禁止逐出索引。每次读取都会加载完整 SQLite 快照，文件上限为 32 MiB。要求 Python 的 sqlite3 支持 serialize 和 deserialize。

```sh
python -m app.services.knowledge_base.shared_workspace default BASE_ID --file handbook.db --expected new
python -m app.services.knowledge_base.shared_workspace default BASE_ID
python -m app.services.knowledge_base.shared_workspace default BASE_ID --file handbook.db --expected REVISION
```

首次发布用 new。第二条命令查询当前 revision 和 active。更新时使用本轮构建所依据的 revision。冲突后检查当前发布历史，避免覆盖其他发布。首次发布继承本地激活版本，后续发布保留服务端激活版本。未激活时在知识库管理页切换。所有节点下一次查询读取同一份已发布的快照，进行中的请求可继续使用旧版本。只更新本地文件不会改变线上 ACL 或内容，撤权也要立即发布。Redis 不可用时跳过托管检索，不回退到旧文件。普通知识库仍可使用。多节点故障转移期间的数据持久性取决于 Redis 部署。

## 企业页面连接器

通过环境注入对应服务的 KNOWLEDGE_SOURCE_TOKEN，不要把令牌写入源码。KNOWLEDGE_PAGE_IDS 为 1 到 100 个页面 ID 的 JSON 字符串数组。KNOWLEDGE_PAGE_READERS 必须显式设置为非空数组，例如 `["role:admin"]`。每个导入批次共用这组本地权限。为不同权限的页面分批导入。不同站点使用独立的 source 名，避免 ID 重叠。

| 来源 | 配置及范围 |
| --- | --- |
| [SharePoint](https://learn.microsoft.com/en-us/graph/api/sitepage-get?view=graph-rest-1.0) | KNOWLEDGE_SHAREPOINT_SITE_ID 和 Microsoft Graph 访问令牌，读取 sitePage 的 canvasLayout 文本组件 |
| [Confluence Cloud](https://developer.atlassian.com/cloud/confluence/rest/v2/api-group-page/) | KNOWLEDGE_CONFLUENCE_CLOUD_ID、数字页面 ID 和 [OAuth 访问令牌](https://developer.atlassian.com/cloud/confluence/oauth-2-3lo-apps/)，读取 storage 正文 |
| [飞书云文档](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document/raw_content) | 飞书访问令牌和 docx 文档 ID，读取 raw_content 纯文本 |

```sh
python -m app.services.knowledge_base.enterprise_pull handbook.db default BASE_ID intranet sharepoint
python -m app.services.knowledge_base.enterprise_pull handbook.db default BASE_ID wiki confluence
python -m app.services.knowledge_base.enterprise_pull handbook.db default BASE_ID policies feishu
```

连接器只读指定页面，抓取失败或页面没有可读正文时终止导入。不会自动发现页面、下载附件、续签令牌、复制源 ACL 或传播源端删除。源端撤权、下架或删除时，需要另行收紧本地 readers 或写入删除记录并发布。导入完成后按需发布共享快照，再从管理页切换版本。

## 在线核验与纠正

在全部副本配置 `KNOWLEDGE_REVIEW_MODELS='{"default":{"AGENT_ID":"judge"}}'`，替换租户 ID、Agent ID 和可用的模型路由。仅对知识库问答 Agent 开启。核验使用本轮已授权、经过内容审核的知识上下文。确认复核模型允许接收这些资料。没有可用证据的问候、仅工具回答或无证据的续跑也会拒答。

启用后绕过语义缓存，等待模型生成完毕再放行正文，不向用户发送原始草稿或推理片段。首次核验不通过时只改写一次，改写结果必须再次通过核验。无证据、输出格式错误、复核不可用、超过 60 秒或再次失败时显示拒答。运行事件 knowledge.verification 记录结果。复核和纠正最多额外调用模型三次，使用同一网关的独立请求计费，运行主模型的 token 统计不包含额外调用。该策略不阻止工具执行，不能替代工具审批或执行回执验证。

## 开放式回答评测

在用例 expect 内配置 `"evidence_review":{"model":"judge","sources":["员工年假为15天。"]}`。将 judge 替换为可用模型路由。评测会将回答和证据发送给该路由，需先确认数据可发送。每句返回 supported、unsupported 或 contradicted，结果保存在 evidence_verdicts。服务检查句子覆盖和引文是否来自指定原文。缺证、冲突、伪造引文、格式错误和复核不可用都会使该用例失败。语义判断依赖复核模型，费用由网关单独处理，未计入被测回答的单例成本。
