# 存储后端抽象（StorageBackend）

> 对标对象：Octop `api/routers/storage_backends` + `infra/backend`（多后端注册表 + 凭据掩码 + 探活）
> 状态：**已实现**（协议 + 本地实现 + WebDAV 远端实现 + 可插拔注册）

## 1. 问题

产物（工具在工作区生成的文件）与技能资源（技能包解出来的静态文件）以前**直接写文件系统**：

| 落点 | 位置 | 做法 |
|---|---|---|
| 工具产物 | `backend/app/services/artifacts/service.py` | 拼 `<artifact_dir>/<tenant>/<invocation>/<相对路径>` → `resolve()` → 包含性复检 → `mkdir` → `shutil.copyfile` |
| 技能资源 | `backend/app/services/skills_catalog/skill_package.py` | 拼 `<artifact_dir>/skills/<tenant>/<skill>/…` → `mkdir` → `copyfile`；删除时 `shutil.rmtree`；列举时 `rglob("*")` |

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

- 产物下载：`backend/app/api/v1/tools/artifacts.py` 把路径交给 `FileResponse`；
- 输入挂载：`backend/app/services/artifacts/service.py` 的 `resolve_input_mounts()` 把路径交给 Rust 执行器去挂载容器。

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

### 3.5 远端实现：WebDAV

`backend/app/services/storage/webdav.py` 的 `WebDavStorageBackend`。配置 `STORAGE_BACKEND=webdav` 即启用。

**为什么是 WebDAV 而不是 S3。** S3 要 SigV4 签名（自己实现或引 boto3），CI 里也验不了；WebDAV 就是普通 HTTP（`PUT` / `GET` / `DELETE` / `HEAD` / `PROPFIND` / `MKCOL`），用仓库里已有的 `httpx` 就能实现，不引新依赖，还能在测试里起一个本地假服务器把整条链路验完。

**为什么不用 MCP 的超时配置。** `mcp_timeout_seconds` 是「一次工具调用的预算」，与存储 I/O 语义完全不同。WebDAV 的往返是存储 I/O，局域网 / VPN 上 30 秒足够覆盖一次大文件 PUT，连接建立单独给 10 秒（连不上要早点失败，不要占满整个预算）。

**认证走 Basic，凭据不进 URL。** 配置里只有用户名与密码两项，凭据放在 `Authorization` 头里——URL 会进日志。根 URL 也不允许带 userinfo（带了直接 422）。

**`materialize` 是远端后端最麻烦的一环。** 产物下载要把它交给 `FileResponse`，输入挂载要把它交给 Rust 执行器，两者都要求宿主机上的**真实路径**——远端对象做不到这一点，只能**先落到本地缓存**再交出去：

- 缓存文件名是 `sha256(key)`（带原扩展名），落在受控的缓存目录里；
- **每次 `materialize` 都重新下载并原子覆盖**（先写临时文件再 `os.replace`）——远端对象会变，只缓存一次会把旧内容当成新的交给执行器；
- 缓存目录**不能用系统临时目录**：缓存里的文件会被执行器当作输入挂载（只读），它必须活到执行结束，不能被清理任务扫掉。默认 `<artifact_dir>/.webdav-cache`，可用 `STORAGE_WEBDAV_CACHE_DIR` 换到别的受控目录；
- 远端对象不存在时抛 `StorageError`（404），而不是返回一个不存在的路径。

**`root_path()` 诚实地返回 `None`。** WebDAV 的「根」是一个 URL，不是文件系统目录，编一个假的路径出来只会让调用方在别处炸掉。缓存目录用 `cache_dir()` 单独暴露。

**协议 9 个方法的落法：**

| 方法 | 远端动作 |
|---|---|
| `write_bytes` | `PUT`；父目录逐级 `MKCOL`（405「已存在」视为幂等） |
| `write_from` | 读出字节后 `PUT`，**只复制内容不复制权限位**（与 `shutil.copyfile` 同语义）；一次性读进内存以保证 `Content-Length` 与实际字节数严格一致 |
| `read_bytes` | `GET` |
| `exists` | `HEAD`（404 ⇒ False，其余异常状态抛错，**不谎报 False**） |
| `delete` | `DELETE`（404 幂等成功，与本地实现一致） |
| `list_keys` | `PROPFIND`，用 `Depth: 1` **逐目录下钻**而非 `Depth: infinity`（很多服务器直接拒绝无限深度，且它一次要遍历整棵树）；解析 `207 Multi-Status` 取 `resourcetype` 认目录，剥掉 base 前缀后过 `normalize_key` |
| `delete_prefix` | 先 `list_keys` 再逐个删；**前缀是目录时连目录一起删**，前缀是文件时不动它（与本地实现同为 no-op）；**空前缀永远不删**（不删远端根） |
| `materialize` | 下载到本地缓存目录并原子覆盖，返回真实路径 |
| `root_path` | `None`（远端根是 URL，不是路径） |

**HTTP 客户端每次操作新建。** 注册表每次调用都重建后端（见 §3.4），长驻 client 会泄漏。`follow_redirects=False`：重定向会把 `PUT` / `PROPFIND` 改写成 `GET`，用一个 200 假装成功——那比报错更难查。

### 3.6 收口点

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

### 3.7 留在本地的东西

**知识库的暂存区保持本地**（`backend/app/services/knowledge_base/index_jobs.py` 的 `staging_root()`）。它是「上传原件的处理中暂存区」，处理完即删、还有 24 小时孤儿清理，本质是本地临时区；放远端既没有意义也会拖慢上传。

## 4. 边界与已知限制

**不做什么：**

- **不实现 S3 / OSS / MinIO 等对象存储后端。** 已落地的是 **WebDAV**（§3.5）：纯 HTTP、不引新依赖、CI 里能用本地假服务器把整条链路验完。要接 S3 还要额外处理 SigV4 签名与 `access_key` / `secret_key` 的掩码返回（本仓的 `Secret` 表目前只用于工具参数替换，尚未接入）。
- **不改数据库里存的相对路径。** `ToolArtifact.path` 与 `skills.package_dir` 存的都是相对路径，换后端时**不需要迁移数据**——这正是当初把相对路径而不是绝对路径存进库的原因。
- **不改暂存区。** 见 §3.7。
- **不提供管理界面。** 后端选择是运维配置（环境变量），不是运行时可切的东西。

**已知限制：**

- 远端后端必须实现 `materialize`，否则产物下载与输入挂载会失效。协议用 `root_path() -> None` 表达「拿不到真实路径」，但**没有在类型层面强制**远端后端在这两个场景下可用。
- `delete_prefix` 在本地实现里对空前缀是 no-op（不删根目录）；WebDAV 实现保证同样的语义。
- WebDAV 的缓存目录**没有淘汰策略**（无 TTL、无清理任务）：缓存里的文件是给执行器当输入挂载用的，得活到执行结束。
- WebDAV 的大文件上传是**一次性读进内存**再 `PUT`（保证 `Content-Length` 与实际字节数严格一致），代价是内存峰值等于文件大小。没做「临时文件 + `MOVE`」的原子上传。
- WebDAV 没做并发写冲突处理（后写覆盖，没有 ETag / If-Match 乐观锁），也没做重试与退避。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/storage/base.py` | `StorageBackend` 协议、`StorageError` / `StorageKeyError` |
| `backend/app/services/storage/keys.py` | `safe_relative_path`（从 `artifacts.py` 搬来）、`normalize_key` |
| `backend/app/services/storage/local.py` | `LocalStorageBackend` |
| `backend/app/services/storage/webdav.py` | `WebDavStorageBackend`（远端实现 + 本地缓存） |
| `backend/app/services/storage/registry.py` | 注册表与工厂（`local` / `webdav`） |
| `backend/app/services/artifacts/service.py` | 产物落盘 / 读取收口到协议 |
| `backend/app/services/skills_catalog/skill_package.py` | 技能资源目录收口到协议 |
| `backend/app/core/config.py` | `storage_backend`（默认 `local`）、`storage_webdav_*` |
| `backend/tests/storage/test_storage_backend.py` | 协议自洽、key 安全、注册表、逐字节不变 |
| `backend/tests/storage/test_storage_webdav.py` | WebDAV 全链路（本地假服务器） |

## 6. 测试

`backend/tests/storage/test_storage_backend.py` 覆盖：

1. 本地后端协议自洽：写 → 读 → 字节相同；`exists`；`delete`；`list_keys` 递归；`delete_prefix`；
2. key 安全：绝对路径、`..`、Windows 盘符、空串、超长（>400 字符）全部被拒；
3. 注册表：注册自定义后端后能取到；未注册的名字抛 `AppError`；**改 `settings.storage_backend` 后立刻生效**（惰性）；
4. **逐字节不变**：后端写出来的文件与直接 `shutil.copyfile` 写到同一路径的产物，字节完全一致、sha256 一致、路径一致；
5. 产物链路回归：`ArtifactStore.persist()` 之后文件落在 `<artifact_dir>/<tenant>/<invocation>/<relative>`，`stored_path()` 返回同一个真实路径。

`backend/tests/storage/test_storage_webdav.py`（**39 条**）用一个本地假 WebDAV 服务器（`http.server` + 线程，实现 `PUT`/`GET`/`DELETE`/`HEAD`/`PROPFIND`/`MKCOL`）覆盖：

1. 往返：写 → 读，字节相同；`exists`；幂等删；
2. `write_from` 只复制内容；父目录逐级 `MKCOL`（已存在不报错）；
3. `list_keys` 递归列举；空目录返回空列表；
4. `delete_prefix`：目录前缀连目录一起删；**文件前缀不动它**；**空前缀不删远端根**；
5. `materialize`：返回**真实存在**的宿主机路径；同一 key 两次调用返回同一路径；**远端内容变了要重新下载**（不能拿旧缓存）；
6. 路径安全：绝对路径、`..`、Windows 盘符、空串、超长（>400 字符）全部被拒；
7. 注册与配置：注册表能取到 `webdav`；缺 `STORAGE_WEBDAV_URL` 时明确报错而不是静默回落到本地。

改造前就有的测试（**不许修改，必须全绿**）：

```
backend/tests/storage/test_artifacts_paths.py
backend/tests/execution/test_executor.py
backend/tests/execution/test_executor_inputs.py
backend/tests/knowledge/test_knowledge_index_jobs.py
backend/tests/skills/test_skill_package.py
backend/tests/tooling/test_tool_offload.py
```
