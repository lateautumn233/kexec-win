#!/usr/bin/env bash
# Build AuxiliaryOS for the DroidVM test VM (configs/crosvm-virt_defconfig).
# Output: AuxiliaryOS/build-crosvm/{kernel.kern,initramfs.cpio}
set -euo pipefail
TOP="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$TOP/AuxiliaryOS"
O="$SRC/build-crosvm"
DEFCONFIG="$TOP/configs/crosvm-virt_defconfig"
mkdir -p "$O"
cd "$SRC"
# kconfig only accepts its fixed defconfig goals; build conf once, then feed our file directly.
make O="$O" ARCH=arm64 qemu_defconfig >/dev/null
ARCH=arm64 srctree="$SRC" KCONFIG_CONFIG="$O/.config" "$O/scripts/kconfig/conf" --defconfig="$DEFCONFIG" "$SRC/Kconfig"
for s in F2FS_FS NTFS_FS FAT_FS QEMU; do
  grep -q "^CONFIG_$s=y" "$O/.config" || { echo "FAIL: CONFIG_$s missing" >&2; exit 1; }
done
# gcc 15 makes -Wformat-security an error; upstream builds with an older toolchain.
make O="$O" ARCH=arm64 LTO=0 CFLAGS="-Wno-error=format-security" -j"$(nproc)" "$@"
ls -la "$O/kernel.kern" "$O/initramfs.cpio"
