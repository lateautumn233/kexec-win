# kexec-win：AuxiliaryOS 经 kexec 拉起 f2fs 上 VHDX 里的 Windows —— 方案

日期：2026-12-05。状态：已实施，WinPE 可经 AuxOS 开到桌面；进度与结论见 `progress.md`，对 AuxOS 的改动见 `patches/`。

## 0. 目标与约束

- 目标：AuxiliaryOS（下称 AuxOS）作为"kexec 系统"，从 f2fs 分区里的 VHDX 启动现有的 Windows
  （`~/winf2fs` V3 阶段的平铺 PE：`bootdisk.img` 的 f2fs 分区里的 `/vhd/pe.vhdx`）。
- 一切运行操作在 **DroidVM 虚拟机**里做（手机 Gunyah + crosvm），不碰真机 kexec。
- 不改宿主分区；测试盘 `bootdisk.img` 同时挂在 Windows VM 和 "winf2fs VHDX boot test" VM 上，
  **三个 VM 不能同时开**。宿主盘只剩约 8 GB，不拉 8.6 GB 的盘镜像回开发机。
- 目录：`~/Project/kexec-win/AuxiliaryOS`（上游克隆，0600aa64b），文档在 `docs/`，
  自己的脚本/工具以后放 `tools/`，对 AuxOS 的改动以补丁形式放 `patches/`（上游不提交）。

## 1. 参考：trmm.net/chainload 的做法为什么不能照搬

Trammell Hudson 的方案（safeboot-loader）：Linux 作为 UEFI 应用运行、**永不退出启动服务**，
用 `memmap=exactmap` 把自己关在固件分给它的 1 GiB 里，最后用 kexec 跳回一个蹦床，恢复
UEFI 的 CR3/GDT/IDT 后调用真固件的 `LoadImage/StartImage(bootmgfw.efi)`。
核心前提是"**真固件还活着可以回去**"。

我们的最终场景（手机）是 Android → kexec-lkm → AuxOS，固件早已被 Linux 退出，无处可回；
VM 里虽然有 edk2，但要验证的正是手机那条链。它给我们的启发是两点：

1. 不要 kexec NT 内核本身（quibble 路线脆弱），而是让 **bootmgfw.efi 在一个 UEFI 环境里正常运行**，
   由它自己走 winload → ExitBootServices → 内核。
2. 磁盘由加载器以 BlockIo 形式提供给 bootmgr（他们是 RamDisk 放 BEK，我们是 VHDX 虚拟盘）。

AuxOS 恰好自带"这个 UEFI 环境"，所以不需要回到真固件。

## 2. AuxOS 现有能力（源码核实）

| 能力 | 位置 | 结论 |
|---|---|---|
| 运行原生 EFI 程序 | `kernel/uefi/`（约 1.8 万行）、用户态 `efi create/run`（`user/efi/main.c`） | 启动服务、DXE 调度、BlockIo/文件系统/GOP/控制台/网络等 provider；执行级别 el0/el1/**native（CPU0 EL1）** |
| ExitBootServices = kexec | `kernel/uefi/execution/boot-exit.c` | 捕获调用者寄存器做成 `KEXEC_ENTRY_ARM64_CONTINUATION`，AuxOS 退场后回到 loader 继续执行，x0=EFI_SUCCESS |
| 退出后的 runtime services | `kernel/uefi/retained/`、`docs/design/efi-p0.md` | 只读快照：GetVariable/GetTime 等；**不支持 SetVirtualAddressMap**（Windows 会怎样见 §6 R3） |
| DT → ACPI | `kernel/firmware/acpi/arm/`（madt/mcfg/dsdt-pci/fixed=FADT·GTDT·SPCR） | 带 MSI frame（GICv2m 式），**没有 Gunyah MBI**（edk2 有 `GunyahMbiAcpiDxe`） |
| Windows 相关工具 | `user/bcdedit`、`user/regedit`、`libbcdedit` | 能改 BCD/注册表 hive |
| 存储/文件系统 | `virtio-block.c`、`dm`（linear/zero）、`loop.c`、`fs/{f2fs,ntfs,fat}` | 足够在 AuxOS 里拼出 VHDX 虚拟盘 |
| 交接测试 | 提交史 "Linux EFI handoff boots" 等 | **只验证过 Linux EFI stub**，没有 bootmgfw/winload 的记录 |

crosvm 侧：`aarch64/src/lib.rs:548 load_kernel` 支持带 arm64 Image 头的内核（AuxOS 的 `kernel.kern` 就是），
App 的 VM 配置 `boot.protocol` 可选 `linux`（`kernel`/`initrd`/`cmdline` 字段），不经 edk2。

## 3. 总体方案

```
crosvm(Gunyah) --linux 直接加载--> AuxOS kernel.kern + initramfs（x0=crosvm 生成的 DT）
  AuxOS: virtio-blk 看到 bootdisk.img → 找 f2fs 分区
       → vhdmap：读 f2fs 里 /vhd/pe.vhdx 的区段 + VHDX BAT → dm-linear/zero 表
       → /dev/dm-0 = VHDX 虚拟盘（GPT: ESP + NTFS）
       → AuxOS 根据 DT 生成 ACPI；simplefb → GOP
  efi create --execution native
  efi run <ESP>\EFI\Microsoft\Boot\bootmgfw.efi   （LoadedImage.DeviceHandle = 虚拟盘 ESP）
  bootmgr → BCD(device=partition) → winload → ExitBootServices
  ==== AuxOS 的 kexec continuation：AuxOS 退场 ====
  NT 内核：ACPI/GOP 来自 AuxOS 的表；viostor 接物理盘；f2fsvd.sys 重新拼出同一块虚拟盘 → PE 桌面
```

和现在 edk2 + f2fsboot.efi 的链相比，只是把"固件 + f2fsboot.efi"换成"AuxOS + vhdmap"，
**内核半（viostor + f2fsvd.sys + PE）一个字节不改**。这与手机最终链路中 AuxOS 之后的部分完全一致。

### 3.1 为什么虚拟盘在 AuxOS 内核里做，而不是跑 f2fsboot.efi

`f2fsboot.efi` 自己 `InstallMultipleProtocolInterfaces(BlockIo)` 再 `ConnectController`，期望固件的
分区驱动和 FAT 驱动接上去。AuxOS 的 `ConnectController`（`controller-connect.c`）只调用 **EFI 驱动的
DriverBinding**，内核原生 provider 不会绑到应用装的 BlockIo 上 → ESP 不出现、`LoadImage` 找不到 bootmgr。
而在内核里做成 dm 设备后，它就是 AuxOS 的普通块设备，分区/FAT/BlockIo/DevicePath 全走原生路径。

`vhdmap` 复用 `~/winf2fs/boot/bootdisk.c` + `core/`（f2fs 文件 → 物理区段 → VHDX BAT → 扇区映射，
宿主已有测试），编成 AuxOS 用户态程序，输出 dm 表；不写盘、不经 AuxOS 的 f2fs 驱动。
`f2fsboot.efi` 路线保留为备选（需要给 AuxOS 补"原生 provider 绑定应用装的 BlockIo"）。

### 3.2 为什么用 crosvm 直接加载 AuxOS，而不是 edk2 → AuxOS

直接加载 = 手机上 kexec-lkm 交给 AuxOS 的形态（只有 DT，没有 UEFI/ACPI），验证的是同一条代码路径。
edk2 → AuxOS（AuxOS 作为 EFI 程序，`kernel/uefi/loader/`）可继承 edk2 的 ACPI 表，作为 **ACPI 不够用时的保底**（§5 止损点 1）。

## 4. 阶段

### K0 AuxOS 在 DroidVM 里起来
- 新 defconfig `configs/crosvm-virt_defconfig`（以 `qemu_defconfig` 为底）：virtio-pci/mmio、virtio-block、
  pl011/sbsa（crosvm 的 sbsa 串口）、simplefb、GICv3、PSCI(hvc)、f2fs/ntfs/fat、dm、UEFI、ACPI 生成；
  构建沿用 `~/kexec/scripts/build-auxos.sh` 的做法（ARCH=arm64、LTO=0、gcc15 的 format-security）。
- `tools/auxvm.py`：照 `~/winf2fs/tools/bootvm.py`（复用其 vmdisk/ipc 部分）在 App 里建
  "kexec-win AuxOS test"：`protocol=linux`、kernel/initrd 推到 `/data/media/0/DroidVM/kexec-win/`、
  `--block bootdisk.img`、simplefb 显示、`--dump-device-tree-blob` 存 DT。
- 验收：串口有 AuxOS shell；看到 virtio 盘和 GPT；DT 已存下。

### K1 ACPI 对照
- 在 AuxOS 里导出它生成的表；在 Windows VM 里导出 edk2 的表（同一 crosvm 配置）；逐表对照
  MADT/GTDT/MCFG/SPCR/DSDT(PCI _PRT、_CRS)/FADT。
- 预期缺口：MBI（无则 Windows 回落 INTx，磁盘本来就走 INTx+轮询，可接受）、PPTT、DBG2。
  必要的补到 AuxOS（补丁放 `patches/`）。
- 验收：表通过 iasl 反编译无错；关键设备都有描述。

### K2 VHDX 虚拟盘
- `vhdmap` + dm 表 → `/dev/dm-0`；AuxOS 能挂上其中的 ESP(FAT) 和 NTFS 只读看文件。
- 验收：在 AuxOS 里对虚拟盘取若干区间哈希，与宿主 `boot/host/vdcat` 对盘镜像（K2 时临时从手机读取
  对应区间，不拉整盘）结果一致。

### K3 bootmgfw 在 AuxOS UEFI 里运行
- `efi create --execution native` → `efi run` 虚拟盘 ESP 上的 bootmgfw.efi；打开 AuxOS 的
  EFI 服务追踪（`service-trace.c`）记录缺失的协议/返回值。
- BCD 开 EMS 和 bootdebug，串口看 bootmgr/winload。
- 预期要补：DevicePath（HardDrive 节点）、bootmgr 查询的协议（如 RNG、MemoryAttribute 已有）、
  变量（BootCurrent/OsIndications 之类）。逐个补，一次上机收集全部缺失项。
- 验收：winload 读完内核和启动驱动，调用 ExitBootServices。

### K4 交接到 NT 内核 → PE 桌面
- ExitBootServices 的 kexec continuation；Windows 用 AuxOS 的 ACPI、GOP（simplefb）、retained runtime。
- 内核阶段 viostor + f2fsvd.sys 接管，与 V3 相同。
- 验收：PE 桌面（`adb exec-out screencap`），EMS 无蓝屏。

### K5（不在本次范围）手机
- Android → kexec-lkm → AuxOS 已在 `~/kexec` 跑通；但 Windows 在 SM8750 上需要整套高通驱动和
  真 DSDT，是另一个工程。本方案只保证 AuxOS 之后的链在 VM 里成立。

## 5. 止损点
1. **K1 ACPI 补不齐**（如 Windows 内核早期 0x5C/0xA5）：切 edk2 → AuxOS-as-EFI-app，继承 edk2 的表，K2 以后不变。
2. **K3 bootmgr 依赖大量未实现协议**（补丁量远超预期）：评估 f2fsboot.efi 路线或回报用户，不硬上。
3. **K4 交接后内核起不来且查不出原因**：对照 AuxOS 交接 Linux EFI stub 的路径（已有测试）缩小范围。

## 6. 风险
- R1 AuxOS 当 Gunyah 客户机从未验证（上游测的是 QEMU 和真机）：PSCI 走 hvc、计时器、GIC 再分发器布局。
- R2 bootmgfw 是闭源大程序，对固件的期望比 Linux EFI stub 多得多（HII、变量、DevicePath 文本）。
- R3 retained runtime 不支持 SetVirtualAddressMap：Windows 总是调用它；若 Windows 把不支持当错误，
  需要给 AuxOS 实现（物理恒等映射下可做最小实现）。
- R4 GOP：AuxOS 的 simplefb provider 交接后帧缓冲是否保持映射、格式与 Windows BasicDisplay 是否兼容。
- R5 测试盘共用：误同时启动两个 VM 会损坏 f2fs；`auxvm.py start` 先检查另两个 VM 已停。

## 7. 需要你确认的点
1. VM 里用 **crosvm 直接加载 AuxOS**（贴近手机）为主、edk2 → AuxOS 为保底，可以吗？
2. 虚拟盘走 **AuxOS 内核 dm + vhdmap（复用 winf2fs bootdisk.c）**，不跑 f2fsboot.efi，可以吗？
3. 对 AuxOS 的改动以补丁存 `patches/`，不推上游，可以吗？
4. K5（手机上真跑 Windows）不在本次范围，同意吗？
