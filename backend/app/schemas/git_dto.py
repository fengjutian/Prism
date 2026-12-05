"""git 相关的 DTO。

**这个文件是独立的**：只依赖 pydantic，不 import 本项目其它 DTO，
方便集成方把它合并进 `app/schemas/dto.py`。

数据结构与端点一一对应：

- `GitRepositoryRead` / `GitRepositoryListRead`：允许操作的仓库与列表；
- `GitStatusRead`：仓库状态（分支、文件改动、增删行数）；
- `GitDiffRead`：单文件差异；
- `GitCommitRead` / `GitLogRead`：提交记录；
- `GitPathsRequest` / `GitCommitRequest`：写操作（stage / unstage / commit）的入参。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class GitRepositoryRead(BaseModel):
    """一个允许操作的仓库根。"""

    id: str
    name: str
    path: str
    is_repo: bool


class GitRepositoryListRead(BaseModel):
    """仓库列表。"""

    repositories: list[GitRepositoryRead]
    total: int


class GitFileChangeRead(BaseModel):
    """一个文件的状态。"""

    path: str
    status: str
    staged: bool
    added: int | None = None
    removed: int | None = None
    orig_path: str | None = None


class GitStatusRead(BaseModel):
    """仓库状态快照。"""

    repo: str
    is_repo: bool
    git_available: bool
    branch: str | None = None
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    head: str | None = None
    files: list[GitFileChangeRead] = Field(default_factory=list)
    file_count: int = 0
    added: int = 0
    removed: int = 0


class GitDiffRead(BaseModel):
    """单文件差异。"""

    repo: str
    path: str
    diff: str
    truncated: bool = False


class GitCommitRead(BaseModel):
    """一条提交记录。"""

    hash: str
    short: str
    author: str
    date: str
    subject: str


class GitLogRead(BaseModel):
    """提交记录列表。"""

    repo: str
    commits: list[GitCommitRead] = Field(default_factory=list)
    total: int = 0


class GitPathsRequest(BaseModel):
    """stage / unstage 的入参。"""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(min_length=1, max_length=512)
    paths: list[str] = Field(min_length=1, max_length=200)


class GitCommitRequest(BaseModel):
    """commit 的入参。"""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(min_length=1, max_length=512)
    message: str = Field(min_length=1, max_length=4000)
    include_unstaged: bool = False


class GitStagedRead(BaseModel):
    """stage / unstage 的结果。"""

    repo: str
    paths: list[str] = Field(default_factory=list)


class GitRootEntryRead(BaseModel):
    """一条允许的仓库目录，带来源。"""

    id: str
    name: str
    path: str
    is_repo: bool
    # env = 运维写在 .env（界面删不掉）；ui = 界面添加
    source: str


class GitRootsRead(BaseModel):
    """允许的仓库目录清单（平台超管可见）。"""

    roots: list[GitRootEntryRead] = Field(default_factory=list)
    total: int = 0
    enabled: bool = False


class GitRootsUpdateRequest(BaseModel):
    """整表替换**界面配置**的那部分（`.env` 条目不受影响）。"""

    model_config = ConfigDict(extra="forbid")

    paths: list[str] = Field(default_factory=list, max_length=100)


class GitCommittedRead(BaseModel):
    """commit 的结果。"""

    repo: str
    commit: str
