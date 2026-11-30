# 执行器安全评审（Docker 隔离执行）

> 对象：`rust-executor/`（Rust 侧拼 docker 参数）+ `backend/app/services/{executor_client,artifacts,tool_executor}.py`
> 方法：**静态通读 + 单元测试**。本机 Docker 引擎不可用，**没有跑真实容器验证**——
> 这一点必须写在最前面，读者不能把"读代码觉得没问题"当成"验证过"。
> 评审日期：2026-11-30

## 1. 结论

整体设计是正确的：隔离全部交给 Docker，Rust 只负责拼参数、看超时、收输出；
参数是**固定模板**，不接受调用方传入 docker 选项。攻击面主要剩在
「容器 → 宿主机」的数据回传上，而这条路有两道独立校验。

本次评审修了 2 个问题（都不是实现漏洞，而是"防线没被验证"）：

| # | 问题 | 影响 | 处置 |
|---|---|---|---|
| 1 | CI 只跑 `cargo build`，**从不跑 `cargo test`** | 锁隔离参数的单测从未在 CI 执行，等于没有防线 | 已给两个 job 加 `cargo test --locked` |
| 2 | 产物收集"跳过符号链接"这条安全属性**只有注释、没有测试** | 将来有人改成跟随软链，没有任何东西会红 | 已补 2 条回归测试（顶层 + 嵌套目录），本机 24 条 Rust 测试通过 |

## 2. 已核实的控制点

### 2.1 容器隔离参数（`docker.rs::build_args`，模板固定）

| 参数 | 作用 | 单测 |
|---|---|---|
| `--network none` | 无网络出口 | ✅ `build_args_contains_isolation_flags` |
| `--read-only` + `--tmpfs /tmp:size=64m,mode=1777` | 根只读，只留受限临时区 | ✅ |
| `--cap-drop ALL` | 去掉全部 Linux capabilities | ✅ |
| `--security-opt no-new-privileges` | 禁止提权（setuid 无效） | ✅ |
| `--pids-limit` / `--memory` / `--memory-swap` / `--cpus` | 资源上限，swap 与 memory 相等（禁 swap） | ✅ |
| `--init` | 正确回收僵尸进程 | ✅ |
| `--rm` + 超时后 `docker kill` + `docker rm -f` | 不残留容器 | 代码路径 |
| `-v <workspace>:/workspace:rw` | **只挂本次调用的临时目录** | ✅ |
| 不挂 docker socket、不挂宿主机目录 | 没有逃逸通道 | 通读确认 |

`container_name()` 用 UUID，不会与并发调用撞名。

### 2.2 输入挂载（只读、只能来自租户产物）

- 来源只能是**数据库里当前租户登记过的产物**：`resolve_input_mounts` 不接受任意宿主机路径；
- 解析时经 `stored_path` 再做一次 `resolve()` + `is_relative_to(root)` + `is_file()`；
- 容器内目标路径由 `safe_input_target` 校验（拒绝绝对路径、`..`、盘符、`output/` 前缀）；
- **Rust 侧 `check_input_target` 再校验一遍**（同一套规则），一侧被绕过另一侧仍拦得住；
- 来源用 `symlink_metadata` 校验，**不是普通文件直接拒**（软链因此被挡在门外）；
- 挂载顺序保证 `:ro` 的输入覆盖 workspace 同名路径。

### 2.3 产物回传（容器 → 宿主机）

这是最值得担心的方向：容器能在 `/workspace/output/` 里放任意内容，包括软链。

1. Rust `artifacts::collect` 用 `symlink_metadata` 判断，**`is_symlink()` 直接跳过**，
   只收集普通文件（软链指向宿主机敏感文件也读不到）——本次补了测试；
2. 深度上限 8、文件数上限、单文件大小上限；
3. 后端 `collect_artifacts` 再校验一次：`resolve(strict=True)` +
   `is_relative_to(output_root)` + `is_file()` + **大小与清单一致** + 计算 SHA-256；
4. 落盘时 `stored_path` 第三次做包含性校验。

三层校验、两道路径规范化，冗余但值得——这条路上任何一处漏掉都是任意文件读取。

### 2.4 命令构造

- `command_argv` 只产生 `["sh","-lc",command]` 或 `["python","-I","-B","-c",command]`，
  **宿主机侧没有字符串拼接**，不存在宿主机命令注入；
- 命令只能来自调用参数（`config.command_argument`），工具定义里不能写死命令——
  否则"注册工具"就变成任意命令通道；
- `-I` 让 Python 忽略环境变量与用户 site-packages，减少镜像内污染的影响。

### 2.5 其他

- docker CLI 退出码 125（daemon/镜像错误）与容器内命令失败分开报，不会把
  "执行器不可用"误当成"命令失败"；
- stdout/stderr 落临时文件后按 `max_output_bytes` 截断（多读 1 字节判断是否截断）；
- 每次调用独立 `mkdtemp`（0700），结束后 `rmtree`；
- 并发上限 `executor_max_concurrency`（默认 2）。

## 3. 残余风险（未修，需要运维决策）

| 风险 | 现状 | 建议 |
|---|---|---|
| **Windows 默认容器用户是 `0:0`** | 代码显式写明理由（Docker Desktop 的 uid 映射不可靠） | 用 `EXECUTOR_USER` 覆盖成非 root；依赖 `--read-only`/`cap-drop ALL` 兜底 |
| **POSIX 下容器用户 = 后端进程 uid** | 若后端以 root 运行，容器内也是 root | **后端不要以 root 运行**；或用 `EXECUTOR_USER=65534:65534` 并配合放开的 workspace 权限 |
| 没有自定义 seccomp / AppArmor 配置 | 依赖 Docker 默认 profile（已去掉高危 syscall） | 高安全要求场景挂自定义 seccomp |
| 镜像**摘要固定**与白名单 | ✅ 已支持：`EXECUTOR_REQUIRE_IMAGE_DIGEST=true` 强制 `@sha256:`，`EXECUTOR_IMAGE_ALLOWLIST` 限定清单；格式校验双侧（Python + Rust） | 生产环境建议两者都开 |
| 未设 `--ulimit nofile` | 极端情况下文件句柄耗尽影响宿主机 | 可加 `--ulimit nofile=1024:1024` |
| `AGENT_EXECUTOR_DOCKER_BIN` 可执行任意二进制 | 允许包装脚本/podman | 这是**宿主机级信任**配置，不要暴露给低权限使用者 |
| 产物大小与清单一致性校验存在 TOCTOU 窗口 | 收集时容器已退出（`--rm`），宿主侧无可控写入者 | 现状可接受；若将来支持"边跑边收"必须重审 |

## 4. 我无法验证的部分

Docker 引擎在本机始终不可用，因此以下**只能靠代码阅读，没有运行时证据**：

- 容器是否真的无法访问网络（`--network none` 的实际效果）；
- 以非 root 运行时对 workspace 的读写行为（不同 Docker Desktop 版本差异较大）；
- 超时后 `docker kill` 是否总能清理干净（`--rm` + 兜底 `rm -f` 看似充分）；
- 自定义 seccomp 是否生效（当前未配置）。

**这些必须在一台有 Docker 的机器上跑一次冒烟**：起容器读 `/etc/passwd`、
尝试 `curl` 外网、写 workspace 外路径、构造软链产物，逐项确认按预期被拦。

## 5. 建议的验证清单（有 Docker 时执行）

```bash
# 1. 网络隔离
agent-executor --request '{"image":"python:3.12-slim","runtime":"shell",
  "command":"curl -sS https://example.com","workspace":"/tmp/x", ...}'
# 期望：命令失败（无网络），不是超时到永久

# 2. 根文件系统只读
# 期望：touch /etc/x 报 Read-only file system

# 3. 产物软链
# 命令：ln -s /etc/passwd output/leak && echo ok > output/real.txt
# 期望：只登记 real.txt

# 4. 输入目标穿越
# config.inputs[0].target = "../escape.csv"
# 期望：422，两侧校验都拒绝
```

## 6. 本次改动的文件

- `.github/workflows/ci.yml`：两个 job 增加 `cargo test --locked`；
- `rust-executor/src/artifacts.rs`：新增 `skips_symlinks_instead_of_following_them`、
  `skips_symlinks_in_nested_directories`（Windows 无创建符号链接特权时自动跳过，
  CI 的 Linux 会真正执行）。
