//! ExecutionRequest / ExecutionResult 的版本化协议（`schema_version = "2"`）。
//!
//! 协议只描述「要执行什么」和「执行结果是什么」，**不描述如何隔离**——
//! 隔离由沙箱后端负责（见 `sandbox.rs`）。`schema_version` 在 v2 升过一次：
//! 新增了 `network`（网络策略）与 `sandbox`（后端选择）两个字段，
//! 两者都有默认值，因此旧请求仍然合法。
//!
//! v2 的另一个变化是**结果可以分帧到达**：执行期间后端会先写若干
//! `LogFrame`（NDJSON，每行一条），最后再写一条 `ExecutionResult`。
//! Python 侧按行读，先到先处理。

use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};

/// 协议版本。字段形状变化时必须升版本，Python 侧据此拒绝过期请求。
pub const SCHEMA_VERSION: &str = "2";

/// 单次请求的读取上限，避免被超大输入撑爆内存。
pub const MAX_REQUEST_BYTES: u64 = 1024 * 1024;

/// 网络白名单条目数量上限。
pub const MAX_NETWORK_ALLOWLIST: usize = 64;
/// 单条白名单条目长度上限。
pub const MAX_NETWORK_RULE_LEN: usize = 253;
/// 出口代理地址长度上限。
pub const MAX_PROXY_LEN: usize = 256;

/// 单条命令参数的长度上限。
const MAX_ARG_BYTES: usize = 16 * 1024;
/// 全部参数加起来的上限。
const MAX_ARGV_BYTES: usize = 64 * 1024;
/// 时间/资源限制的允许区间——请求可以要求更小，但不能要求更大。
const MIN_TIMEOUT_SECONDS: f64 = 0.1;
const MAX_TIMEOUT_SECONDS: f64 = 600.0;
const MIN_MEMORY_MB: u32 = 16;
const MAX_MEMORY_MB: u32 = 8192;
const MIN_CPUS: f64 = 0.1;
const MAX_CPUS: f64 = 8.0;
const MIN_PIDS: u32 = 1;
const MAX_PIDS: u32 = 4096;
const MIN_OUTPUT_BYTES: usize = 1024;
const MAX_OUTPUT_BYTES: usize = 1024 * 1024;
const MAX_ARTIFACT_BYTES: u64 = 50 * 1024 * 1024;
const MAX_TOTAL_ARTIFACT_BYTES: u64 = 256 * 1024 * 1024;
const MAX_ARTIFACTS: usize = 100;
const MAX_JOB_ID_LEN: usize = 64;
/// 单次执行最多挂载多少个输入文件。
const MAX_INPUTS: usize = 16;
/// 输入目标路径的长度上限。
const MAX_INPUT_TARGET: usize = 200;
/// 产物目录名（执行器从 `<workspace>/output` 收集产物）。
const OUTPUT_DIR_NAME: &str = "output";

pub const DEFAULT_TIMEOUT_SECONDS: f64 = 30.0;
pub const DEFAULT_MEMORY_MB: u32 = 512;
pub const DEFAULT_CPUS: f64 = 1.0;
pub const DEFAULT_PIDS: u32 = 128;
pub const DEFAULT_OUTPUT_BYTES: usize = 64 * 1024;
pub const DEFAULT_ARTIFACT_BYTES: u64 = 5 * 1024 * 1024;
pub const DEFAULT_TOTAL_ARTIFACT_BYTES: u64 = 20 * 1024 * 1024;
pub const DEFAULT_ARTIFACTS: usize = 20;

pub const STATUS_SUCCEEDED: &str = "succeeded";
pub const STATUS_FAILED: &str = "failed";
pub const STATUS_TIMEOUT: &str = "timeout";
pub const STATUS_REJECTED: &str = "rejected";

/// 协议或请求内容不合法。这类错误不会去碰 Docker。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProtocolError(pub String);

impl ProtocolError {
    fn new(message: impl Into<String>) -> Self {
        Self(message.into())
    }
}

/// 客户端（Python）发来的执行请求。
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutionRequest {
    pub schema_version: String,
    /// Stable identifier used for container labels, cleanup, audit, and cancellation lookup.
    #[serde(default)]
    pub job_id: String,
    /// 工具名，仅用于日志/排查，不参与执行。
    #[serde(default)]
    pub tool: String,
    /// 容器镜像，必须是合法引用且不能以 `-` 开头（否则会被 docker 当成选项）。
    pub image: String,
    /// 容器内要执行的命令，逐项传递，不经过宿主机 shell。
    pub argv: Vec<String>,
    /// 宿主机上的工作目录，会被挂载到容器 `/workspace`。
    pub workspace_dir: String,
    #[serde(default)]
    pub timeout_seconds: Option<f64>,
    #[serde(default)]
    pub memory_mb: Option<u32>,
    #[serde(default)]
    pub cpus: Option<f64>,
    #[serde(default)]
    pub pids_limit: Option<u32>,
    #[serde(default)]
    pub max_output_bytes: Option<usize>,
    /// 0 表示不限制单个产物文件大小。
    #[serde(default)]
    pub max_artifact_bytes: Option<u64>,
    /// 0 disables artifact collection; otherwise this caps the sum of collected files.
    #[serde(default)]
    pub max_total_artifact_bytes: Option<u64>,
    #[serde(default)]
    pub max_artifacts: Option<usize>,
    /// 容器内运行的用户（`uid:gid`）。缺省按平台选择，见 `default_user`。
    #[serde(default)]
    pub user: Option<String>,
    /// 只读挂载的输入文件。来源路径由 Python 侧校验（只能是本租户登记过的产物），
    /// 这里再校验一次目标路径与来源文件，避免把任意宿主机路径挂进容器。
    #[serde(default)]
    pub inputs: Vec<InputMount>,
    /// 网络策略。缺省是完全禁网（`mode = "none"`）。
    #[serde(default)]
    pub network: NetworkPolicy,
    /// Pre-created isolated Docker network containing only the egress proxy.
    #[serde(default)]
    pub egress_network: Option<String>,
    /// 沙箱后端选择。缺省是 Docker。
    #[serde(default)]
    pub sandbox: SandboxSpec,
}

/// 网络策略：容器能不能出网、能出到哪里。
///
/// 默认 `none` —— 与 V0.3 之前的行为一致（`--network none`，完全断网）。
/// `allowlist` 表示允许出网，但**只允许访问白名单里的目标**：实现方式是
/// 让容器经过一个受控的出口代理（见 `docs/features/execution/executor-network-allowlist.md`），
/// Docker 参数本身不做域名过滤——它没那个能力。
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct NetworkPolicy {
    /// `none`（默认，禁网）或 `allowlist`（经出口代理出网）。
    #[serde(default)]
    pub mode: String,
    /// 白名单主机名列表（精确主机名）。由出口代理执行。
    #[serde(default)]
    pub allowlist: Vec<String>,
    /// 出口代理地址，形如 `http://host:port`。`allowlist` 模式下必填。
    #[serde(default)]
    pub proxy: Option<String>,
}

/// 沙箱后端选择。
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SandboxSpec {
    /// 后端名：`auto`（默认）、`docker`、`gvisor`、`firecracker`、`bwrap` 或 `oci`。
    ///
    /// `firecracker` 是 **microVM**，不是容器运行时：它没有 docker 参数可拼，
    /// 执行走 `firecracker.rs` 自己的驱动。详见
    /// `docs/features/execution/executor-firecracker.md`。
    /// `bwrap` 与 `oci` 走独立沙箱包的 Linux 轻量后端（无 daemon），
    /// 详见 `docs/features/execution/sandbox-package.md`。
    /// `auto` 由执行器按任务选择 OCI → bwrap → Docker。
    #[serde(default = "default_sandbox_backend")]
    pub backend: String,
}

fn default_sandbox_backend() -> String {
    "auto".to_string()
}

impl Default for SandboxSpec {
    fn default() -> Self {
        Self {
            backend: default_sandbox_backend(),
        }
    }
}

/// 一个只读输入挂载：宿主机文件 → 容器内 `/workspace` 下的相对路径。
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InputMount {
    /// 宿主机上的文件路径（绝对路径）。
    pub source: String,
    /// 容器内目标路径，相对 `/workspace`，例如 `input/data.csv`。
    pub target: String,
}

/// 通过校验、可以直接交给 Docker 后端的执行计划。
#[derive(Debug, Clone, PartialEq)]
pub struct Job {
    pub job_id: String,
    pub tool: String,
    pub image: String,
    pub argv: Vec<String>,
    pub workspace: PathBuf,
    pub timeout: Duration,
    pub memory_mb: u32,
    pub cpus: f64,
    pub pids_limit: u32,
    pub max_output_bytes: usize,
    pub max_artifact_bytes: u64,
    pub max_total_artifact_bytes: u64,
    pub max_artifacts: usize,
    pub user: String,
    pub inputs: Vec<InputMount>,
    pub network: NetworkPolicy,
    pub egress_network: Option<String>,
    pub sandbox: SandboxSpec,
}

impl ExecutionRequest {
    /// 校验并收敛成一个 Job。任何越界都会显式报错或被夹到允许区间。
    pub fn into_job(self) -> Result<Job, ProtocolError> {
        if self.schema_version != SCHEMA_VERSION {
            return Err(ProtocolError::new(format!(
                "期望 schema_version \"{SCHEMA_VERSION}\"，实际收到 \"{}\"",
                self.schema_version
            )));
        }

        check_image(&self.image)?;
        check_image_policy(&self.image)?;
        check_argv(&self.argv)?;
        let job_id = check_job_id(&self.job_id)?;

        let workspace = PathBuf::from(&self.workspace_dir);
        if !workspace.is_absolute() {
            return Err(ProtocolError::new("workspace_dir 必须是绝对路径"));
        }
        match std::fs::metadata(&workspace) {
            Ok(meta) if meta.is_dir() => {}
            Ok(_) => return Err(ProtocolError::new("workspace_dir 不是目录")),
            Err(err) => return Err(ProtocolError::new(format!("workspace_dir 不可用: {err}"))),
        }
        check_workspace_special_files(&workspace)?;

        let user = match self.user {
            Some(user) => {
                check_user(&user)?;
                user
            }
            None => default_user(),
        };

        let inputs = check_inputs(&self.inputs)?;

        let network = check_network(self.network)?;
        let egress_network = check_egress_network(&network, self.egress_network)?;
        Ok(Job {
            job_id,
            tool: self.tool,
            image: self.image,
            argv: self.argv,
            workspace,
            timeout: Duration::from_secs_f64(clamp_f64(
                self.timeout_seconds,
                DEFAULT_TIMEOUT_SECONDS,
                MIN_TIMEOUT_SECONDS,
                MAX_TIMEOUT_SECONDS,
            )),
            memory_mb: self
                .memory_mb
                .unwrap_or(DEFAULT_MEMORY_MB)
                .clamp(MIN_MEMORY_MB, MAX_MEMORY_MB),
            cpus: clamp_f64(self.cpus, DEFAULT_CPUS, MIN_CPUS, MAX_CPUS),
            pids_limit: self
                .pids_limit
                .unwrap_or(DEFAULT_PIDS)
                .clamp(MIN_PIDS, MAX_PIDS),
            max_output_bytes: self
                .max_output_bytes
                .unwrap_or(DEFAULT_OUTPUT_BYTES)
                .clamp(MIN_OUTPUT_BYTES, MAX_OUTPUT_BYTES),
            max_artifact_bytes: self
                .max_artifact_bytes
                .unwrap_or(DEFAULT_ARTIFACT_BYTES)
                .min(MAX_ARTIFACT_BYTES),
            max_total_artifact_bytes: self
                .max_total_artifact_bytes
                .unwrap_or(DEFAULT_TOTAL_ARTIFACT_BYTES)
                .min(MAX_TOTAL_ARTIFACT_BYTES),
            max_artifacts: self
                .max_artifacts
                .unwrap_or(DEFAULT_ARTIFACTS)
                .min(MAX_ARTIFACTS),
            user,
            inputs,
            network,
            egress_network,
            sandbox: check_sandbox(self.sandbox)?,
        })
    }
}

#[cfg(unix)]
fn check_workspace_special_files(root: &Path) -> Result<(), ProtocolError> {
    use std::os::unix::fs::FileTypeExt;

    let mut pending = vec![(root.to_path_buf(), 0usize)];
    while let Some((dir, depth)) = pending.pop() {
        if depth > 8 {
            continue;
        }
        let entries = std::fs::read_dir(dir)
            .map_err(|err| ProtocolError::new(format!("无法检查 workspace: {err}")))?;
        for entry in entries.flatten() {
            let metadata = std::fs::symlink_metadata(entry.path())
                .map_err(|err| ProtocolError::new(format!("无法检查 workspace 文件: {err}")))?;
            let kind = metadata.file_type();
            if kind.is_socket() || kind.is_fifo() || kind.is_block_device() || kind.is_char_device()
            {
                return Err(ProtocolError::new(
                    "workspace 含 Unix socket/FIFO/设备文件，拒绝挂载到沙箱",
                ));
            }
            if kind.is_dir() {
                pending.push((entry.path(), depth + 1));
            }
        }
    }
    Ok(())
}

#[cfg(not(unix))]
fn check_workspace_special_files(_root: &Path) -> Result<(), ProtocolError> {
    Ok(())
}

/// 网络策略校验。`allowlist` 模式必须同时给出代理地址，
/// 否则等于「允许出网但没有把关」——那种情况要显式失败，不能默默放行。
fn check_job_id(raw: &str) -> Result<String, ProtocolError> {
    let value = raw.trim();
    if value.is_empty() {
        return Ok(uuid::Uuid::new_v4().simple().to_string());
    }
    if value.len() > MAX_JOB_ID_LEN
        || !value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_'))
    {
        return Err(ProtocolError::new(
            "job_id 只能包含字母、数字、-、_，且最长 64 字节",
        ));
    }
    Ok(value.to_string())
}

fn check_image_policy(image: &str) -> Result<(), ProtocolError> {
    let require_digest = std::env::var("EXECUTOR_REQUIRE_IMAGE_DIGEST")
        .ok()
        .is_some_and(|value| {
            matches!(
                value.trim().to_ascii_lowercase().as_str(),
                "1" | "true" | "yes"
            )
        });
    let allowlist = std::env::var("EXECUTOR_IMAGE_ALLOWLIST").unwrap_or_default();
    check_image_policy_values(image, require_digest, &allowlist)
}

fn check_image_policy_values(
    image: &str,
    require_digest: bool,
    allowlist: &str,
) -> Result<(), ProtocolError> {
    if require_digest
        && !image
            .split_once('@')
            .is_some_and(|(_, digest)| is_sha256_digest(digest))
    {
        return Err(ProtocolError::new("执行器策略要求镜像固定到 @sha256: 摘要"));
    }
    let allowed: Vec<_> = allowlist
        .split(',')
        .map(str::trim)
        .filter(|item| !item.is_empty())
        .collect();
    if !allowed.is_empty() && !allowed.contains(&image) {
        return Err(ProtocolError::new(format!(
            "镜像不在执行器白名单内：{image}"
        )));
    }
    Ok(())
}

fn check_network_name(value: &str) -> Result<(), ProtocolError> {
    if value.is_empty()
        || value.len() > 64
        || value == "host"
        || !value.bytes().enumerate().all(|(index, byte)| {
            byte.is_ascii_alphanumeric() || (index > 0 && matches!(byte, b'.' | b'_' | b'-'))
        })
    {
        return Err(ProtocolError::new(
            "egress_network 必须是安全的 Docker 网络名，且不能使用 host",
        ));
    }
    Ok(())
}

fn check_egress_network(
    policy: &NetworkPolicy,
    network: Option<String>,
) -> Result<Option<String>, ProtocolError> {
    if policy.mode != "allowlist" {
        if network
            .as_deref()
            .is_some_and(|value| !value.trim().is_empty())
        {
            return Err(ProtocolError::new(
                "egress_network 只能在 network.mode=allowlist 时使用",
            ));
        }
        return Ok(None);
    }
    let value = network
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .ok_or_else(|| {
            ProtocolError::new("network.mode=allowlist 时必须提供隔离的 egress_network")
        })?;
    check_network_name(value)?;
    Ok(Some(value.to_string()))
}

fn check_network(policy: NetworkPolicy) -> Result<NetworkPolicy, ProtocolError> {
    let mode = policy.mode.trim().to_ascii_lowercase();
    match mode.as_str() {
        "none" | "" => {
            // 禁网模式下白名单与代理都不该出现：出现说明调用方理解错了，直接报错。
            if !policy.allowlist.is_empty() || policy.proxy.is_some() {
                return Err(ProtocolError::new(
                    "network.mode=none 时不能同时给 allowlist 或 proxy",
                ));
            }
            Ok(NetworkPolicy {
                mode: "none".to_string(),
                allowlist: Vec::new(),
                proxy: None,
            })
        }
        "allowlist" => {
            if policy.allowlist.is_empty() {
                return Err(ProtocolError::new(
                    "network.mode=allowlist 时 allowlist 不能为空",
                ));
            }
            if policy.allowlist.len() > MAX_NETWORK_ALLOWLIST {
                return Err(ProtocolError::new(format!(
                    "网络白名单最多 {MAX_NETWORK_ALLOWLIST} 条"
                )));
            }
            let mut allowlist = Vec::with_capacity(policy.allowlist.len());
            for raw in &policy.allowlist {
                allowlist.push(check_network_rule(raw)?);
            }
            let proxy = match policy.proxy {
                Some(proxy) => check_proxy(&proxy)?,
                None => {
                    return Err(ProtocolError::new(
                        "network.mode=allowlist 时必须提供出口代理 proxy",
                    ))
                }
            };
            Ok(NetworkPolicy {
                mode: "allowlist".to_string(),
                allowlist,
                proxy: Some(proxy),
            })
        }
        other => Err(ProtocolError::new(format!(
            "未知的 network.mode：{other}（只支持 none / allowlist）"
        ))),
    }
}

/// 白名单条目：**只做形状校验，不解释语义**。
///
/// 规则的语义（精确主机名 / `.后缀` / CIDR / 主机名+端口）由出口代理统一解释——
/// 这里再实现一遍，只会让两层规则出现分歧（例如这一层认为 CIDR 非法，
/// 而代理恰恰支持 CIDR）。执行器这一层只负责挡住「明显不是规则的东西」：
/// 空条目、超长、通配符、控制字符。
///
/// 规则列表最终会被注入宿主机侧的代理配置，由代理执行；执行器本身
/// 不连网，因此它不需要理解规则含义。
fn check_network_rule(raw: &str) -> Result<String, ProtocolError> {
    let value = raw.trim();
    if value.is_empty() {
        return Err(ProtocolError::new("网络白名单条目不能为空"));
    }
    if value.len() > MAX_NETWORK_RULE_LEN {
        return Err(ProtocolError::new("网络白名单条目过长"));
    }
    // 通配符没有「安全」的解读：它要么匹配一切（危险），要么什么都不匹配（无用）。
    // 两种都不是想要的效果，直接拒绝。
    if value.contains('*') {
        return Err(ProtocolError::new(
            "网络白名单不支持通配符，请写精确主机名、.后缀、CIDR 或主机名:端口",
        ));
    }
    // 空白与控制字符会被拼进代理配置，不该出现。
    if value.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(ProtocolError::new("网络白名单条目含有非法字符"));
    }
    Ok(value.to_ascii_lowercase())
}

/// 出口代理地址：必须是 `http://host:port` 或 `https://host:port`。
/// 用来拼进容器的 `HTTP_PROXY` 等环境变量，所以字符集要收紧。
fn check_proxy(raw: &str) -> Result<String, ProtocolError> {
    let value = raw.trim();
    if value.is_empty() {
        return Err(ProtocolError::new("出口代理地址不能为空"));
    }
    if value.len() > MAX_PROXY_LEN {
        return Err(ProtocolError::new("出口代理地址过长"));
    }
    let rest = if let Some(rest) = value.strip_prefix("http://") {
        rest
    } else if let Some(rest) = value.strip_prefix("https://") {
        rest
    } else {
        return Err(ProtocolError::new(
            "出口代理地址必须以 http:// 或 https:// 开头",
        ));
    };
    // 不允许出现空白与控制字符：它们会被拼进容器环境变量。
    if rest.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return Err(ProtocolError::new("出口代理地址含有非法字符"));
    }
    if !rest.contains(':') {
        return Err(ProtocolError::new(
            "出口代理地址必须包含端口，形如 http://host:port",
        ));
    }
    Ok(value.to_string())
}

/// 沙箱后端校验。未知后端直接拒绝——不能悄悄退回 Docker，
/// 那会让运维以为自己在用更强的隔离。
fn check_sandbox(spec: SandboxSpec) -> Result<SandboxSpec, ProtocolError> {
    let backend = spec.backend.trim().to_ascii_lowercase();
    match backend.as_str() {
        "docker" => Ok(SandboxSpec { backend }),
        "gvisor" => Ok(SandboxSpec { backend }),
        "firecracker" => Ok(SandboxSpec { backend }),
        "bwrap" => Ok(SandboxSpec { backend }),
        "oci" => Ok(SandboxSpec { backend }),
        "auto" | "" => Ok(SandboxSpec {
            backend: "auto".to_string(),
        }),
        other => Err(ProtocolError::new(format!(
            "未知的沙箱后端：{other}（只支持 docker / gvisor / bwrap / oci / auto / firecracker）"
        ))),
    }
}

/// 输入挂载的目标路径必须是 `/workspace` 下的安全相对路径。
fn check_input_target(target: &str) -> Result<String, ProtocolError> {
    if target.is_empty() || target.len() > MAX_INPUT_TARGET {
        return Err(ProtocolError::new("输入目标路径为空或过长"));
    }
    if target.starts_with('/') || target.contains('\\') {
        return Err(ProtocolError::new(
            "输入目标路径必须是 /workspace 下的相对 POSIX 路径",
        ));
    }
    if target.contains(':') {
        return Err(ProtocolError::new("输入目标路径不能包含盘符"));
    }
    for part in target.split('/') {
        if part.is_empty() || part == "." || part == ".." {
            return Err(ProtocolError::new("输入目标路径含有非法片段"));
        }
    }
    // 产物目录是执行器收集产物的地方，不允许被输入挂载遮住
    if target.split('/').next() == Some(OUTPUT_DIR_NAME) {
        return Err(ProtocolError::new("输入目标路径不能位于产物目录内"));
    }
    Ok(target.to_string())
}

/// 校验输入挂载：目标路径安全、来源是已存在的普通文件、目标不重复。
fn check_inputs(inputs: &[InputMount]) -> Result<Vec<InputMount>, ProtocolError> {
    if inputs.len() > MAX_INPUTS {
        return Err(ProtocolError::new(format!(
            "输入挂载过多（最多 {MAX_INPUTS} 个）"
        )));
    }
    let mut seen: Vec<String> = Vec::new();
    let mut checked: Vec<InputMount> = Vec::new();
    for item in inputs {
        let target = check_input_target(&item.target)?;
        // 用 symlink_metadata：符号链接本身就不是普通文件，直接拒掉
        let meta = std::fs::symlink_metadata(&item.source)
            .map_err(|err| ProtocolError::new(format!("输入文件不可用: {err}")))?;
        if !meta.file_type().is_file() {
            return Err(ProtocolError::new("输入来源不是普通文件"));
        }
        if seen.iter().any(|value| value == &target) {
            return Err(ProtocolError::new("输入挂载的目标路径重复"));
        }
        seen.push(target.clone());
        checked.push(InputMount {
            source: item.source.clone(),
            target,
        });
    }
    Ok(checked)
}

fn clamp_f64(value: Option<f64>, default: f64, min: f64, max: f64) -> f64 {
    match value {
        Some(v) if v.is_finite() => v.clamp(min, max),
        _ => default,
    }
}

fn check_image(image: &str) -> Result<(), ProtocolError> {
    if image.is_empty() || image.len() > 200 {
        return Err(ProtocolError::new("image 为空或过长"));
    }
    // 不能以 '-' 开头：否则 docker 会把它当作命令行选项。
    if !image
        .chars()
        .next()
        .is_some_and(|c| c.is_ascii_alphanumeric())
    {
        return Err(ProtocolError::new(
            "image 必须以字母或数字开头（防止被当作 docker 选项）",
        ));
    }
    if !image
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '/' | ':' | '@'))
    {
        return Err(ProtocolError::new(
            "image 含有不支持的字符（仅允许字母、数字和 . _ - / : @）",
        ));
    }
    // 带摘要时必须是 @sha256:<64 位小写十六进制>：格式不对的摘要不该被送到 docker
    if let Some((name, digest)) = image.split_once('@') {
        if name.is_empty() {
            return Err(ProtocolError::new("镜像名不能为空"));
        }
        if !is_sha256_digest(digest) {
            return Err(ProtocolError::new(
                "镜像摘要格式错误，应为 @sha256:<64 位小写十六进制>",
            ));
        }
    }
    Ok(())
}

/// 只接受 `sha256:` + 64 位小写十六进制，与后端 `executor_policy` 保持一致。
fn is_sha256_digest(value: &str) -> bool {
    match value.strip_prefix("sha256:") {
        Some(hex) => {
            hex.len() == 64
                && hex
                    .chars()
                    .all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c))
        }
        None => false,
    }
}

fn check_argv(argv: &[String]) -> Result<(), ProtocolError> {
    if argv.is_empty() {
        return Err(ProtocolError::new("argv 不能为空"));
    }
    let mut total = 0usize;
    for (index, arg) in argv.iter().enumerate() {
        if arg.is_empty() {
            return Err(ProtocolError::new(format!("argv[{index}] 为空字符串")));
        }
        if arg.contains('\0') {
            return Err(ProtocolError::new(format!("argv[{index}] 含有 NUL 字节")));
        }
        if arg.len() > MAX_ARG_BYTES {
            return Err(ProtocolError::new(format!("argv[{index}] 超过长度上限")));
        }
        total += arg.len();
    }
    if total > MAX_ARGV_BYTES {
        return Err(ProtocolError::new("argv 总长度超过上限"));
    }
    Ok(())
}

fn check_user(user: &str) -> Result<(), ProtocolError> {
    let (uid, gid) = user
        .split_once(':')
        .ok_or_else(|| ProtocolError::new("user 必须是 uid:gid 形式"))?;
    let digits = |part: &str| {
        !part.is_empty() && part.len() <= 7 && part.chars().all(|c| c.is_ascii_digit())
    };
    if !digits(uid) || !digits(gid) || user.matches(':').count() != 1 {
        return Err(ProtocolError::new("user 必须是 uid:gid 形式的十进制数字"));
    }
    Ok(())
}

/// 默认容器用户。
///
/// - Linux/macOS：`65534:65534`（nobody），容器内非 root；
/// - Windows：Docker Desktop 的绑定挂载对 uid 映射不可靠，默认用容器内 root
///   （配合 `--read-only`、`--cap-drop ALL`、`--network none` 仍然是有边界的），
///   运维可以通过请求里的 `user` 或 Python 侧配置覆盖。
pub fn default_user() -> String {
    if cfg!(windows) {
        "0:0".to_string()
    } else {
        "65534:65534".to_string()
    }
}

/// 产物清单条目。`size` 是宿主机侧重新读取的字节数，Python 会再算一次 SHA-256。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Artifact {
    pub path: String,
    pub size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ExecError {
    pub code: String,
    pub message: String,
}

/// 二进制输出在流式日志里的占位说明。
///
/// **不包含任何字节内容**——二进制内容不会以任何形式（哪怕是被有损解码过的
/// U+FFFD 乱码）出现在日志、错误消息或模型上下文里。
pub const BINARY_OUTPUT_NOTICE: &str = "[输出包含二进制内容，已省略]";

/// 流式日志超过输出上限后的占位说明。
///
/// 最终结果仍按 `max_output_bytes` 截断，但流式日志不能绕过这个上限：
/// 达到预算后只再发一次这条说明，后续内容不再推给前端。
pub const LOG_TRUNCATED_NOTICE: &str = "[输出超过流式日志上限，已省略后续内容]";

/// 严格解码一段执行器输出。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedOutput {
    /// 解码后的文本。`binary` 为 true 时是**空串**——二进制内容不会被带出来。
    pub text: String,
    /// 内容是不是二进制（不是合法 UTF-8）。
    pub binary: bool,
}

/// 严格解码执行器输出，替代 `String::from_utf8_lossy`。
///
/// 有损解码会把任意二进制变成 U+FFFD 乱码文本，再原样进模型上下文——那是
/// 二进制守卫漏掉的最后一条入口。这里改成严格校验：
///
/// - 合法 UTF-8 → 文本，`binary = false`；
/// - 末尾只有半个多字节字符（`error_len()` 为 `None`）→ **不是二进制**，
///   切到 `valid_up_to()` 即可（截断这件事由已有的 `*_truncated` 字段表达，
///   不在这里混用）；
/// - 中间出现非法字节 → 真正的二进制，`binary = true`，文本清空。
pub fn decode_output(bytes: &[u8]) -> DecodedOutput {
    match std::str::from_utf8(bytes) {
        Ok(text) => DecodedOutput {
            text: text.to_string(),
            binary: false,
        },
        Err(err) => {
            if err.error_len().is_some() {
                // 非法字节出现在中间：这是二进制内容，整体丢弃。
                DecodedOutput {
                    text: String::new(),
                    binary: true,
                }
            } else {
                // 只是末尾被截断的半个字符：按 valid_up_to 截断，不算二进制。
                let valid = err.valid_up_to();
                let text = std::str::from_utf8(&bytes[..valid])
                    .unwrap_or("")
                    .to_string();
                DecodedOutput {
                    text,
                    binary: false,
                }
            }
        }
    }
}

/// 一次被出口代理策略拒绝的目标。只包含归属到当前任务的条目。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct EgressViolation {
    #[serde(default)]
    pub time: String,
    #[serde(default)]
    pub protocol: String,
    #[serde(default)]
    pub method: String,
    #[serde(default)]
    pub user: String,
    #[serde(default)]
    pub host: String,
    #[serde(default)]
    pub port: u16,
    #[serde(default)]
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecutionResult {
    pub schema_version: String,
    #[serde(default)]
    pub job_id: String,
    /// succeeded | failed | timeout | rejected
    pub status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
    pub stdout_truncated: bool,
    pub stderr_truncated: bool,
    /// stdout 是不是二进制内容。
    ///
    /// 是的话 `stdout` 已被清空——**原始字节不会进协议**。Python 侧看到这个
    /// 标志就把 stdout 换成一句固定说明，再送进模型上下文。
    ///
    /// `#[serde(default)]`：旧执行器没有这个字段，反序列化时按 false 处理。
    /// 注意**不能** `skip_serializing_if`——Python 侧靠「字段在不在」区分新旧
    /// 执行器，缺省就会退回到旧的猜测判定。
    #[serde(default)]
    pub stdout_binary: bool,
    /// stderr 是不是二进制内容。语义同 `stdout_binary`。
    #[serde(default)]
    pub stderr_binary: bool,
    pub duration_ms: u64,
    pub artifacts: Vec<Artifact>,
    /// 出口代理拒绝事件（按 job id 归属）；旧执行器没有此字段时为空。
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub violations: Vec<EgressViolation>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<ExecError>,
}

impl ExecutionResult {
    pub fn rejected(code: &str, message: impl Into<String>) -> Self {
        Self {
            schema_version: SCHEMA_VERSION.to_string(),
            job_id: String::new(),
            status: STATUS_REJECTED.to_string(),
            exit_code: None,
            stdout: String::new(),
            stderr: String::new(),
            stdout_truncated: false,
            stderr_truncated: false,
            stdout_binary: false,
            stderr_binary: false,
            duration_ms: 0,
            artifacts: Vec::new(),
            violations: Vec::new(),
            error: Some(ExecError {
                code: code.to_string(),
                message: message.into(),
            }),
        }
    }
}

/// 执行期间流出的一帧日志。
///
/// v2 的输出是 **NDJSON**：先若干条 `log` 帧（每行一条），最后一条
/// `ExecutionResult`。Python 侧按行读，因此日志能边跑边出，而不是
/// 等容器退出后才一次性拿到。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct LogFrame {
    pub schema_version: String,
    /// 固定为 `log`，用来和最后一行的结果区分。
    pub kind: String,
    /// `stdout` 或 `stderr`。
    pub stream: String,
    /// 本次增量的内容（不含换行）。
    pub text: String,
}

impl LogFrame {
    pub fn new(stream: &str, text: &str) -> Self {
        Self {
            schema_version: SCHEMA_VERSION.to_string(),
            kind: "log".to_string(),
            stream: stream.to_string(),
            text: text.to_string(),
        }
    }

    /// 序列化成一行 JSON（不含换行；换行由调用方补）。
    pub fn to_ndjson(&self) -> String {
        serde_json::to_string(self).unwrap_or_else(|_| {
            // 序列化失败只可能来自 text 里的非法字符；退化成空帧，
            // 绝不能因此让整次执行崩掉。
            format!(
                "{{\"schema_version\":\"{SCHEMA_VERSION}\",\"kind\":\"log\",\"stream\":\"{}\",\"text\":\"\"}}",
                self.stream
            )
        })
    }
}

#[cfg(test)]
mod tests;
