use super::{Mode, Request};
use std::io;
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};

pub(super) struct Process(Child);

impl Process {
    pub(super) fn poll(&mut self) -> io::Result<Option<i32>> {
        Ok(self.0.try_wait()?.map(|s| s.code().unwrap_or(1)))
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        // The child is the leader of a dedicated process group.
        unsafe {
            libc::kill(-(self.0.id() as i32), libc::SIGKILL);
        }
        let _ = self.0.wait();
    }
}

#[cfg(target_os = "linux")]
fn sandbox(req: &Request) -> io::Result<Command> {
    let mut cmd = Command::new("/usr/bin/bwrap");
    cmd.args([
        "--die-with-parent",
        "--unshare-all",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]);
    for path in [
        "/usr",
        "/bin",
        "/lib",
        "/lib64",
        "/sbin",
        "/etc/ld.so.cache",
    ] {
        if std::path::Path::new(path).exists() {
            cmd.args(["--ro-bind", path, path]);
        }
    }
    cmd.arg("--bind")
        .arg(&req.cwd)
        .args(["/workspace", "--chdir", "/workspace", "--", "/bin/sh"]);
    Ok(cmd)
}

#[cfg(target_os = "macos")]
fn sandbox(req: &Request) -> io::Result<Command> {
    let mut cmd = Command::new("/usr/bin/sandbox-exec");
    cmd.arg("-D").arg(format!("ROOT={}",req.cwd.canonicalize()?.display()))
        .args(["-p",r#"(version 1)
        (deny default)
        (allow process-exec process-fork signal (target self))
        (allow sysctl-read)
        (allow file-read* (subpath "/System") (subpath "/bin") (subpath "/usr") (subpath "/Library") (literal "/dev/null"))
        (allow file-read* file-write* (subpath (param "ROOT")))
        (deny network*)"#,"/bin/sh"]);
    Ok(cmd)
}
#[cfg(not(any(target_os = "linux", target_os = "macos")))]
fn sandbox(_: &Request) -> io::Result<Command> {
    Err(io::Error::other("Native sandbox unavailable"))
}

pub(super) fn start(req: &Request) -> io::Result<Process> {
    let mut cmd = if req.mode == Mode::Native {
        sandbox(req)?
    } else {
        Command::new("/bin/sh")
    };
    cmd.current_dir(&req.cwd)
        .arg("-c")
        .arg(&req.command)
        .stdin(Stdio::null())
        .process_group(0);
    Ok(Process(cmd.spawn()?))
}
