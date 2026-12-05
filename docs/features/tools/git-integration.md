# Git 仓库操作（git-integration）

让 Agent 与管理员通过平台查看和操作**代码仓库**：状态、改动差异、提交记录，
以及暂存与提交。

移植自 Octop 的 git 能力（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/git/`。

## 1. 搬了什么，没搬什么

| Octop | 本项目 | 说明 |
| --- | --- | --- |
| `infra/git/target.py` | `backend/app/services/git/target.py` | 仓库根 + **路径越界校验**，基本照搬 |
| `infra/git/repo.py` | `backend/app/services/git/repo.py` | status / diff / log / stage / unstage / commit |
| `infra/git/binary.py` | ❌ 不搬 | 上游是 Docker 沙箱执行目标，我们只做本机目录 |
| `infra/git/message.py` | ❌ 不搬 | 那是提交信息模板（纯文案） |

另外加了一层上游没有的东西：**允许范围**（`backend/app/services/git/repositories.py`）。

## 2. 范围：哪些仓库能被操作

范围有两个来源，**取并集**：

1. **`.env`（运维）**：`GIT_REPOSITORY_ROOTS`，逗号分隔的**绝对路径**：

```bash
GIT_REPOSITORY_ROOTS="D:/github/open-agent-os,D:/github/other-repo"
```

2. **界面（平台超管）**：`组织与权限 → 仓库目录`，保存到
   `<ARTIFACT_DIR>/config/git-repository-roots.json`，**保存即生效**，不必重启。
   这一层只能追加，删不掉 `.env` 里的条目——运维的底线不该被界面改掉。

为什么界面入口放在「组织与权限」而不是「代码仓库」页：这些是**宿主机路径**，
加一条就等于允许平台读写那个目录（`stage` / `commit` 会真的改动别人的仓库），
属于平台级授权，所以只开给**平台超管**（`require_platform_admin`），并写审计
（`git.roots.updated`）。普通成员只能看到仓库名，看不到它落在哪。

- **两边都空 = 不开放 git 能力**：既不注册 `git.*` 工具，也不注册 `git` 内置技能，
  七个业务接口一律返回 422（功能关着，不是资源不存在）。
- 范围**之外**的路径一律拒绝，包括「看起来在里面」的软链接越界。
- 指向仓库内**子目录**时，会向上找到真正的仓库根——否则 git 报出来的路径口径
  和统计口径就跟着子目录走了。

为什么不让界面全权决定：Octop 的工作区是「当前会话绑定的那一个目录」，我们是多租户平台：
仓库路径由用户给，而 git 的写操作会动别人的仓库，所以范围必须有一层不由使用者掌控的基线。

## 3. 路径安全

所有对外入口（diff / stage / unstage / commit）都先过 `GitTarget.resolve_path`，
拿不到仓库内的相对路径就直接 422，**不给 git 看到**：

- 空路径、绝对路径、盘符路径一律拒绝（只接受仓库相对路径）；
- 路径里不允许 `..`；
- 拼出的绝对路径必须仍在仓库根之内（顺带挡住符号链接越界）。

模型能给的只有「仓库标识 + 仓库内相对路径 + 提交信息」，
所有 git 命令的参数都是代码里写死的，**没有任意命令执行面**。

## 4. 工具（`git.*`）

| 工具 | 作用 | 写操作 |
| --- | --- | --- |
| `git.status` | 当前分支、领先/落后、哪些文件改了（新增/修改/删除） | 否 |
| `git.diff` | 单个文件的差异内容 | 否 |
| `git.log` | 最近的提交记录 | 否 |
| `git.stage` | 把文件加入暂存区 | 是 |
| `git.unstage` | 把文件移出暂存区（内容不变） | 是 |
| `git.commit` | 提交暂存区里的内容 | 是 |

**默认不注册**：只有划定了 `git_repository_roots` 才会注册到租户的工具表。
注册之后仍然要**服务端策略放行**才可见——和 `skill.*` 同一套姿态。

配套的内置技能 `git`（`backend/app/builtin_skills/git/SKILL.md`）与工具同一个开关：
前提不满足就不播种——给模型一段指令却让它去调不存在的工具，只会让它反复尝试。

## 5. HTTP 接口

| 端点 | 作用 | 权限 |
| --- | --- | --- |
| `GET /api/v1/git/repositories` | 列出允许操作的仓库 | `read` |
| `GET /api/v1/git/roots` | 允许的仓库目录（含来源 env / ui） | 平台超管 |
| `PUT /api/v1/git/roots` | 整表替换界面配置的仓库目录 | 平台超管 |
| `GET /api/v1/git/status` | 仓库状态 | `read` |
| `GET /api/v1/git/diff` | 单文件差异（`staged` 看已暂存） | `read` |
| `GET /api/v1/git/log` | 提交记录 | `read` |
| `POST /api/v1/git/stage` | 加入暂存区 | `invoke:tools` |
| `POST /api/v1/git/unstage` | 移出暂存区 | `invoke:tools` |
| `POST /api/v1/git/commit` | 提交 | `invoke:tools` |

写操作要 `invoke:tools`：它们会真的改动别人的仓库，权限档位和「调用工具」一致。
`PUT /git/roots` 保存后会把 `git.*` 工具与 `git` 内置技能补播种到当前租户——
「配好了却没有工具」比「没配」更让人困惑。


## 6. 读操作与写操作的差别

读操作（status / diff / log）额外带 `--no-optional-locks -c core.fsmonitor=`：

仓库自己的配置里可以挂 `core.fsmonitor` 钩子（那是个可执行程序），
关掉它就免得**我们后台的查询**顺手把仓库配置里的钩子跑起来。
写操作是用户明确发起的，不加这层限制。

其余的加固：

- 读操作带 `--no-ext-diff`：用户配了外部 diff 驱动（如 difftastic）时，
  输出仍然是统一 diff 格式。
- 状态用 `git status --porcelain=v2 --branch -z -uall`：未跟踪文件逐个列出，
  每个文件才有行数、才能按文件粒度定位。
- 未跟踪文件没有索引可比，`git.diff` 会退化成 `git diff --no-index`（和 null 比），
  照样给得出内容。
- 还没有首个提交时（没有 HEAD），`git.unstage` 用 `git rm --cached` 而不是
  `git restore --staged`——后者在 unborn 分支上会失败。

## 7. 刻意不做

- **`push` / `pull` / `merge` / `rebase` / `reset --hard`**：会改动远端或改写历史。
  上游有 `push_branch`，我们**没有搬**——平台的第一版只做本地的读与写，
  远端交互留给真正需要它的场景。
- **分支管理**（建分支、切分支、合并策略）：不在第一版范围内。
- **沙箱执行**：上游的 `binary.py` 要在容器里跑 git，我们只做本机目录；
  容器内的执行由集成方另行接线。

## 8. 测试

`backend/tests/execution/test_git_service.py`：在临时目录里**建真仓库**（真的 `git init`、
真的提交），覆盖状态、差异、提交记录、暂存与提交、路径越界拦截，
以及范围划定（留空不开放、范围外拒绝、子目录向上找仓库根）。

## 9. Octop 许可

本功能移植自 Octop（MIT License, Copyright (c) Octop contributors）：

- `src/octop/infra/git/target.py` → `backend/app/services/git/target.py`
- `src/octop/infra/git/repo.py` → `backend/app/services/git/repo.py`

MIT License，详见 `Octop/LICENSE`。
