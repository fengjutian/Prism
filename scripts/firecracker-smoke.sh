#!/usr/bin/env bash
# Boot a disposable Firecracker guest and verify that its init process ran.
set -euo pipefail

if [[ $# != 2 ]]; then
    echo "Usage: bash $0 <Firecracker-compatible Linux kernel> <static BusyBox>" >&2
    exit 2
fi

if [[ $(uname -s) != Linux || ! -c /dev/kvm || ! -r /dev/kvm || ! -w /dev/kvm ]]; then
    echo 'Firecracker smoke test requires Linux and read/write access to /dev/kvm.' >&2
    exit 2
fi

for tool in firecracker cpio gzip timeout mktemp; do
    command -v "$tool" >/dev/null || { echo "Missing tool: $tool" >&2; exit 2; }
done

kernel=$1
busybox=$2
if [[ ! -f $kernel || ! -x $busybox ]]; then
    echo 'Provide a kernel image and an executable static BusyBox for the host architecture.' >&2
    exit 2
fi

scratch=$(mktemp -d)
trap 'rm -r -- "$scratch"' EXIT
mkdir -p "$scratch/root/bin" "$scratch/root/dev"
cp -- "$kernel" "$scratch/vmlinux"
cp -- "$busybox" "$scratch/root/bin/busybox"
ln -s busybox "$scratch/root/bin/sh"

cat > "$scratch/root/init" <<'INIT'
#!/bin/sh
/bin/busybox mount -t devtmpfs devtmpfs /dev || exit 1
exec >/dev/console 2>&1
echo OPEN_AGENT_OS_FIRECRACKER_GUEST_READY
exec /bin/busybox poweroff -f
INIT
chmod +x "$scratch/root/init"

(
    cd "$scratch/root"
    find . -print0 | cpio --null -o -H newc | gzip > ../initramfs.cpio.gz
)

case $(uname -m) in
    x86_64) console=ttyS0 ;;
    aarch64) console=ttyAMA0 ;;
    *) echo 'Supported host architectures: x86_64 and aarch64.' >&2; exit 2 ;;
esac

cat > "$scratch/vm.json" <<JSON
{
  "boot-source": {
    "kernel_image_path": "vmlinux",
    "initrd_path": "initramfs.cpio.gz",
    "boot_args": "console=$console reboot=k panic=1 rdinit=/init"
  },
  "drives": [],
  "machine-config": {"vcpu_count": 1, "mem_size_mib": 128}
}
JSON

if (cd "$scratch" && timeout --kill-after=5s 30s firecracker --no-api --config-file vm.json) \
    > "$scratch/guest.log" 2>&1 \
    && grep -Fxq OPEN_AGENT_OS_FIRECRACKER_GUEST_READY < <(tr -d '\r' < "$scratch/guest.log"); then
    echo 'Firecracker microVM booted and ran guest init.'
else
    cat "$scratch/guest.log" >&2
    exit 1
fi
