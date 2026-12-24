//! Desktop-only process supervisor. Never selected by the container protocol.
use serde::Deserialize;
use std::io::{self, BufRead, Read};
use std::path::PathBuf;
use std::sync::mpsc;
use std::time::{Duration, Instant};

#[cfg(windows)]
#[path = "desktop/windows.rs"]
mod platform;
#[cfg(unix)]
#[path = "desktop/unix.rs"]
mod platform;

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Mode {
    Local,
    Native,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    mode: Mode,
    cwd: PathBuf,
    command: String,
    timeout_ms: u64,
}

fn run() -> io::Result<i32> {
    let mut line = String::new();
    io::stdin().lock().take(262144).read_line(&mut line)?;
    let req: Request = serde_json::from_str(&line)?;
    if !req.cwd.is_absolute()
        || req.cwd.parent().is_none()
        || !req.cwd.is_dir()
        || req.command.trim().is_empty()
        || req.command.contains('\0')
        || !(1..=600000).contains(&req.timeout_ms)
    {
        return Err(io::Error::other("Invalid desktop shell request"));
    }
    // The parent holds the pipe open. EOF means cancellation or backend exit.
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let _ = io::stdin().read(&mut [0]);
        let _ = tx.send(());
    });
    let mut process = platform::start(&req)?;
    let deadline = Instant::now() + Duration::from_millis(req.timeout_ms);
    loop {
        if let Some(code) = process.poll()? {
            return Ok(code);
        }
        if Instant::now() >= deadline {
            return Ok(124);
        }
        if rx.recv_timeout(Duration::from_millis(25)).is_ok() {
            return Ok(125);
        }
    }
}

fn main() {
    let code = run().unwrap_or_else(|error| {
        eprintln!("prism-shell: {error}");
        126
    });
    std::process::exit(code);
}
