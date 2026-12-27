//! Minimal seccomp denylist for the bubblewrap backend.
//!
//! The filter denies a small set of syscalls that a normal command inside the
//! already user-namespaced sandbox should not need. It is intentionally a
//! denylist: an allowlist would have to be maintained for every runtime,
//! library, and architecture. The filter is serialized as raw
//! `struct sock_filter` entries so bubblewrap can load it with `--seccomp FD`.

use std::fs::OpenOptions;
use std::io::{self, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT_FILTER: AtomicU64 = AtomicU64::new(0);

#[cfg(target_arch = "x86_64")]
const AUDIT_ARCH: u32 = 0xC000_003E;
#[cfg(target_arch = "aarch64")]
const AUDIT_ARCH: u32 = 0xC000_00B7;

const DENIED_SYSCALLS: &[u32] = &[
    libc::SYS_mount as u32,
    libc::SYS_umount2 as u32,
    libc::SYS_pivot_root as u32,
    libc::SYS_chroot as u32,
    libc::SYS_ptrace as u32,
    libc::SYS_process_vm_readv as u32,
    libc::SYS_process_vm_writev as u32,
    libc::SYS_bpf as u32,
    libc::SYS_kexec_load as u32,
    libc::SYS_kexec_file_load as u32,
    libc::SYS_reboot as u32,
    libc::SYS_swapon as u32,
    libc::SYS_swapoff as u32,
    libc::SYS_userfaultfd as u32,
    libc::SYS_perf_event_open as u32,
    libc::SYS_keyctl as u32,
    libc::SYS_add_key as u32,
    libc::SYS_request_key as u32,
    libc::SYS_unshare as u32,
    libc::SYS_setns as u32,
    libc::SYS_init_module as u32,
    libc::SYS_finit_module as u32,
    libc::SYS_delete_module as u32,
    libc::SYS_open_by_handle_at as u32,
    libc::SYS_name_to_handle_at as u32,
    libc::SYS_settimeofday as u32,
    libc::SYS_clock_settime as u32,
    libc::SYS_adjtimex as u32,
    libc::SYS_clock_adjtime as u32,
    libc::SYS_acct as u32,
    libc::SYS_quotactl as u32,
    libc::SYS_syslog as u32,
    libc::SYS_move_mount as u32,
    libc::SYS_fsopen as u32,
    libc::SYS_fsmount as u32,
    libc::SYS_fspick as u32,
    libc::SYS_open_tree as u32,
    libc::SYS_mount_setattr as u32,
];

/// Write the filter to a private temporary file.
///
/// The caller must include the returned path in the launch plan's cleanup
/// paths; the file is read by the shell wrapper before bubblewrap enters the
/// sandbox.
pub(crate) fn write_filter() -> io::Result<PathBuf> {
    let path = std::env::temp_dir().join(format!(
        "prism-sandbox-seccomp-{}-{}.bpf",
        std::process::id(),
        NEXT_FILTER.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)?;
    file.write_all(&filter_bytes())?;
    file.flush()?;
    Ok(path)
}

fn filter_bytes() -> Vec<u8> {
    let mut program = Vec::new();
    push_insn(
        &mut program,
        (libc::BPF_LD | libc::BPF_W | libc::BPF_ABS) as u16,
        0,
        0,
        4,
    );
    push_insn(
        &mut program,
        (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
        1,
        0,
        AUDIT_ARCH,
    );
    push_insn(
        &mut program,
        (libc::BPF_RET | libc::BPF_K) as u16,
        0,
        0,
        libc::SECCOMP_RET_KILL_PROCESS,
    );
    push_insn(
        &mut program,
        (libc::BPF_LD | libc::BPF_W | libc::BPF_ABS) as u16,
        0,
        0,
        0,
    );
    for syscall in DENIED_SYSCALLS {
        push_insn(
            &mut program,
            (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
            0,
            1,
            *syscall,
        );
        push_insn(
            &mut program,
            (libc::BPF_RET | libc::BPF_K) as u16,
            0,
            0,
            libc::SECCOMP_RET_ERRNO | libc::EPERM as u32,
        );
    }
    push_insn(
        &mut program,
        (libc::BPF_RET | libc::BPF_K) as u16,
        0,
        0,
        libc::SECCOMP_RET_ALLOW,
    );
    program
}

fn push_insn(program: &mut Vec<u8>, code: u16, jt: u8, jf: u8, k: u32) {
    program.extend_from_slice(&code.to_ne_bytes());
    program.push(jt);
    program.push(jf);
    program.extend_from_slice(&k.to_ne_bytes());
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filter_is_serialized_as_sock_filters() {
        let bytes = filter_bytes();
        assert_eq!(bytes.len() % 8, 0);
        assert!(bytes.len() > 8);
        assert_eq!(u16::from_ne_bytes([bytes[0], bytes[1]]), 0x20);
        assert_eq!(
            u32::from_ne_bytes([bytes[4], bytes[5], bytes[6], bytes[7]]),
            4
        );
    }
}
