use std::fmt;
use std::io;

/// Errors that happen before or while a sandbox process is started.
#[derive(Debug)]
pub enum SandboxError {
    /// The request itself is malformed or unsafe.
    InvalidRequest(String),
    /// The request asks for a capability the selected backend cannot provide.
    Unsupported(String),
    /// The selected backend is not usable on this host.
    Unavailable(String),
    /// The backend program could not be spawned.
    Spawn { program: String, source: io::Error },
    /// Any other I/O failure (pipe, wait, cleanup, ...).
    Io(io::Error),
}

impl fmt::Display for SandboxError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidRequest(message) => write!(f, "无效的沙箱请求：{message}"),
            Self::Unsupported(message) => write!(f, "沙箱后端不支持该请求：{message}"),
            Self::Unavailable(message) => write!(f, "沙箱后端不可用：{message}"),
            Self::Spawn { program, source } => write!(f, "无法启动沙箱程序 {program}：{source}"),
            Self::Io(err) => write!(f, "沙箱 I/O 错误：{err}"),
        }
    }
}

impl std::error::Error for SandboxError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Spawn { source, .. } => Some(source),
            Self::Io(err) => Some(err),
            _ => None,
        }
    }
}

impl From<io::Error> for SandboxError {
    fn from(err: io::Error) -> Self {
        Self::Io(err)
    }
}
