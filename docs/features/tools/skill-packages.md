# 技能包与 SkillHub

> 状态：**已实现**（整包资源安装 / 卸载 + 本地目录市场）

## 1. 从「一个 SKILL.md」到「一个包」

[本地技能导入](local-skill-import.md) 已经能导入单个 `SKILL.md`：正文进数据库，
按 `Agent.skill_names` 绑定，注入 system prompt。

它缺的是**整包资源**——一个技能往往不只有一段提示词，还有模板、示例、
图表、术语表。`SKILL.md` 里的 `instructions` 存进 `Skill.instructions` 一列，
资源文件没地方放。

所以这里把「技能」拆成两半：

```text
技能包（zip / 目录）
  ├─ SKILL.md        # frontmatter（name / description）+ 正文 → 数据库
  └─ 其它资源文件    # 模板 / 示例 / 图片 → 文件系统
```

安装 = 解析 `SKILL.md` 建技能记录 + 把资源落到磁盘。
卸载 = 删技能记录 + 删资源目录。

## 2. 包格式与安全边界

`SKILL.md` 放在包根目录或它的一层子目录里，frontmatter 复用现有的
`parse_skill_markdown`（只读 `name` / `description`）。

**资源文件有后缀白名单**，只放静态数据：

```text
.md .txt .json .csv .yaml .yml .html .htm .pdf .png .jpg .jpeg .gif .svg
.webp .xlsx .docx
```

**可执行后缀一律拒绝**（`.py` / `.sh` / `.bat` / `.ps1` / `.exe` / `.dll` /
`.so` / `.jar` …）。理由和插件市场一样，但**信任级别不同**：

| | 内容 | 安装权限 |
|---|---|---|
| 技能包 | 提示词文本 + 静态资源 | `write:skills`（租户管理员） |
| 插件包 | 可执行代码 | 平台超管（见 [plugin-protocol.md](plugin-protocol.md) §3.3） |

技能不是代码：装进来只是往 system prompt 里加一段文本，和租户管理员
「编辑技能正文」是同一信任级别，所以不需要抬到平台超管。

三条护栏：

- **压缩包体积** ≤ 16 MB，**解压后总大小** ≤ 64 MB（zip 能把 1 MB 压成几 KB，
  只看压缩包大小挡不住膨胀）；
- **文件数** ≤ 200（防「几万个空文件」）；
- **zip-slip**：逐个成员校验相对路径（`safe_relative_path`），`../` 开头的一律拒绝，
  符号链接也拒绝；不用 `zipfile.extractall`。

## 3. 存储

- **技能正文**照旧进数据库（`Skill.instructions`）；
- **资源文件**落文件系统：`<artifact 根>/skills/<tenant_id>/<skill_name>/`，
  `Skill.package_dir` 里存**相对路径**（部署目录变了老数据仍然指向正确的地方）；
- `Skill` 表加两列：`package_source`（空 = 手工/导入；有值 = 来自包）与
  `package_dir`（资源目录的相对路径）。

## 4. SkillHub（本地目录市场）

技能页另有「SkillHub.cn」入口。该入口通过本地后端搜索在线目录，按所选版本下载 ZIP，
经过与本地包相同的校验后安装到当前租户。安装需要 `write:skills`，可在技能页绑定 Agent。
带脚本、二进制或其他不受支持文件的在线包会被拒绝。接口说明见
[SkillHub Open API](https://github.com/Tencent/skillhub/blob/main/docs/api/skills.md)。

Hub 目录从环境变量 `SKILL_HUB_DIR` 读；为空时用仓库内置的 `backend/hub/skills`。
每个子目录是一个技能包条目，条目 id 就是子目录名。

流程：

```text
把技能包放进 hub 目录（或上传 zip）
  → GET /skill-hub 浏览、搜索
  → POST /skill-hub/{id}/install 装进当前租户
  → 在「Agent 管理」或「技能」页把它绑给 Agent
```

## 5. 接口

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/skill-hub` | `read` | 列出 hub 条目，支持 `q` 关键词 |
| `GET /api/v1/skill-hub/{entry_id}` | `read` | 条目详情（含资源文件清单） |
| `POST /api/v1/skill-hub/{entry_id}/install` | `write:skills` | 装进**当前租户** |
| `DELETE /api/v1/skill-hub/{entry_id}` | `write:skills` | 从 hub 删条目 |
| `POST /api/v1/skill-hub/upload` | `write:skills` | 上传 zip 到 hub（multipart） |
| `GET /api/v1/skill-packages` | `read` | 列出当前租户里**从包装的**技能 |
| `DELETE /api/v1/skill-packages/{skill_name}` | `write:skills` | 卸载已安装的技能包 |

同名技能重复安装 → 409；卸载时被 Agent 引用 → 409，`details.referenced_by`
给出引用者；上传不是合法 zip / 没有 `SKILL.md` / 含可执行文件 / 路径逃逸 → 422。

上传端点单独成模块（`skill_package_upload.py`）：`UploadFile` / `File(...)` 会让
FastAPI 在**注册路由时**就要求 `python-multipart`，缺依赖会让整个应用起不来，
所以按依赖是否存在二选一注册，缺失时该端点返回 501。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 包解析 / 校验 / 安装 / 卸载 / hub 目录 | `backend/app/services/skills_catalog/skill_package.py` |
| 接口 | `backend/app/api/v1/tools/skill_package.py` |
| 包上传（multipart，依赖缺失时降级 501） | `backend/app/api/v1/tools/skill_package_upload.py` |
| frontmatter 解析（复用） | `backend/app/services/skills_catalog/skill_import.py` |
| 引用者查询（复用） | `backend/app/services/skills_catalog/skills.py` |
| 路径安全（复用） | `backend/app/services/artifacts/service.py` |
| 前端 | `frontend/src/features/skills/SkillsPanel.tsx` |

## 7. 测试

`backend/tests/skills/test_skill_package.py` 覆盖：安装后技能入库、资源落盘；
含可执行后缀的包被拒且**没有文件落盘**；zip-slip 被拒且目标目录之外没有文件
被写出来；同名重复安装 409；卸载被引用的技能 409（带 `referenced_by`）；
卸载未被引用的 204 且资源目录被删；hub 搜索命中与落空；viewer 403；
跨租户看不见也卸不掉。
