//! Landlock helper mode embedded in `agent-executor`.
//!
//! The bwrap backend invokes the executor binary again inside the sandbox
//! with `--landlock-helper -- <command>`. Applying Landlock there happens
//! after bubblewrap has mounted `/workspace`, `/tmp`, `/dev` and `/proc`, so
//! the helper can restrict the command without blocking bwrap's own setup.

use std::ffi::CString;
use std::io;
use std::mem::size_of;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Command, ExitCode};
use std::ptr::null;

const LANDLOCK_CREATE_RULESET_VERSION: libc::c_uint = 1;
const LANDLOCK_RULE_PATH_BENEATH: libc::c_uint = 1;

const EXECUTE: u64 = 1 << 0;
const WRITE_FILE: u64 = 1 << 1;
const READ_FILE: u64 = 1 << 2;
const READ_DIR: u64 = 1 << 3;
const REMOVE_DIR: u64 = 1 << 4;
const REMOVE_FILE: u64 = 1 << 5;
const MAKE_CHAR: u64 = 1 << 6;
const MAKE_DIR: u64 = 1 << 7;
const MAKE_REG: u64 = 1 << 8;
const MAKE_SOCK: u64 = 1 << 9;
const MAKE_FIFO: u64 = 1 << 10;
const MAKE_BLOCK: u64 = 1 << 11;
const MAKE_SYM: u64 = 1 << 12;
const REFER: u64 = 1 << 13;
const TRUNCATE: u64 = 1 << 14;

const READ_ONLY: u64 = EXECUTE | READ_FILE | READ_DIR;
const BASE: u64 = READ_ONLY
    | WRITE_FILE
    | REMOVE_DIR
    | REMOVE_FILE
    | MAKE_CHAR
    | MAKE_DIR
    | MAKE_REG
    | MAKE_SOCK
    | MAKE_FIFO
    | MAKE_BLOCK
    | MAKE_SYM;

#[repr(C)]
struct RulesetAttr {
    handled_access_fs: u64,
}

#[repr(C)]
struct PathBeneathAttr {
    allowed_access: u64,
    parent_fd: libc::c_int,
}

fn version() -> io::Result<u32> {
    let result = unsafe {
        libc::syscall(
            libc::SYS_landlock_create_ruleset,
            null::<RulesetAttr>(),
            0usize,
            LANDLOCK_CREATE_RULESET_VERSION,
        )
    };
    if result < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(result as u32)
    }
}

fn add_rule(ruleset_fd: libc::c_int, path: &str, allowed_access: u64) -> io::Result<()> {
    let path = CString::new(path).map_err(|_| io::Error::other("path contains NUL"))?;
    let parent_fd = unsafe { libc::open(path.as_ptr(), libc::O_PATH | libc::O_CLOEXEC) };
    if parent_fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let attr = PathBeneathAttr {
        allowed_access,
        parent_fd,
    };
    let result = unsafe {
        libc::syscall(
            libc::SYS_landlock_add_rule,
            ruleset_fd,
            LANDLOCK_RULE_PATH_BENEATH,
            &attr,
            0,
        )
    };
    let error = (result < 0).then(io::Error::last_os_error);
    unsafe {
        libc::close(parent_fd);
    }
    match error {
        Some(error) => Err(error),
        None => Ok(()),
    }
}

fn apply() -> io::Result<()> {
    let abi = version()?;
    if abi < 1 {
        return Err(io::Error::other("Landlock ABI unavailable"));
    }
    let mut handled = BASE;
    if abi >= 2 {
        handled |= REFER;
    }
    if abi >= 3 {
        handled |= TRUNCATE;
    }

    let attr = RulesetAttr {
        handled_access_fs: handled,
    };
    let ruleset_fd = unsafe {
        libc::syscall(
            libc::SYS_landlock_create_ruleset,
            &attr,
            size_of::<RulesetAttr>(),
            0,
        )
    };
    if ruleset_fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let ruleset_fd = ruleset_fd as libc::c_int;
    let result = (|| {
        add_rule(ruleset_fd, "/", READ_ONLY)?;
        add_rule(ruleset_fd, "/workspace", handled)?;
        add_rule(ruleset_fd, "/tmp", handled)?;
        add_rule(ruleset_fd, "/dev", handled)?;
        add_rule(ruleset_fd, "/proc", READ_ONLY)?;
        if Path::new("/run/prism").exists() {
            add_rule(ruleset_fd, "/run/prism", handled)?;
        }
        if unsafe { libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) } != 0 {
            return Err(io::Error::last_os_error());
        }
        let result = unsafe { libc::syscall(libc::SYS_landlock_restrict_self, ruleset_fd, 0) };
        if result < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    })();
    unsafe {
        libc::close(ruleset_fd);
    }
    result
}

/// Advertise the executor binary as the in-sandbox Landlock helper when the
/// kernel supports Landlock.
pub(crate) fn configure_helper() {
    if std::env::var_os("PRISM_SANDBOX_LANDLOCK_HELPER").is_some() {
        return;
    }
    if version().is_err() {
        return;
    }
    if let Ok(exe) = std::env::current_exe() {
        std::env::set_var("PRISM_SANDBOX_LANDLOCK_HELPER", exe);
    }
}

pub(crate) fn run_helper() -> ExitCode {
    let mut args = std::env::args().skip(2);
    if args.next().as_deref() != Some("--") {
        eprintln!("prism-landlock: expected -- before the command");
        return ExitCode::FAILURE;
    }
    let Some(program) = args.next() else {
        eprintln!("prism-landlock: missing command");
        return ExitCode::FAILURE;
    };
    let rest: Vec<String> = args.collect();

    if let Err(error) = apply() {
        eprintln!("prism-landlock: apply failed: {error}");
        return ExitCode::FAILURE;
    }

    let error = Command::new(&program).args(rest).exec();
    eprintln!("prism-landlock: exec {program} failed: {error}");
    ExitCode::FAILURE
}
