//! 读取出口代理写入的拒绝事件，并归属到当前任务。
//!
//! 代理侧事件文件是共享 JSONL；只有启用 token 认证时 `user` 才是可归属的
//! job id，因此这里不启用 token 时不把事件放进任务结果。

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::PathBuf;

use crate::protocol::EgressViolation;
use crate::sandbox::EGRESS_TOKEN_ENV;

const ENV_EVENT_LOG: &str = "EXECUTOR_EGRESS_EVENT_LOG";
const MAX_EVENT_READ_BYTES: u64 = 1024 * 1024;
const MAX_VIOLATIONS: usize = 100;

/// 任务开始前记录事件文件位置，只读取本任务期间新增的部分。
pub(crate) struct Snapshot {
    path: PathBuf,
    offset: u64,
}

pub(crate) fn snapshot() -> Option<Snapshot> {
    let path = std::env::var_os(ENV_EVENT_LOG)?;
    if path.is_empty() {
        return None;
    }
    let token = std::env::var(EGRESS_TOKEN_ENV).ok()?;
    if token.is_empty() {
        return None;
    }
    let path = PathBuf::from(path);
    let offset = std::fs::metadata(&path).map(|meta| meta.len()).unwrap_or(0);
    Some(Snapshot { path, offset })
}

pub(crate) fn violations_since(snapshot: &Snapshot, job_id: &str) -> Vec<EgressViolation> {
    let Ok(metadata) = std::fs::metadata(&snapshot.path) else {
        return Vec::new();
    };
    let offset = if snapshot.offset > metadata.len() {
        0
    } else {
        snapshot.offset
    };
    let Ok(mut file) = File::open(&snapshot.path) else {
        return Vec::new();
    };
    if file.seek(SeekFrom::Start(offset)).is_err() {
        return Vec::new();
    }
    let mut bytes = Vec::new();
    if file
        .take(MAX_EVENT_READ_BYTES)
        .read_to_end(&mut bytes)
        .is_err()
    {
        return Vec::new();
    }
    let text = String::from_utf8_lossy(&bytes);
    parse_lines(&text, job_id)
}

fn parse_lines(text: &str, job_id: &str) -> Vec<EgressViolation> {
    let mut violations = Vec::new();
    for line in text.lines() {
        if violations.len() >= MAX_VIOLATIONS {
            break;
        }
        let Ok(event) = serde_json::from_str::<EgressViolation>(line) else {
            continue;
        };
        if event.user == job_id {
            violations.push(event);
        }
    }
    violations
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filters_events_by_job_id_and_ignores_bad_lines() {
        let text = concat!(
            "{\"time\":\"2026-01-01T00:00:00Z\",\"protocol\":\"http\",\"method\":\"GET\",\"user\":\"job-a\",\"host\":\"a.example\",\"port\":80,\"reason\":\"not-allowlisted\"}\n",
            "not json\n",
            "{\"time\":\"2026-01-01T00:00:01Z\",\"protocol\":\"socks5\",\"method\":\"CONNECT\",\"user\":\"job-b\",\"host\":\"b.example\",\"port\":443,\"reason\":\"not-allowlisted\"}\n",
            "{\"time\":\"2026-01-01T00:00:02Z\",\"protocol\":\"http\",\"method\":\"GET\",\"user\":\"job-a\",\"host\":\"c.example\",\"port\":8080,\"reason\":\"not-allowlisted\"}\n"
        );
        let events = parse_lines(text, "job-a");
        assert_eq!(events.len(), 2);
        assert_eq!(events[0].host, "a.example");
        assert_eq!(events[1].host, "c.example");
        assert_eq!(events[1].protocol, "http");
    }
}
