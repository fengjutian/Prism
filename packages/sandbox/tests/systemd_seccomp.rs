#![cfg(target_os = "linux")]

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;

use prism_sandbox::{
    execute, Availability, BubblewrapBackend, Limits, NetworkPolicy, SandboxBackend,
    SandboxRequest, Status,
};

#[test]
fn runs_with_a_fake_systemd_run_and_seccomp_wrapper() {
    let backend = BubblewrapBackend::new();
    if backend.probe() != Availability::Ready {
        return;
    }

    let root = std::env::temp_dir().join(format!("prism-sandbox-systemd-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let workspace = root.join("workspace");
    fs::create_dir_all(&workspace).unwrap();

    let fake = root.join("systemd-run");
    fs::write(
        &fake,
        r#"#!/bin/sh
while [ "$#" -gt 0 ]; do
    case "$1" in
        --) shift; break ;;
        -p|--property) shift 2 ;;
        *) shift ;;
    esac
done
exec "$@"
"#,
    )
    .unwrap();
    fs::set_permissions(&fake, fs::Permissions::from_mode(0o755)).unwrap();
    std::env::set_var("PRISM_SANDBOX_SYSTEMD_RUN", PathBuf::from(&fake));

    let request = SandboxRequest {
        id: Some("systemd-seccomp".to_string()),
        argv: vec![
            "/bin/sh".to_string(),
            "-c".to_string(),
            "printf hi".to_string(),
        ],
        workspace,
        inputs: Vec::new(),
        limits: Limits {
            memory_mb: Some(64),
            ..Limits::default()
        },
        network: NetworkPolicy::none(),
    };

    let execution = execute(&backend, &request, None).unwrap();
    assert_eq!(execution.status, Status::Succeeded);
    assert_eq!(execution.stdout, b"hi");
    let _ = fs::remove_dir_all(root);
}
