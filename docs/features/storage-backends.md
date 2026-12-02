# 存储后端抽象（StorageBackend）

> 对标对象：Octop `api/routers/storage_backends` + `infra/backend`（多后端注册表 + 凭据掩码 + 探活）
> 状态：**已实现**（协议 + 本地实现 + 可插拔注册；只落地了 local 一种实现）

## 1. 问题

产物（工具在工作区生成的文件）与技能资源（技能包解出来的静态文件）以前**直接写文件系统**：

| 落点 | 位置 | 做法 |
|---|---|---|
| 工具产物 | `backend/app/services/artifacts.py` | 拼 `<artifact_dir>/<tenant>/<invocation>/<相对路径>` → `resolve()` → 包含性复检 → `mkdir` → `shutil.copyfile` |
| 技能资源 | `backend/app/services/skill_package.py` | 拼 `<artifact_dir>/skills/<tenant>/<skill>/…` → `mkdir` → `copyfile`；删除时 `shutil.rmtree`；列举时 `rglob("*")` |

于是「东西存在哪」这件事散落在好几个服务里，每个服务各自：

- 拼一遍路径（拼法还不完全一样：一个拼三级，一个拼四级）；
- 自己写一遍「这个路径安不安全」的判断；
- 自己处理复制、递归列举、递归删除。

要接一个对象存储（S3 / OSS / MinIO），就得把这几处挨个改一遍，而且**每改一处就多一个可能漏掉的安全判断**。

## 2. 根因

不是「缺一个 S3 客户端」，而是**缺一层「命名空间」抽象**。

产物与技能资源有个共同点：它们都不是「一个本地文件」，而是**「一个受管命名空间里的一个 key」**。key 的语义（相对 POSIX 路径、不能越界、不能是绝对路径、不能带盘符）在所有后端上都必须一致；而「怎么落盘、怎么列举、怎么递归删」是每个后端自己的事。

这两件事混在一起写，就必然出现「每个后端实现各抄一份路径校验」的局面——抄漏一处就是一次目录穿越。

## 3. 方案

### 3.1 协议

`backend/app/services/storage/base.py`：

```python
@runtime_checkable
class StorageBackend(Protocol):
    # 命名空间操作：只认 key，跨后端语义一致
    def write_bytes(self, key: str, data: bytes) -> None: ...
    def write_from(self, key: str, source: Path) -> None: ...
    def read_bytes(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def list_keys(self, prefix: str = "") -> list[str]: ...
    def delete_prefix(self, prefix: str) -> None: ...
    # 宿主机出口：把 key 换成一个真实路径
    def materialize(self, key: str) -> Path: ...
    def root_path(self) -> Path | None: ...
```

**为什么有 `materialize` 这个「不干净」的出口。** 有两个消费方必须要**宿主机上的真实路径**，协议本身满足不了：

- 产物下载：`backend/app/api/tool_routes.py` 把路径交给 `FileResponse`；
- 输入挂载：`backend/app/services/artifacts.py` 的 `resolve_input_mounts()` 把路径交给 Rust 执行器去挂载容器。

所以协议必须留这个出口。拿不到真实路径的实现（远端对象存储）**诚实地返回 `None`**，而不是编一个假的出来——假装能 materialize 的后端会在下载时给出「文件不存在」这种没法排查的错。

### 3.2 key 的语义

`backend/app/services/storage/keys.py`：

- `safe_relative_path(raw)` —— **从 `artifacts.py` 整体搬过来的**，函数体逐字不变，包括那条「`.` 归一化之后 parts 是空的」的修复。它是 zip 解压与产物收集的地基，多处复用。
- `normalize_key(raw)` —— 在它之上只多一条前置规则：**绝对路径直接拒绝**。

为什么 `safe_relative_path` 单独放一个模块：它原先住在 `artifacts.py`，但产物落盘收口到协议后面之后，key 的校验规则必须**和协议待在一起**——否则每个后端实现都要自己抄一份路径校验，抄漏一处就是一次目录穿越。

为什么 `normalize_key` 要比 `safe_relative_path` 更严：`safe_relative_path` 是给「不可信上报路径」用的归一化器，它会把 `/a/b` 变成 `a/b`（剥掉前导斜杠）。但存储 key 不是上报路径，它是命名空间里的**地址**——同一个 key 在任何后端上必须指向同一个东西。前导斜杠的写法在本地后端上无所谓，在别的后端上就可能变成「桶根目录」。

### 3.3 本地实现

`backend/app/services/storage/local.py` 的 `LocalStorageBackend(root)`：

- 根目录解析算法与改造前的 `artifact_root()` 完全一致：`Path(root).expanduser().resolve()`；
- 落盘顺序照抄改造前：拼路径 → `resolve()` → `is_relative_to(root)` 包含性复检 → 建父目录 → 复制；
- 复制用 `shutil.copyfile`（**不是** `copy2`）：只复制内容，不复制权限位；
- `list_keys` 用 `os.walk(followlinks=False)` 而不是 `rglob`：目录软链会让 `rglob` 无限递归下去；软链指向的文件也跳过——它不是一份独立的内容。

### 3.4 可插拔注册

`backend/app/services/storage/registry.py`：

```python
register_storage_backend(name, factory)   # 注册（或覆盖）一个后端
available_storage_backends() -> list[str]
get_storage_backend() -> StorageBackend    # 按 settings.storage_backend 取
```

**为什么每次都重新构造后端。** 测试与部署随时会改配置（`monkeypatch.setattr(settings, "artifact_dir", ...)` 就是这么用的）。如果这里在 import 时把后端缓存下来，改了配置就「看起来没生效」——那是最难查的一类 bug。所以 `get_storage_backend()` 每次调用都重新读配置、重新构造。

未注册的名字抛 `AppError`，消息里列出可用的名字（而不是静默回落到 local——静默回落会让「配错了」这件事永远查不出来）。

`local` 在模块导入时就注册好：默认配置 `STORAGE_BACKEND=local` 就是它。

### 3.5 收口点

| 原来 | 现在 |
|---|---|
| `artifacts.py` 的 `ArtifactStore.persist()` 自己拼路径 + `copyfile` | 拼 key（`<tenant_id>/<invocation_id>/<相对路径>`，**拼法一字未改**）→ `backend.write_from(key, source)` |
| `artifacts.py` 的 `stored_path()` 自己拼路径 + 包含性复检 | `backend.materialize(key)` |
| `skill_package.py` 的资源目录写入 / 列举 / 删除 | `backend.write_from` / `backend.list_keys(prefix)` / `backend.delete_prefix(prefix)` |

**逐字节不变怎么保证的：**

1. key 的拼法与原来落在磁盘上的相对路径**逐字相同**（`<tenant_id>/<invocation_id>/<relative_path>`）；
2. 写入用 `shutil.copyfile`（只复制内容），不重新编码、不改换行；
3. sha256 仍是对**同一份字节**求值（`artifacts.py` 的 `_CHUNK = 1024*1024` 分块不变）；
4. 路径安全语义不变：`safe_relative_path` 的每一个分支都保留，包含性复检也从「拼路径后 `is_relative_to`」变成「后端内部同样做」。

### 3.6 留在本地的东西

**知识库的暂存区保持本地**（`backend/app/services/knowledge_base/index_jobs.py` 的 `staging_root()`）。它是「上传原件的处理中暂存区」，处理完即删、还有 24 小时孤儿清理，本质是本地临时区；放远端既没有意义也会拖慢上传。

## 4. 边界与已知限制

**不做什么：**

- **不实现 S3 / OSS / MinIO 等远端后端。** 本批次只落地协议 + local 实现 + 注册机制。远端后端要单独处理两件事：① `materialize` 的语义（下载要先拉本地临时文件，钩载要能挂载）；② 凭据（Octop 那边是 `access_key` / `secret_key` + 掩码返回，本仓的 `Secret` 表目前只用于工具参数替换，尚未接入）。
- **不改数据库里存的相对路径。** `ToolArtifact.path` 与 `skills.package_dir` 存的都是相对路径，换后端时**不需要迁移数据**——这正是当初把相对路径而不是绝对路径存进库的原因。
- **不改暂存区。** 见 §3.6。
- **不提供管理界面。** 后端选择是运维配置（环境变量），不是运行时可切的东西。

**已知限制：**

- 远端后端必须实现 `materialize`，否则产物下载与输入挂载会失效。协议用 `root_path() -> None` 表达「拿不到真实路径」，但**没有在类型层面强制**远端后端在这两个场景下可用。
- `delete_prefix` 在本地实现里对空前缀是 no-op（不删根目录）；远端实现需要自己保证同样的语义。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/storage/base.py` | `StorageBackend` 协议、`StorageError` / `StorageKeyError` |
| `backend/app/services/storage/keys.py` | `safe_relative_path`（从 `artifacts.py` 搬来）、`normalize_key` |
| `backend/app/services/storage/local.py` | `LocalStorageBackend` |
| `backend/app/services/storage/registry.py` | 注册表与工厂 |
| `backend/app/services/artifacts.py` | 产物落盘 / 读取收口到协议 |
| `backend/app/services/skill_package.py` | 技能资源目录收口到协议 |
| `backend/app/core/config.py` | `storage_backend`（默认 `local`） |
| `backend/tests/test_storage_backend.py` | 协议自洽、key 安全、注册表、逐字节不变 |

## 6. 测试

`backend/tests/test_storage_backend.py` 覆盖：

1. 本地后端协议自洽：写 → 读 → 字节相同；`exists`；`delete`；`list_keys` 递归；`delete_prefix`；
2. key 安全：绝对路径、`..`、Windows 盘符、空串、超长（>400 字符）全部被拒；
3. 注册表：注册自定义后端后能取到；未注册的名字抛 `AppError`；**改 `settings.storage_backend` 后立刻生效**（惰性）；
4. **逐字节不变**：后端写出来的文件与直接 `shutil.copyfile` 写到同一路径的产物，字节完全一致、sha256 一致、路径一致；
5. 产物链路回归：`ArtifactStore.persist()` 之后文件落在 `<artifact_dir>/<tenant>/<invocation>/<relative>`，`stored_path()` 返回同一个真实路径。

改造前就有的测试（**不许修改，必须全绿**）：

```
backend/tests/test_artifacts_paths.py
backend/tests/test_executor.py
backend/tests/test_executor_inputs.py
backend/tests/test_knowledge_index_jobs.py
backend/tests/test_skill_package.py
backend/tests/test_tool_offload.py
```
