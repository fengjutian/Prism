#![cfg(target_os = "linux")]

use std::fs;
use std::process::{Command, Stdio};

use prism_sandbox::{
    execute, Availability, BubblewrapBackend, Limits, NetworkPolicy, SandboxBackend,
    SandboxRequest, Status,
};

fn systemd_available() -> bool {
    let user = unsafe { libc::geteuid() } != 0;
    let mut probe = Command::new("systemd-run");
    if user {
        probe.arg("--user");
    }
    let status = probe
        .args([
            "--scope",
            "--quiet",
            "--collect",
            "--",
            "/bin/sh",
            "-c",
            "true",
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();
    matches!(status, Ok(value) if value.success())
}

#[test]
fn runs_with_real_systemd_run_when_available() {
    if !systemd_available() {
        eprintln!("systemd user/system bus unavailable; skipping real systemd-run test");
        return;
    }
    let backend = BubblewrapBackend::new();
    if backend.probe() != Availability::Ready {
        eprintln!("bubblewrap unavailable; skipping real systemd-run test");
        return;
    }

    let root =
        std::env::temp_dir().join(format!("prism-sandbox-real-systemd-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let workspace = root.join("workspace");
    fs::create_dir_all(&workspace).unwrap();

    let request = SandboxRequest {
        id: Some("real-systemd".to_string()),
        argv: vec![
            "/bin/sh".to_string(),
            "-c".to_string(),
            "printf real-systemd-ok".to_string(),
        ],
        workspace,
        inputs: Vec::new(),
        limits: Limits {
            memory_mb: Some(64),
            cpus: Some(1.0),
            pids_limit: Some(32),
            ..Limits::default()
        },
        network: NetworkPolicy::none(),
    };

    let execution = execute(&backend, &request, None).unwrap();
    assert_eq!(execution.status, Status::Succeeded);
    assert_eq!(execution.stdout, b"real-systemd-ok");
    let _ = fs::remove_dir_all(root);
}
