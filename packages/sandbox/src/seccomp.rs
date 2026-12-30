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
#[cfg(target_arch = "x86_64")]
const AUDIT_ARCH_I386: u32 = 0x4000_0003;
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
    libc::SYS_fsconfig as u32,
    libc::SYS_fsmount as u32,
    libc::SYS_fspick as u32,
    libc::SYS_open_tree as u32,
    libc::SYS_mount_setattr as u32,
];

/// i386 compat syscall numbers. The compatibility ABI numbers differ from
/// x86_64; using the native table would deny the wrong calls.
#[cfg(target_arch = "x86_64")]
const DENIED_SYSCALLS_I386: &[u32] = &[
    21,  // mount
    26,  // ptrace
    51,  // acct
    52,  // umount2
    61,  // chroot
    79,  // settimeofday
    87,  // swapon
    88,  // reboot
    103, // syslog
    115, // swapoff
    124, // adjtimex
    128, // init_module
    129, // delete_module
    131, // quotactl
    217, // pivot_root
    264, // clock_settime
    283, // kexec_load
    286, // add_key
    287, // request_key
    288, // keyctl
    310, // unshare
    336, // perf_event_open
    341, // name_to_handle_at
    342, // open_by_handle_at
    343, // clock_adjtime
    346, // setns
    347, // process_vm_readv
    348, // process_vm_writev
    350, // finit_module
    357, // bpf
    374, // userfaultfd
    428, // open_tree
    429, // move_mount
    430, // fsopen
    431, // fsconfig
    432, // fsmount
    433, // fspick
    442, // mount_setattr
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
    let native = syscall_block(DENIED_SYSCALLS);

    #[cfg(target_arch = "x86_64")]
    {
        let compat = syscall_block(DENIED_SYSCALLS_I386);
        let native_len = native.len() / 8;
        assert!(native_len < 250);
        let mut program = Vec::new();
        push_load_arch(&mut program);
        // If the architecture is native, skip the compat check and the kill.
        push_insn(
            &mut program,
            (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
            2,
            0,
            AUDIT_ARCH,
        );
        // If it is i386 compat, jump over the native syscall block.
        push_insn(
            &mut program,
            (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
            (1 + native_len) as u8,
            0,
            AUDIT_ARCH_I386,
        );
        push_kill(&mut program);
        program.extend(native);
        program.extend(compat);
        program
    }

    #[cfg(not(target_arch = "x86_64"))]
    {
        let mut program = Vec::new();
        push_load_arch(&mut program);
        push_insn(
            &mut program,
            (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
            1,
            0,
            AUDIT_ARCH,
        );
        push_kill(&mut program);
        program.extend(native);
        program
    }
}

fn syscall_block(syscalls: &[u32]) -> Vec<u8> {
    let mut block = Vec::new();
    push_insn(
        &mut block,
        (libc::BPF_LD | libc::BPF_W | libc::BPF_ABS) as u16,
        0,
        0,
        0,
    );
    for syscall in syscalls {
        push_insn(
            &mut block,
            (libc::BPF_JMP | libc::BPF_JEQ | libc::BPF_K) as u16,
            0,
            1,
            *syscall,
        );
        push_insn(
            &mut block,
            (libc::BPF_RET | libc::BPF_K) as u16,
            0,
            0,
            libc::SECCOMP_RET_ERRNO | libc::EPERM as u32,
        );
    }
    push_ret_allow(&mut block);
    block
}

fn push_load_arch(program: &mut Vec<u8>) {
    push_insn(
        program,
        (libc::BPF_LD | libc::BPF_W | libc::BPF_ABS) as u16,
        0,
        0,
        4,
    );
}

fn push_kill(program: &mut Vec<u8>) {
    push_insn(
        program,
        (libc::BPF_RET | libc::BPF_K) as u16,
        0,
        0,
        libc::SECCOMP_RET_KILL_PROCESS,
    );
}

fn push_ret_allow(program: &mut Vec<u8>) {
    push_insn(
        program,
        (libc::BPF_RET | libc::BPF_K) as u16,
        0,
        0,
        libc::SECCOMP_RET_ALLOW,
    );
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

    /// 沙箱参数：先按生产用的 `--unshare-all` 试；宿主不允许建网络 namespace
    /// 时退到不隔离网络的那一组——这条用例验的是 seccomp 过滤器的架构分发，
    /// 跟网络隔离无关。
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    const SANDBOX_ARGS: [&[&str]; 2] = [
        &[
            "--unshare-all",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
        ],
        &[
            "--unshare-user",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
        ],
    ];

    /// 在 bwrap 沙箱里跑 i386 探针，返回退出码。
    /// `filter` 是 None 时不带 seccomp 过滤器（对照组）。
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    fn run_probe(
        binary: &std::path::Path,
        filter: Option<&std::path::Path>,
        sandbox: &[&str],
    ) -> Option<i32> {
        use std::process::Command;
        let mut command = Command::new("/bin/sh");
        command.arg("-c");
        match filter {
            Some(path) => {
                command.arg("exec 3< \"$1\"; shift; exec \"$@\"");
                command.arg("prism-test");
                command.arg(path);
            }
            None => {
                command.arg("exec \"$@\"");
                command.arg("prism-test");
            }
        }
        command.arg("bwrap");
        command.args(sandbox);
        if filter.is_some() {
            command.arg("--seccomp").arg("3");
        }
        command.arg("--").arg(binary);
        command.status().ok().and_then(|status| status.code())
    }

    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    #[test]
    fn i386_compat_process_is_not_killed_and_unshare_is_denied() {
        use std::process::Command;

        const SOURCE: &str = r#"
void _start(void) {
    __asm__ volatile(
        "movl $310, %eax\n"
        "xorl %ebx, %ebx\n"
        "int $0x80\n"
        "movl %eax, %ebx\n"
        "movl $1, %eax\n"
        "int $0x80\n"
    );
}
"#;
        let dir = std::env::temp_dir().join(format!("prism-seccomp-compat-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let source = dir.join("probe.c");
        let binary = dir.join("probe32");
        std::fs::write(&source, SOURCE).unwrap();

        let compiled = Command::new("gcc")
            .args(["-m32", "-nostdlib", "-static", "-Wl,-e,_start", "-o"])
            .arg(&binary)
            .arg(&source)
            .output();
        let bwrap = Command::new("bwrap").arg("--version").output();
        if !matches!(compiled, Ok(output) if output.status.success())
            || !matches!(bwrap, Ok(output) if output.status.success())
        {
            let _ = std::fs::remove_dir_all(&dir);
            return;
        }

        // 对照组：不带 seccomp 过滤器跑同一个探针。i386 的 unshare(0) 没有
        // 过滤器时成功 → 探针退出码 0。
        // bwrap 自己起不来沙箱时（宿主不给建网络 namespace 之类），退出码说明
        // 不了过滤器的事：那是环境不具备，跳过并说明原因，而不是报假红。
        let mut chosen = None;
        for args in SANDBOX_ARGS {
            if run_probe(&binary, None, args) == Some(0) {
                chosen = Some(args);
                break;
            }
        }
        let Some(args) = chosen else {
            eprintln!("skip: bwrap 在本机无法创建沙箱，跳过 i386 兼容验证");
            let _ = std::fs::remove_dir_all(&dir);
            return;
        };

        let filter = write_filter().unwrap();
        let code = run_probe(&binary, Some(&filter), args);
        let _ = std::fs::remove_file(&filter);
        let _ = std::fs::remove_dir_all(&dir);
        assert_eq!(
            code,
            Some(255),
            "i386 compat probe was killed or allowed: exit code {code:?}"
        );
    }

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
