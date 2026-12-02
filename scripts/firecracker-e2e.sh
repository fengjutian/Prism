#!/usr/bin/env bash
# Firecracker 后端的端到端冒烟：真的起一个 microVM，跑一条命令，取回产物。
#
# 前置：
#   - Linux，且 /dev/kvm 可读写；
#   - firecracker 二进制在 PATH（或设置 AGENT_EXECUTOR_FC_BIN）；
#   - 内核镜像与 initramfs：
#       bash scripts/build-firecracker-initramfs.sh --kernel <vmlinux> --busybox <busybox> --out /tmp/fc
#   - 执行器二进制：cargo build --release --manifest-path rust-executor/Cargo.toml
#
# 用法：
#   bash scripts/firecracker-e2e.sh [path/to/agent-executor]
set -euo pipefail

executor=${1:-rust-executor/target/release/agent-executor}
: "${AGENT_EXECUTOR_FC_KERNEL:?需要 AGENT_EXECUTOR_FC_KERNEL}"
: "${AGENT_EXECUTOR_FC_INITRD:?需要 AGENT_EXECUTOR_FC_INITRD}"

[[ -x $executor ]] || { echo "执行器不存在: $executor" >&2; exit 2; }
[[ -c /dev/kvm && -r /dev/kvm && -w /dev/kvm ]] || { echo '需要可读写的 /dev/kvm' >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
mkdir -p "$work/workspace/output"

echo '==> --check'
"$executor" --check

echo '==> 执行一次 microVM 任务'
cat > "$work/request.json" <<JSON
{
  "schema_version": "2",
  "tool": "shell",
  "image": "firecracker-rootfs",
  "argv": ["/bin/sh", "-lc", "echo hello-from-microvm; echo 数据 > /workspace/output/report.txt; echo oops >&2"],
  "workspace_dir": "$work/workspace",
  "timeout_seconds": 20,
  "memory_mb": 256,
  "cpus": 1,
  "max_output_bytes": 65536,
  "max_artifact_bytes": 1048576,
  "max_artifacts": 10,
  "sandbox": {"backend": "firecracker"}
}
JSON

set +e
"$executor" < "$work/request.json" > "$work/frames.ndjson" 2> "$work/stderr.txt"
status=$?
set -e
echo "--- 帧 ---"
cat "$work/frames.ndjson"
echo "--- stderr ---"
cat "$work/stderr.txt" >&2

[[ $status == 0 ]] || { echo "执行器退出码 $status" >&2; exit 1; }
grep -q 'hello-from-microvm' "$work/frames.ndjson" || { echo '没收到 stdout 日志帧' >&2; exit 1; }
grep -q '"status":"succeeded"' "$work/frames.ndjson" || { echo '结果不是 succeeded' >&2; exit 1; }
grep -q '数据' "$work/workspace/output/report.txt" || { echo '产物没有回传' >&2; exit 1; }

echo 'Firecracker 后端端到端通过。'
