#[cfg(target_os = "linux")]
use std::path::PathBuf;

#[cfg(target_os = "linux")]
use crate::error::SandboxError;
use crate::spec::SandboxRequest;

/// Fixed location of the host proxy socket inside a sandbox.
pub(crate) const EGRESS_SOCKET_GUEST: &str = "/run/prism/egress.sock";
/// Loopback URL that the in-sandbox HTTP relay listens on.
pub(crate) const EGRESS_PROXY_URL: &str = "http://127.0.0.1:3128";
/// Loopback URL that the in-sandbox SOCKS5 relay listens on.
pub(crate) const EGRESS_SOCKS_URL: &str = "socks5h://127.0.0.1:1080";

/// In-sandbox HTTP proxy URL, optionally with username/password credentials.
pub(crate) fn http_proxy_url(request: &SandboxRequest) -> String {
    client_proxy_url(request, "http", 3128, EGRESS_PROXY_URL)
}

/// In-sandbox SOCKS5 proxy URL, optionally with username/password credentials.
pub(crate) fn socks_proxy_url(request: &SandboxRequest) -> String {
    client_proxy_url(request, "socks5h", 1080, EGRESS_SOCKS_URL)
}

fn client_proxy_url(request: &SandboxRequest, scheme: &str, port: u16, fallback: &str) -> String {
    let Some(token) = request
        .network
        .proxy_auth
        .as_deref()
        .filter(|token| !token.is_empty())
    else {
        return fallback.to_string();
    };
    let username = request
        .id
        .as_deref()
        .filter(|id| !id.is_empty())
        .unwrap_or("prism");
    format!(
        "{scheme}://{}:{}@127.0.0.1:{port}",
        encode_userinfo(username),
        encode_userinfo(token)
    )
}

fn encode_userinfo(value: &str) -> String {
    let mut encoded = String::with_capacity(value.len());
    for byte in value.as_bytes() {
        if byte.is_ascii_alphanumeric() || matches!(*byte, b'-' | b'.' | b'_' | b'~') {
            encoded.push(*byte as char);
        } else {
            encoded.push_str(&format!("%{byte:02X}"));
        }
    }
    encoded
}

/// Validate the host-provided proxy socket before constructing a launch plan.
#[cfg(target_os = "linux")]
pub(crate) fn validate_proxy_socket(request: &SandboxRequest) -> Result<PathBuf, SandboxError> {
    use std::os::unix::fs::FileTypeExt;

    let socket = request.network.proxy_socket.as_ref().ok_or_else(|| {
        SandboxError::Unavailable("网络白名单需要宿主提供 Unix socket（proxy_socket）".to_string())
    })?;
    if !socket.is_absolute() {
        return Err(SandboxError::Unavailable(format!(
            "网络白名单的代理 socket 必须是绝对路径：{}",
            socket.display()
        )));
    }
    let metadata = std::fs::metadata(socket).map_err(|err| {
        SandboxError::Unavailable(format!(
            "网络白名单的代理 socket 不可用：{}（{err}）",
            socket.display()
        ))
    })?;
    if !metadata.file_type().is_socket() {
        return Err(SandboxError::Unavailable(format!(
            "网络白名单的代理路径不是 Unix socket：{}",
            socket.display()
        )));
    }
    Ok(socket.to_path_buf())
}

/// Start the in-sandbox relay and then replace the shell with the user command.
pub(crate) fn relay_script(socat: &str) -> String {
    format!(
        "{socat} TCP4-LISTEN:3128,reuseaddr,fork UNIX-CONNECT:{EGRESS_SOCKET_GUEST} \
         </dev/null >/dev/null 2>&1 &\n\
         {socat} TCP4-LISTEN:1080,reuseaddr,fork UNIX-CONNECT:{EGRESS_SOCKET_GUEST} \
         </dev/null >/dev/null 2>&1 &\n\
         exec \"$@\""
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::spec::{Limits, NetworkPolicy};
    use std::path::PathBuf;

    fn request() -> SandboxRequest {
        SandboxRequest {
            id: Some("job 1/2".to_string()),
            argv: vec!["sh".to_string()],
            workspace: PathBuf::from("/tmp"),
            inputs: Vec::new(),
            limits: Limits::default(),
            network: NetworkPolicy {
                proxy_auth: Some("s3:cr@t".to_string()),
                ..NetworkPolicy::allowlist("egress", "http://proxy:3128")
            },
        }
    }

    #[test]
    fn authenticated_proxy_urls_encode_userinfo() {
        let request = request();
        assert_eq!(
            http_proxy_url(&request),
            "http://job%201%2F2:s3%3Acr%40t@127.0.0.1:3128"
        );
        assert_eq!(
            socks_proxy_url(&request),
            "socks5h://job%201%2F2:s3%3Acr%40t@127.0.0.1:1080"
        );
    }

    #[test]
    fn unauthenticated_proxy_urls_use_fallbacks() {
        let request = SandboxRequest {
            network: NetworkPolicy::allowlist("egress", "http://proxy:3128"),
            ..request()
        };
        assert_eq!(http_proxy_url(&request), EGRESS_PROXY_URL);
        assert_eq!(socks_proxy_url(&request), EGRESS_SOCKS_URL);
    }
}
