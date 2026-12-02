#!/usr/bin/env bash
# 构建 Firecracker guest 的 initramfs：static agent + busybox + /init。
#
# 产物是一个 cpio.gz，配合内核镜像一起喂给 firecracker：
#   AGENT_EXECUTOR_FC_KERNEL=<kernel>
#   AGENT_EXECUTOR_FC_INITRD=<out>/initramfs.cpio.gz
#
# 为什么用 initramfs 而不是 rootfs 磁盘：
#   - 没有块设备，就没有「盘坏了 / 只读 / 空间不足」这些失败模式；
#   - guest 里不落任何持久数据，一次执行一个 VM，天然无状态；
#   - 造镜像只需要 cpio + gzip，不需要 mkfs / mount / loop 设备。
set -euo pipefail

usage() {
    cat >&2 <<'USAGE'
Usage: bash scripts/build-firecracker-initramfs.sh --kernel <vmlinux> --busybox <static busybox> --out <dir> [--target <rust target>]

  --kernel   Firecracker 可引导的 Linux 内核镜像
  --busybox  静态编译的 busybox（提供 sh / mount / poweroff 等）
  --out      输出目录（写入 initramfs.cpio.gz）
  --target   Rust 目标三元组，默认 x86_64-unknown-linux-musl
USAGE
    exit 2
}

kernel=""
busybox=""
out=""
target="x86_64-unknown-linux-musl"

while [[ $# -gt 0 ]]; do
    case $1 in
        --kernel) kernel=$2; shift 2 ;;
        --busybox) busybox=$2; shift 2 ;;
        --out) out=$2; shift 2 ;;
        --target) target=$2; shift 2 ;;
        -h|--help) usage ;;
        *) echo "未知参数: $1" >&2; usage ;;
    esac
done

[[ -n $kernel && -n $busybox && -n $out ]] || usage
[[ $(uname -s) == Linux ]] || { echo '该脚本只能在 Linux 上运行（需要 cpio/gzip 与 musl 交叉工具链）。' >&2; exit 2; }
for tool in cargo cpio gzip; do
    command -v "$tool" >/dev/null || { echo "缺少工具: $tool" >&2; exit 2; }
done
[[ -f $kernel ]] || { echo "内核镜像不存在: $kernel" >&2; exit 2; }
[[ -x $busybox ]] || { echo "busybox 不存在或不可执行: $busybox" >&2; exit 2; }

repo_root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$out"
scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
root=$scratch/root
mkdir -p "$root/bin" "$root/dev" "$root/proc" "$root/sys" "$root/tmp" "$root/workspace/output"

echo '==> 编译 guest agent（static）'
cargo build --release --locked \
    --manifest-path "$repo_root/rust-executor/Cargo.toml" \
    --target "$target"
agent="$repo_root/rust-executor/target/$target/release/agent-executor"
[[ -x $agent ]] || { echo "构建产物不存在: $agent" >&2; exit 1; }

install -m 0755 "$agent" "$root/agent"
install -m 0755 "$busybox" "$root/bin/busybox"
for applet in sh mount mkdir cat poweroff sync ls; do
    ln -sf busybox "$root/bin/$applet"
done

# PID 1 的 init：先把 /dev、/proc、/sys 挂起来（agent 需要 /dev/console 与 reboot），
# 再把控制台指向串口——宿主会把 console 收进 console.log，启动失败时拿它解释原因。
cat > "$root/init" <<'INIT'
#!/bin/busybox sh
/bin/busybox mount -t devtmpfs devtmpfs /dev
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mkdir -p /workspace/output /tmp
exec >/dev/console 2>&1
echo OPEN_AGENT_OS_FIRECRACKER_GUEST_READY
/agent --guest-agent
# agent 正常路径会自己 poweroff；走到这里说明它异常退出，别让宿主白等。
/bin/busybox poweroff -f
INIT
chmod +x "$root/init"

echo '==> 打包 initramfs'
(
    cd "$root"
    find . -print0 | cpio --null -o -H newc 2>/dev/null | gzip -9 > "$out/initramfs.cpio.gz"
)

echo
echo "完成：$out/initramfs.cpio.gz"
echo "接着设置："
echo "  export AGENT_EXECUTOR_FC_KERNEL=$kernel"
echo "  export AGENT_EXECUTOR_FC_INITRD=$out/initramfs.cpio.gz"
echo "  agent-executor --check   # 确认 firecracker 的 available 是 true"
