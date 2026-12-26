use super::*;

#[test]
fn accepts_digest_pinned_image() {
    let digest = format!("sha256:{}", "a".repeat(64));
    assert!(check_image(&format!("python@{digest}")).is_ok());
    // 带 tag 又带摘要也合法（docker 以摘要为准）
    assert!(check_image(&format!("python:3.12-slim@{digest}")).is_ok());
}

#[test]
fn rejects_malformed_or_uppercase_digest() {
    assert!(check_image("python@sha256:abc").is_err());
    let upper = format!("sha256:{}", "A".repeat(64));
    assert!(check_image(&format!("python@{upper}")).is_err());
    assert!(check_image("@sha256:0000").is_err());
}

#[test]
fn image_policy_requires_digest_and_exact_allowlist_match() {
    let digest = format!("sha256:{}", "a".repeat(64));
    let pinned = format!("python:3.12-slim@{digest}");

    assert!(check_image_policy_values("python:3.12-slim", true, "").is_err());
    assert!(check_image_policy_values(&pinned, true, &pinned).is_ok());
    assert!(check_image_policy_values(&pinned, false, "alpine:3.20").is_err());
}

fn workspace() -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "agent-executor-protocol-{}",
        uuid::Uuid::new_v4().simple()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn request(workspace: &PathBuf) -> ExecutionRequest {
    ExecutionRequest {
        schema_version: SCHEMA_VERSION.to_string(),
        job_id: "test-job".to_string(),
        tool: "shell".to_string(),
        image: "python:3.12-slim".to_string(),
        argv: vec!["sh".into(), "-lc".into(), "echo hi".into()],
        workspace_dir: workspace.to_string_lossy().into_owned(),
        timeout_seconds: Some(5.0),
        memory_mb: Some(256),
        cpus: Some(1.0),
        pids_limit: Some(64),
        max_output_bytes: Some(8192),
        max_artifact_bytes: Some(1024),
        max_total_artifact_bytes: Some(4096),
        max_artifacts: Some(5),
        user: None,
        inputs: Vec::new(),
        network: NetworkPolicy::default(),
        egress_network: None,
        sandbox: SandboxSpec::default(),
    }
}

#[test]
fn valid_request_becomes_job() {
    let dir = workspace();
    let job = request(&dir).into_job().unwrap();
    assert_eq!(job.argv[2], "echo hi");
    assert_eq!(job.timeout, Duration::from_secs_f64(5.0));
    assert_eq!(job.memory_mb, 256);
    assert_eq!(job.max_artifacts, 5);
    assert!(!job.user.is_empty());
    // 缺省即禁网 + auto 后端（显式 docker 由部署配置指定）
    assert_eq!(job.network.mode, "none");
    assert_eq!(job.sandbox.backend, "auto");
}

#[test]
fn rejects_unsupported_schema_version() {
    let dir = workspace();
    let mut req = request(&dir);
    req.schema_version = "1".to_string();
    assert!(req.into_job().unwrap_err().0.contains("schema_version"));
}

#[test]
fn accepts_a_valid_input_mount() {
    let dir = workspace();
    let source = dir.join("input.csv");
    std::fs::write(&source, b"a,b\n").unwrap();

    let mut req = request(&dir);
    req.inputs = vec![InputMount {
        source: source.to_string_lossy().into_owned(),
        target: "input/data.csv".to_string(),
    }];
    let job = req.into_job().unwrap();
    assert_eq!(job.inputs.len(), 1);
    assert_eq!(job.inputs[0].target, "input/data.csv");
}

#[test]
fn rejects_escaping_input_targets() {
    let dir = workspace();
    let source = dir.join("input.csv");
    std::fs::write(&source, b"a,b\n").unwrap();

    for target in [
        "../escape.csv",
        "/etc/passwd",
        "input/../../escape.csv",
        "output/report.csv",
        "C:\\windows\\system32",
    ] {
        let mut req = request(&dir);
        req.inputs = vec![InputMount {
            source: source.to_string_lossy().into_owned(),
            target: target.to_string(),
        }];
        assert!(
            req.into_job().is_err(),
            "target should be rejected: {target}"
        );
    }
}

#[test]
fn rejects_missing_or_non_regular_input_source() {
    let dir = workspace();
    let missing = dir.join("nope.csv");

    let mut req = request(&dir);
    req.inputs = vec![InputMount {
        source: missing.to_string_lossy().into_owned(),
        target: "input/data.csv".to_string(),
    }];
    assert!(req.into_job().is_err());

    // 目录不是普通文件
    let mut req = request(&dir);
    req.inputs = vec![InputMount {
        source: dir.to_string_lossy().into_owned(),
        target: "input/data.csv".to_string(),
    }];
    assert!(req.into_job().is_err());
}

#[test]
fn rejects_duplicate_input_targets() {
    let dir = workspace();
    let source = dir.join("input.csv");
    std::fs::write(&source, b"a,b\n").unwrap();

    let mut req = request(&dir);
    let path = source.to_string_lossy().into_owned();
    req.inputs = vec![
        InputMount {
            source: path.clone(),
            target: "input/data.csv".to_string(),
        },
        InputMount {
            source: path,
            target: "input/data.csv".to_string(),
        },
    ];
    assert!(req.into_job().unwrap_err().0.contains("重复"));
}

#[test]
fn rejects_option_injection_in_image() {
    let dir = workspace();
    let mut req = request(&dir);
    req.image = "--volume=/:/host".to_string();
    assert!(req.into_job().is_err());
}

#[test]
fn rejects_relative_workspace() {
    let dir = workspace();
    let mut req = request(&dir);
    req.workspace_dir = "relative/dir".to_string();
    assert!(req.into_job().is_err());
}

#[test]
fn rejects_missing_workspace() {
    let dir = workspace();
    let mut req = request(&dir);
    req.workspace_dir = dir.join("missing").to_string_lossy().into_owned();
    assert!(req.into_job().is_err());
}

#[cfg(unix)]
#[test]
fn rejects_workspace_with_unix_socket() {
    let dir = workspace();
    let _listener = std::os::unix::net::UnixListener::bind(dir.join("host.sock")).unwrap();
    assert!(request(&dir).into_job().is_err());
}

#[test]
fn rejects_empty_argv() {
    let dir = workspace();
    let mut req = request(&dir);
    req.argv.clear();
    assert!(req.into_job().is_err());
}

#[test]
fn rejects_bad_user() {
    let dir = workspace();
    let mut req = request(&dir);
    req.user = Some("root".to_string());
    assert!(req.into_job().is_err());
}

// ------------------------------------------------------------------
// v2：网络策略
// ------------------------------------------------------------------

#[test]
fn allowlist_mode_requires_proxy_and_non_empty_allowlist() {
    let dir = workspace();

    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "allowlist".to_string(),
        allowlist: vec!["api.example.com".to_string()],
        proxy: None,
    };
    assert!(req.into_job().unwrap_err().0.contains("proxy"));

    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "allowlist".to_string(),
        allowlist: Vec::new(),
        proxy: Some("http://proxy:3128".to_string()),
    };
    assert!(req.into_job().unwrap_err().0.contains("allowlist"));
}

#[test]
fn allowlist_mode_requires_a_safe_isolated_egress_network() {
    let dir = workspace();
    for network in [None, Some("host"), Some("bad network")] {
        let mut req = request(&dir);
        req.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["api.example.com".to_string()],
            proxy: Some("http://proxy:3128".to_string()),
        };
        req.egress_network = network.map(str::to_string);
        assert!(
            req.into_job().is_err(),
            "network should be rejected: {network:?}"
        );
    }

    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "allowlist".to_string(),
        allowlist: vec!["api.example.com".to_string()],
        proxy: Some("http://proxy:3128".to_string()),
    };
    req.egress_network = Some("agent-egress".to_string());
    assert_eq!(
        req.into_job().unwrap().egress_network.as_deref(),
        Some("agent-egress")
    );
}

#[test]
fn none_mode_rejects_an_egress_network() {
    let dir = workspace();
    let mut req = request(&dir);
    req.egress_network = Some("agent-egress".to_string());
    assert!(req.into_job().is_err());
}

#[test]
fn none_mode_rejects_allowlist_or_proxy() {
    let dir = workspace();

    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "none".to_string(),
        allowlist: vec!["api.example.com".to_string()],
        proxy: None,
    };
    assert!(req.into_job().is_err());

    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "none".to_string(),
        allowlist: Vec::new(),
        proxy: Some("http://proxy:3128".to_string()),
    };
    assert!(req.into_job().is_err());
}

#[test]
fn rejects_unknown_network_mode() {
    let dir = workspace();
    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "open".to_string(),
        allowlist: Vec::new(),
        proxy: None,
    };
    assert!(req.into_job().unwrap_err().0.contains("network.mode"));
}

#[test]
fn rejects_wildcard_in_allowlist() {
    let dir = workspace();
    for rule in ["*.example.com", "*"] {
        let mut req = request(&dir);
        req.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec![rule.to_string()],
            proxy: Some("http://proxy:3128".to_string()),
        };
        assert!(req.into_job().is_err(), "rule should be rejected: {rule}");
    }
}

#[test]
fn passes_cidr_and_port_rules_through_to_the_proxy() {
    // CIDR 与「主机名:端口」是出口代理的规则语义，执行器不解释、只透传。
    let dir = workspace();
    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "allowlist".to_string(),
        allowlist: vec![
            "10.0.0.0/8".to_string(),
            "api.example.com:8443".to_string(),
            ".example.org".to_string(),
        ],
        proxy: Some("http://proxy:3128".to_string()),
    };
    req.egress_network = Some("agent-egress".to_string());
    let job = req.into_job().unwrap();
    assert_eq!(
        job.network.allowlist,
        vec!["10.0.0.0/8", "api.example.com:8443", ".example.org"]
    );
}

#[test]
fn rejects_allowlist_entry_with_control_or_space_characters() {
    let dir = workspace();
    for rule in ["api example.com", "api.exam\tple.com", "api.exam\nple.com"] {
        let mut req = request(&dir);
        req.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec![rule.to_string()],
            proxy: Some("http://proxy:3128".to_string()),
        };
        assert!(req.into_job().is_err(), "rule should be rejected: {rule:?}");
    }
}

#[test]
fn normalizes_allowlist_to_lowercase() {
    let dir = workspace();
    let mut req = request(&dir);
    req.network = NetworkPolicy {
        mode: "allowlist".to_string(),
        allowlist: vec!["API.Example.COM".to_string(), ".Example.com".to_string()],
        proxy: Some("http://proxy:3128".to_string()),
    };
    req.egress_network = Some("agent-egress".to_string());
    let job = req.into_job().unwrap();
    assert_eq!(
        job.network.allowlist,
        vec!["api.example.com", ".example.com"]
    );
    assert_eq!(job.network.proxy.as_deref(), Some("http://proxy:3128"));
}

#[test]
fn rejects_proxy_without_scheme_or_port() {
    let dir = workspace();
    for proxy in ["proxy:3128", "http://proxy", "ftp://proxy:21"] {
        let mut req = request(&dir);
        req.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["api.example.com".to_string()],
            proxy: Some(proxy.to_string()),
        };
        assert!(req.into_job().is_err(), "proxy should be rejected: {proxy}");
    }
}

// ------------------------------------------------------------------
// v2：沙箱后端
// ------------------------------------------------------------------

#[test]
fn rejects_unknown_sandbox_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "podman".to_string(),
    };
    // 未知后端必须显式失败，不能悄悄退回 Docker
    assert!(req.into_job().unwrap_err().0.contains("沙箱后端"));
}

#[test]
fn accepts_bwrap_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "bwrap".to_string(),
    };
    let job = req.into_job().unwrap();
    assert_eq!(job.sandbox.backend, "bwrap");
}

#[test]
fn accepts_oci_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "oci".to_string(),
    };
    let job = req.into_job().unwrap();
    assert_eq!(job.sandbox.backend, "oci");
}

#[test]
fn accepts_firecracker_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "firecracker".to_string(),
    };
    let job = req.into_job().unwrap();
    assert_eq!(job.sandbox.backend, "firecracker");
}

#[test]
fn accepts_auto_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "auto".to_string(),
    };
    let job = req.into_job().unwrap();
    assert_eq!(job.sandbox.backend, "auto");
}

#[test]
fn accepts_gvisor_backend() {
    let dir = workspace();
    let mut req = request(&dir);
    req.sandbox = SandboxSpec {
        backend: "gvisor".to_string(),
    };
    let job = req.into_job().unwrap();
    assert_eq!(job.sandbox.backend, "gvisor");
}

// ------------------------------------------------------------------
// v2：流式日志帧
// ------------------------------------------------------------------

#[test]
fn log_frame_is_single_line_ndjson() {
    let frame = LogFrame::new("stdout", "hello\nworld");
    let line = frame.to_ndjson();
    assert!(!line.contains('\n'), "帧必须是单行: {line}");
    let parsed: serde_json::Value = serde_json::from_str(&line).unwrap();
    assert_eq!(parsed["kind"], "log");
    assert_eq!(parsed["stream"], "stdout");
    assert_eq!(parsed["text"], "hello\nworld");
    assert_eq!(parsed["schema_version"], SCHEMA_VERSION);
}

#[test]
fn clamps_out_of_range_limits() {
    let dir = workspace();
    let mut req = request(&dir);
    req.timeout_seconds = Some(100_000.0);
    req.memory_mb = Some(1);
    req.cpus = Some(999.0);
    req.pids_limit = Some(0);
    req.max_output_bytes = Some(10);
    let job = req.into_job().unwrap();
    assert_eq!(job.timeout, Duration::from_secs_f64(MAX_TIMEOUT_SECONDS));
    assert_eq!(job.memory_mb, MIN_MEMORY_MB);
    assert_eq!(job.cpus, MAX_CPUS);
    assert_eq!(job.pids_limit, MIN_PIDS);
    assert_eq!(job.max_output_bytes, MIN_OUTPUT_BYTES);
}

// ------------------------------------------------------------------
// 二进制输出
// ------------------------------------------------------------------

#[test]
fn decode_output_keeps_clean_text_unchanged() {
    let decoded = decode_output("hello 世界\n".as_bytes());
    assert!(!decoded.binary);
    assert_eq!(decoded.text, "hello 世界\n");
}

#[test]
fn decode_output_flags_binary_content() {
    let decoded = decode_output(&[0x89, 0x50, 0x4e, 0x47, 0x00, 0x01]);
    assert!(decoded.binary);
    assert_eq!(decoded.text, "", "二进制内容不能被带出来");
}

#[test]
fn decode_output_cuts_truncated_tail_character() {
    // "ok" + 半个「世」：末尾被截断，不算二进制。
    let decoded = decode_output(&[b'o', b'k', 0xe4, 0xb8]);
    assert!(!decoded.binary);
    assert_eq!(decoded.text, "ok");
}

#[test]
fn rejected_result_carries_no_binary_flags() {
    let result = ExecutionResult::rejected("invalid_request", "bad request");
    assert!(!result.stdout_binary);
    assert!(!result.stderr_binary);
}

#[test]
fn result_always_serializes_binary_flags() {
    // 字段必须**总是**出现在 JSON 里：Python 侧靠「字段在不在」区分新旧执行器。
    let mut result = ExecutionResult::rejected("invalid_request", "bad request");
    result.stdout_binary = true;
    let json = serde_json::to_string(&result).unwrap();
    assert!(json.contains("\"stdout_binary\":true"), "{json}");
    assert!(json.contains("\"stderr_binary\":false"), "{json}");
}

#[test]
fn old_result_payload_without_binary_flags_still_parses() {
    let json = r#"{"schema_version":"2","status":"succeeded","exit_code":0,
        "stdout":"hi","stderr":"","stdout_truncated":false,"stderr_truncated":false,
        "duration_ms":1,"artifacts":[]}"#;
    let result: ExecutionResult = serde_json::from_str(json).unwrap();
    assert!(!result.stdout_binary);
    assert!(!result.stderr_binary);
    assert_eq!(result.stdout, "hi");
}
