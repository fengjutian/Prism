# 产物中心（租户级产物列表 + 前端界面）

> 对标对象：Octop「工作区文件 / 产物浏览」（V0.3 Execution 配套）
> 状态：**已实现**
> 目标版本：V0.3

## 1. 问题

隔离执行器产出的新文件落在 `ARTIFACT_DIR/<tenant>/<conversation>/<invocation>/…`，
数据库里有一条 `ToolArtifact` 索引记录。但**只有一条路能碰到它们**：

```
GET /tool-invocations/{invocation_id}/artifacts
```

也就是说：**必须先知道某一次调用的 `invocation_id`，才能看到那一次的产物。**

用户手上通常只有「某次运行」或「某个工具」，没有 invocation id。于是：

- 跑完 20 次容器，想找其中一份 CSV，找不到；
- 想把一份产物喂给下一个工具（见
  [executor-input-mounts.md](executor-input-mounts.md)），需要拿到产物的 id，
  但界面里根本没有地方能看到这个 id。

后端其实早就有 `GET /artifacts/{artifact_id}/download`，
**下载接口存在、列表接口不存在**——这是明显的缺口。

## 2. 根因

产物索引的查询入口是按 invocation 组织的，因为产物是「一次调用的产物」，
`invocation_id` 天然是它的归属键。

但**归属键不等于检索维度**。用户脑子里的检索维度是：
「这个租户最近产出了什么」「这个工具产出了什么」「这次运行产出了什么」，
而不是「第几次调用产出了什么」。

`ToolInvocation` 与 `ToolArtifact` 一对一不到（一次调用可以产出多个文件，
也可以一个都没有），所以拿 `invocation_id` 当唯一入口，
等于**强迫用户去猜一个内部 id**。

## 3. 方案

### 3.1 后端：租户级列表接口

`GET /api/v1/artifacts`（`backend/app/api/v1/tools/artifacts.py` `list_artifacts`）：

- 可选过滤：`run_id`、`conversation_id`、`agent_id`、`tool_name`；
- 分页：`limit` / `offset`，与仓库其它列表接口一致；
- 返回 `Page[ToolArtifactRead]`——**只返回索引，不返回文件内容**。

`agent_id` 是「该智能体名下的全部产物」：产物表没有 agent 列，按 `Run.agent_id`
反查，于是它天然跨会话。会话产物抽屉（`frontend/src/features/chat/composer/ChatArtifacts.tsx`）
用的就是这个视角，并且**按 200 条一页拉完**再渲染——用户要的是「全部」，
不是「最近 20 条」。

租户隔离不用自己写：`ToolArtifact` 是 `TenantScoped`
（`backend/app/models/entities.py:399`），ORM 事件会把租户条件注入所有 SELECT，
所以这个接口天然看不到别人的产物。

排序按 `created_at` 倒序——最新产出的排前面，符合"我刚跑完的东西在哪"的直觉。

### 3.2 前端：第 10 个视图「产物」

`frontend/src/features/artifact-center/ArtifactPanel.tsx` 的 `ArtifactPanel`：

- 左侧筛选：工具名、运行 ID（留空表示全部）；
- 右侧表格：路径 / 工具 / 大小 / 生成时间 / 产物 ID / 操作；
- **下载**：走 `frontend/src/api.ts` 的 `downloadArtifact`——
  下载接口要 `Authorization` 头，所以不能用普通 `<a href>`，
  得自己取 blob 再触发保存；
- **预览**：Word 走 `/preview` 转 Markdown；图片走 `/content` 取回原始字节，
  转成 object URL 直接渲染（列表里是缩略图，点开是大图），
  所以图片**不需要先下载**就能看。取回的 object URL 按产物 id 全页复用，
  缩略图和大图共用同一份字节；
- **复制 ID**：产物 id 就是输入挂载参数（`file_id`）要填的值，
  复制按钮把这个闭环接上。

产物 ID 在表格里显示前 8 位（够区分），完整值放在 `title` 属性里，
并且用 `user-select:text` 保证**可以手动选中复制**——
剪贴板 API 在非安全上下文里可能不可用，不能把它当唯一入口。

### 3.3 会话里的「产物」抽屉：文件浏览器 + 产物列表

`frontend/src/features/chat/composer/ChatArtifacts.tsx` 打开后是两个页签：

- **文件**（默认）：`WorkspaceBrowser` 只读浏览该 Agent 的**工作目录**（桌面端选中的
  那个文件夹，`LOCAL_DIRECTORY_CONFIG_FILE`）。面包屑 + 文件夹/文件两列（大小、修改时间），
  点文件夹进下一层，图片点「预览」直接出大图，其他文件走下载。数据来自
  `GET /agents/{agent_id}/workspace`；授权快照与 Agent 记录不一致时返回 409，
  界面提示重新授权。
- **产物**：执行器产出（`ToolArtifact`）的完整列表，按 Agent 跨会话拉全量。
  列表上方还会多一个「本地文件（本次运行）」分区：按该会话最近一次运行的时间窗，
  列出工作区里新增/修改的文件（命令、`local_directory.write`、终端写出来的都在这里）。
  它**只展示**，不登记产物索引，所以没有「添加为输入」按钮——这是「产物」与
  「本地文件」的语义分界（见 §3.1：产物必须是平台收集、可再次挂载的文件）。

为什么要有第一页：`产物` 只覆盖执行器写进 `output/` 的文件，而用户眼里的「产物」
常常是工作目录里已有的 `assets/`、`reference/`、`home.txt` 这些文件——它们既不进
产物索引，以前也没有任何界面入口，于是「产物」看起来是空的。

## 4. 边界（不做什么）

- **不返回文件内容**。列表只有索引，内容一律走下载接口。
- **不做删除**。产物记录与文件都不提供删除入口：审计与产物同一思路，
  记录先于清理，清理交给运维侧的保留策略。
- **不做全文检索**。只按 `run_id` / `tool_name` 过滤，不对路径做模糊匹配——
  产物路径是容器内相对路径，模糊匹配的收益远小于误匹配的代价。
- **不开放跨租户查询**。没有 `tenant_id` 参数，也不做"管理员看所有租户"。
- **不改变下载语义**：仍然是 `application/octet-stream` + attachment，
  避免用户可控内容在 API origin 下被当 HTML 渲染。

## 5. 验证

- `backend/tests/execution/test_executor.py` 新增 5 条：跨调用列出、两种过滤条件命中与不命中、
  分页边界（`limit=0` / `offset=-1` 返回 422）、**跨租户不可见**、下载头是 attachment。
- `frontend/e2e/smoke.py` 新增一步：切到「产物」视图，断言表头或空态出现。
  （本机没有 Docker，产物列表为空是正常的——这一步验证的是视图接线与接口联通。）

## 6. 与输入挂载的关系

两个特性是配套的：

```
产物中心（找到 id）──→ 工具参数 file_id ──→ 输入挂载（只读挂进容器）
```

没有产物中心，用户拿不到 id，输入挂载就只能由人手工从日志里翻——
那等于这个特性没有入口。
