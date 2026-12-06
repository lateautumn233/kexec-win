# kexec-win 进度

方案见 [plan.md](plan.md)。

## 2026-12-05

### K0 AuxOS 在 DroidVM 里起来 —— 完成
- `configs/crosvm-virt_defconfig` + `tools/build-auxos.sh`；VM "kexec-win AuxOS test"（`tools/auxvm.py`，复用 winf2fs bootvm/vmdisk）。
  protocol=linux、关大页（否则常报 Huge-page control busy）、2 GiB/4 核、只留 simplefb（gpu-0 屏关掉）。
- 串口可脚本控制：daemon IPC `vm_console_write`（stream=sbsa1）；`auxvm.py run '命令'`、`auxvm.py winboot -r`。
- 上游 Makefile 修复：qcom-smp.c 只在 QCOM_SOC 下编。

### K1 ACPI —— 可用
- crosvm 的 pl011 中断是边沿触发、ECAM 基址 0x10000 未按 1 MiB 对齐，AuxOS 原先直接放弃生成 ACPI；已补（uart.edge、ECAM 4 KiB 对齐）。
- `efi_acpi_dump` 命令行开关把物化后的表打进日志，iasl 检查：FACP/DSDT/GTDT/SPCR/APIC/MCFG/PPTT/BGRT 合理。
- 遗留：SPCR 与 DSDT COM0 的中断写成 44，DT 实际是 SPI 17 = GSI 49。

### K2 VHDX 虚拟盘 —— 完成
- AuxOS 新增 `/dev/mapper-control`（`include/stdc/linux/aux-dm.h`、`kernel/drivers/storage/dm/control.c`，可要求分区扫描）。
- `user/vhdmap`：直接编进 ~/winf2fs 的 core/ 与 boot/bootdisk.c，把 /vhd/pe.vhdx 映射成 dm-0（3 个线性段），分区 dm-01 MSR、dm-02 ESP、dm-03 NTFS；`-v` 抽样对比参考读取器 0 差异。

### K3 bootmgr/winload —— 完成
- PL011 串口窗口（serial-window.c 原来只模拟 GENI）：Windows EMS 直接写 0x6000；winload 用自己的页表映射串口，翻译时对 MMIO 目标放行。
- GOP：simplefb 不支持交接，GOP 是 BltOnly，bootmgr 不检查直接写 FrameBufferBase=0 → 临时用上游开关 `efi_framebuffer_mirror`。
- 结果：Boot Manager 菜单经 EMS 出现在串口，winload 跑约 55 s（陷入模拟），ExitBootServices 成功：
  `kexec-arm64: entering EL1`。

### K4 NT 内核 —— 卡住
- 交接后串口无任何输出（edk2 路线下内核一开始就打 `<machine-info>` XML），crosvm 读盘计数不再增长 → 内核在 headless 初始化之前就停了。
- 对照实验：同一 VM 用 `efi run` 启动 Ubuntu 7.3 arm64 内核（`acpi=force`）完全正常：AuxOS ACPI、GICv3、4 核 PSCI、GICv2m(MBI)、定时器、PCI/virtio 都 OK，停在无 root 的 panic（预期）。
  → AuxOS 在 Gunyah 上的交接与 ACPI 没问题，问题在 Windows 特有部分。
- 嫌疑：(1) AuxOS 对 NT 内核打的 errata 补丁（日志 `kernel errata patched (bromine loader)`）是否匹配本 PE 版本；
  (2) 交接时的 GIC/系统寄存器状态与 Windows HAL 的期望；(3) 早期蓝屏只会画在 GOP 上，目前 GOP 是 RAM 镜像，交接后看不见。
- 下一步：让 GOP 直接指向 simplefb 真实帧缓冲（Windows 交接后桌面也需要它），先看到蓝屏代码再定位。

### K5 让 Windows 内核开口 —— 进行中
- GOP 直指真实扫描缓冲：新增 `mm_pinned_adopt_phys()`（包一段不属于自己的物理内存，只持 vmap 别名）+ 命令行
  `efi_gop_scanout=0xfb800000`，EFI 显示区域直接 adopt simplefb 的 no-map 内存，于是 FrameBufferBase 就是宿主真正
  扫描输出的地址，交接后 Windows 画的东西仍然可见。已上机：bootmgr/winload 一切照旧，交接成功（ExitBootServices 142ms）。
- 交接后依旧零字节串口输出；宿主侧观察 crosvm：CPU 还在烧（5 s ≈ 5 CPU·s），但 `read_bytes` 完全不增长 →
  内核在原地空转/已 bugcheck。手机当时在前台播视频，没有抢前台截屏。
- 新假说（正在验证）：**缺 DBG2**。微软要求所有系统都有调试端口表，Windows 用 DBG2 的 Port Type 选择 KD 传输、
  用 Port Subtype 选硬件接口；没有 DBG2 则 KD 初始化无从谈起，而内核最早的串口输出正来自这条链路（SBBR 也把 DBG2
  列为必需；Linux 把它列为 optional，所以对照实验通过说明不了问题）。
  AuxOS 的 ACPI 生成器只有 FACP/DSDT/GTDT/SPCR/APIC/MCFG/PPTT/BGRT，确实没有 DBG2 → 已在
  `kernel/firmware/acpi/arm/fixed.c` 补上生成（串口子类型 PL011 0x3，命名空间指向 `\_SB.COM0`）。
- DBG2 已生成并上机（XSDT 里能看到签名），Windows 行为没有变化 → 缺 DBG2 不是根因（但这表本来就该有，保留）。
- **simplefb 的物理地址是 0xff800000，不是 0xfb800000**：旧 dts 是另一次不同配置的 dump，crosvm 按内存布局动态放
  帧缓冲，每次要重新 `auxvm.py dtb` 确认（host log 里 `simplefb: ... guest_addr=` 也写了）。前两次 scanout 实验
  等于往普通 RAM 里画，白跑。
- 地址改对后再跑：交接成功，打开 app 的"原生显示"看到的是**全黑**——Windows 内核交接后连一个像素都没画，
  也没有蓝屏。结合串口零字节、磁盘读计数不增长、CPU 持续满载 → 内核在任何输出手段（KD/EMS/bootvid）就绪之前就
  已经原地打转。
- SPCR 中断 44 的疑点作废：crosvm 的 SPI 号按设备创建顺序动态分配，DTB 与那次 ACPI dump 来自不同配置的两次运行。

### 对 AuxOS 的改动（工作树，未导出 patches/）
Makefile qcom-smp、pl01x 边沿中断、ECAM 对齐、dm 控制设备 + dm_create_flags、vhdmap、kifs 登记、serial-window PL011 + MMIO 放行 + 诊断、
异常转交日志（thread-state.c）、efi_acpi_dump、mm_pinned_adopt_phys + efi_gop_scanout、DBG2 生成。

### 现场状态
- initrd 已改回 `initramfs.cpio`（对照实验版仍在手机上，叫 `initramfs-linux.cpio`）。
- 命令行：`loglevel=6 maxcpus=1 efi_trace_errors efi_gop_scanout=0xfb800000`（scanout 模式会自动打开 linear framebuffer，
  不再需要 `efi_framebuffer_mirror`）。
- 看画面：DroidVM 要在前台并打开"原生显示"，再 `adb exec-out screencap`。
- 命令行里的 scanout 地址要和当次 DTB 一致，当前是 `efi_gop_scanout=0xff800000`。

### 根因线索：交接时 VBAR_EL1 = 0（2026-12-05 晚）
把 `kexec/arm64/prepare.c` 里那条 verbose 改成 INFO 后拿到交接瞬间的状态：

    entry pc 0x8c0011a8 sp 0x89ca42c0 sctlr 0x30d0198d ttbr0 0x88220000 tcr 0x180903510 vbar 0

- sctlr 的 M/C/I 都是 1、ttbr0/tcr 有值 → winload 自己的页表被正确搬进真 EL1，MMU 状态没问题。
- **vbar = 0**：winload 从不设置 VBAR（真机上它继承 UEFI 固件的向量表），AuxOS 在 EL0 模拟期间这个寄存器是
  `ARM64_EMULATED_VBAR`，初值 0，交接时被原样写进 VBAR_EL1。于是交接后**任何**异常都会跳到地址 0，
  取指再异常 → 无限循环：CPU 满载、串口零字节、不读盘、屏幕不动，全部对上。
- 真机上这一段由固件向量兜着，直到 Windows 内核自己装 VBAR 为止；AuxOS 交接后内核已经退出，它的向量也不能再用。
- 办法：在 kexec 的保留控制内存里放一张最小向量表，vbar 为 0 时指过去；处理程序关 MMU、把 ESR/ELR/FAR 写到
  物理串口再停机。既补上这个洞，也正好把 Windows 第一次异常的现场打印出来。

### 补上 EL1 的 VBAR 兜底 —— Windows 开始读盘了
- 上游只在 **EL2** 目标上做了 "vbar 为 0 就指向 kexec 控制内存里的向量"（`prepare.c`），EL1 路径没有这段兜底。
- 已补：`kexec_arm64_set_mmu()` 里 EL1 也兜底；并把原来 16 个 `wfe; b .` 的占位向量换成真正的报告向量
  （`trampoline.S` 的 `kexec_arm64_fault_vectors_*`）：关 MMU、把 slot/ESR/ELR/FAR 十六进制打到
  `kexec_vector_uart=` 指定的 UART（0 则静默停机），然后 park。向量页是恒等映射且可执行，交接代码本来就校验过。
- 上机（`kexec_vector_uart=0x6000`）：vbar 变成 0xf40c6000，交接后 **crosvm 的 read_bytes 从 1.49 GB 涨到 2.15 GB
  （5 秒 41 MB）**——内核真的在加载；之前几次是完全不增长。读到 2.15 GB 后停住，CPU 仍满载，串口仍无 Windows 输出，
  兜底向量也没打印（说明没走到异常，或异常发生在 Windows 自己换了 VBAR 之后）。
- 待确认：屏幕现在是什么（需要 DroidVM 在前台 + 原生显示）。另外 PE 的 OS 条目是否开了 bootems 也值得查——
  "串口零字节" 有可能本来就是正常的（bootmgr 的 [EMS Enabled] 只说明 boot 条目开了）。

### 交接后到底发生了什么（2026-12-06 凌晨）
一串排查，结论按可靠度排列：

1. **交接确实完成，目标代码确实在跑。** 在 trampoline 的 `.Lrestore` 和 `eret` 前各打了一个串口标记（`R`/`E`），
   两个都出现了。
2. **诊断向量可用。** `kexec_entry_fault=1` 把交接目标指向 0xdead0000，向量如实报出
   `slot=4 ESR=0x86000006 ELR=0xdead0000`（取指翻译错误）。所以"Windows 那边没有打印"等于"Windows 那边没有异常"。
3. **Windows 交接后一次 EFI 运行时服务都没调。** 在 retained dispatch 入口插 `brk #2`，没有触发
   （Windows 本来就不调用 SetVirtualAddressMap，这条只是排除）。
4. **开了内核调试器仍然零输出。** 用 AuxOS 自带的 `bcdedit` 把 PE 的 OS 条目改成
   `KernelDebuggerEnabled Yes` + `DisableCrashAutoReboot Yes`（`/store` 指 ESP 上的 BCD，改完必须 umount 刷盘，
   否则 VM 一停就丢）。BCD 里本来就有 `emsenabled Yes`。KD 在 KdInitSystem 很早就会发包，仍然零字节
   → 内核根本没走到那里。
5. **Gunyah 不让 guest 自己单步。** 实现了软件单步追踪（`kexec_entry_step=N`：交接时置 PSTATE.SS、清 D，
   向量里计数并续步），`eret` 标记打出来了但单步异常从不发生 → EL2 把 debug 异常拦下了。这条路堵死。
6. **自写 UEFI 对照探针**（`tools/exitprobe/probe.c`，llvm-mingw 编的 aarch64 PE）：ExitBootServices 之后直接写
   PL011。结果 `slot=4 ESR=0x96000005 ELR=0x8d4882dc FAR=0x6018` —— 数据异常、翻译错误，FAR 正是 PL011 的 FR。
   即**交接后固件给 EFI 域的那套页表里没有 MMIO 映射**（boot services 期间串口是 AuxOS 的 serial-window 模拟的，
   交接后模拟没了，页表里本来就没有）。这对 Windows 不一定成立——winload 用的是它自己的页表——但它证明了
   交接后的代码确实在执行、向量确实在工作。
- 还证伪了一条：`read_bytes`（crosvm 的宿主物理读）受宿主页缓存影响，冷热差一个数量级，不能拿来判断 guest 有没有读盘。

### 断点二分：卡点已收敛到 winload 的上下文切换之后
有了兜底向量，就有了断点：`kexec_brk_link=1 kexec_brk_link_offset=N` 在"winload 恢复点(x30)+N"处写一条 `brk #4`，
触发就说明执行到了那里。**winload 每次启动都重新重定位，绝对地址不可复用**（吃过一次亏），所以断点一律相对 x30。
配套 `kexec_entry_dump=N` 把断点处的 N 字节打到日志里，宿主侧用 objdump 反汇编。

已确认的执行路径（offset 相对 x30）：
- `+0`（x30 本身，`cmp w19,#1`）触发 → winload 从 ExitBootServices 正常返回。
- `+0x10` 的 `bl`（上层函数，姑且叫 A）进入；`+0x14` 不触发 → A 没返回。
- A 内部：子调用返回了（`+0x6c` 触发），但两条路径的汇合点 `+0x9c` 不触发 → 卡在 `bl B`（`A+0x94`）里。
- B = winload 的**上下文切换函数**（`BlpArchSwitchContext` 一类）：`msr daifset,#2` → 读 `currentel` → 按 EL 分支 →
  `msr ttbr0_el1 / ttbr1_el1 / mair_el1 / tcr_el1` + `tlbi vmalle1`，之后 `msr daifclr,#2` 再返回。
- B 的 `+0x188`（页表切换**之后**的汇合点）触发 → 切页表本身没把它打死。
- B 没有返回（上层 `+0x9c` 不触发）→ 卡在 B 的后半段：第二次 `bl`、`bl` 另一个函数、或 `msr daifclr,#2` 开中断之后。

一个重要推论：这类卡死如果是"异常发生了但向量不可达"，表现就是完全静默——
B 切换页表之后，VBAR 仍指着我们塞进去的 kexec 向量页，而那一页在**切换后的页表**里不一定有映射，
于是任何异常都会变成取指异常的死循环。真机上这个位置由 UEFI 固件自己的向量兜着。

### F8 尝试（失败，留档）
EMS 下 `ESC+8` 和 VT100 的 `ESC [ 19 ~` 都进不了高级选项菜单（ESC 被当成 Cancel，一次还误入 TAB 的 Tools 菜单）。
输入链路本身是通的。暂时搁置，优先查 VBAR。

### 下一步候选
1. **bootmgr F8 → Debugging Mode**（纯串口可脚本化，不动磁盘）：开了 KD 之后内核在 KdInitSystem 会往 COM0 写 KD 包。
   有字节 → 可以直接挂 WinDbg 拿 bugcheck；仍然零字节 → 死在 KD 初始化之前（启动块/HAL 入口级别），范围大幅缩小。
2. 对照 edk2 启动同一个 PE，dump 它的 ACPI/内存映射/交接寄存器状态，与 AuxOS 的逐项对比（最笨但最彻底）。

### 教训：不要在宿主上 debuggerd / ptrace 运行中的 crosvm（2026-12-06）
为了看 `crosvm_vcpu0` 99% 用户态在跑什么，对它的 tid 执行了 `debuggerd <tid>` 抓用户态栈，**手机立即重启**。
debuggerd 会 ptrace 目标并遍历 `/proc/<pid>/maps` 读内存做 unwind，等于把借给 Gunyah、被 GPU 传输窗口化的
客户机内存段全读一遍——和此前 `dd /proc/<pid>/map_files/...` 读帧缓冲导致重启是同一个坑。
以后只用不读内存的接口：`/proc/<tid>/{stat,status,syscall,wchan}`；simpleperf 采调用栈同样禁止。

### 重大修正：切页表之后，fallback 向量不可达，所有"断点不触发"都不是证据（2026-12-06）
给 fallback 向量加了两样东西后真相才出来：
1. 打印故障上下文的 x0/x1/x30（调用参数和调用者）；
2. `kexec_brk_skip=N`：命中断点时先模拟被替换的 `mrs x8,currentel` 再 `eret`，放过前 N 次命中。
   计数器原来写在向量页里，而控制内存是以 `VM_READ|VM_EXEC` 交出去的，写它立刻 permission fault
   （ESR 0x9600004f，FAR = 向量页+0x7e8），所以计数改放 **TPIDR_EL0**（交接前清零，EL1 的加载器不用它）。

实测结果：
- `kexec_brk_skip=0`（断在地址翻译辅助 C 的入口）→ 命中，ELR=C，**x30 = link+204496 = B+0x48**，
  x0=要翻译的地址（winload 映像内），x1=栈上的输出槽。即第一次命中来自 B 的**前半段**（切页表之前）。
- `kexec_brk_skip=1` → 第二次命中**完全没有报告**，机器照常静默卡死。

结合起来只有一个自洽解释：**winload 切到自己的页表之后，VBAR 指着的 kexec 向量页不再有映射**，
于是此后的任何异常（包括我们自己下的 brk）都变成"取向量指令又异常"的静默死循环。
推论：之前"B+0x194 不触发 → 卡在 bl C 里"这条链**作废**——切页表之后下的任何断点都不会说话，
"不触发"只说明向量死了，不说明没执行到。唯一仍然成立的事实是：**切页表之前的执行是正常的**。

真机上这不是 bug：UEFI 固件的向量在 winload 的页表里同样不可达，winload 会自己装 VBAR。
所以 brk + fallback 向量这套调试手段，**只在 winload 切页表之前有效**，到此为止。

### 顺带排除的两条路
- crosvm 的 Gunyah backend 没有寄存器接口（`get_one_reg` 返回 ENOTSUP，GH ioctl 里也没有 GET_REGS），
  所以 `--gdb` 调试 guest 不可行。
- 宿主侧 `/proc/<tid>/{stat,syscall}` 采样对判断 guest 死活没用：Gunyah 下 vCPU 线程恒 R、
  utime/stime 都不增长（WFI 不回宿主），"99% user"是 PowerDet 的记账假象。

### 下一步
切页表之后要能观测，只剩两条路：
1. 让 winload 的页表里有我们的东西（把控制内存标成 `EfiRuntimeServicesCode` 而不是现在的 `efi_bs_code`，
   赌 winload 会为 RT 区域建映射），或者在 `SetVirtualAddressMap` 回调里重装 VBAR（但目前还走不到那一步）。
2. 用 exitprobe 当实验台：它已经能在 ExitBootServices 之后跑，自己造一套页表并切过去，
   逐步逼近 winload 的动作，死在哪一步一目了然（probe 是我们的代码，可以关 MMU 再物理写 UART）。
另外先做一件便宜的事：把交接时报给 winload 的 EFI 内存映射整份打出来核对（属性、RT 标志、RAM 覆盖范围）。

### 交接时报给 winload 的 EFI 内存映射（`efi_dump_memory_map`，2026-12-06）
在 `boot-exit-backend.c` 的 prepare 里按类型汇总打印（逐条会把 console ring 冲掉）。312 个描述符：

| type | 条数 | 容量 | 属性（按位或） |
|---|---|---|---|
| 0 Reserved | 5 | 1038 MiB | WB |
| 1 LoaderCode | 108 | 111 MiB | MORE_RELIABLE\|XP\|WB |
| 2 LoaderData | 1 | 0 | XP\|WB |
| 3 BootServicesCode | 17 | 0 | MORE_RELIABLE\|WB |
| 4 BootServicesData | 139 | 299 MiB | MORE_RELIABLE\|XP\|WB |
| 5 RuntimeServicesCode | 11 | 20 MiB | RUNTIME\|MORE_RELIABLE\|XP\|WB |
| 6 RuntimeServicesData | 9 | 9 MiB | RUNTIME\|XP\|WB |
| 7 Conventional | 16 | 1589 MiB | WB |
| 9/10 ACPI | 各 1 | 0 | XP\|WB |
| 11 MMIO | 4 | 1 MiB | **XP\|UC，没有 RUNTIME** |

结论：没有致命错误——可用内存 1589 MiB 在、RT 区域带 `EFI_MEMORY_RUNTIME`、属性都是 WB。
两处和真机固件不一样，值得修但多半不是根因：
- **MMIO 描述符缺 `EFI_MEMORY_RUNTIME`**（串口 0x6000、GIC 0x10000、0x3ff70000）。
  真机固件会给运行时要用的 MMIO 打上 RUNTIME，OS 才会在 `SetVirtualAddressMap` 里给它映射。
  这也正是 exitprobe 之前撞到的"交接后 EFI 页表没有 MMIO 映射"。
- `EFI_MEMORY_MORE_RELIABLE` 撒得到处都是，真机上只在特定内存上出现。

### 网络核对的两条结论（2026-12-06）
1. **EL1 交接没问题**。高通的 Windows on ARM 笔记本（X13s/Surface/Zenbook A14）固件就是在 **EL1** 把控制权
   交给 OS，EL2 留着一个厂商 stub，Windows 之后用 HVC 请它装 Hyper-V。所以"必须在 EL2 交接"这个怀疑排除。
2. **ExitBootServices 是 `OslFwpKernelSetupPhase1` 调用的**，EBS 返回之后 winload 紧接着：
   给每个带 `EFI_MEMORY_RUNTIME` 的描述符分配内核虚拟地址 → 调 **`SetVirtualAddressMap`** →
   `OslExecuteTransition` → `OslArchTransferToKernel` 跳 ntoskrnl。
   我们已知 winload **从未调用任何运行时服务**，所以死在 "EBS 返回" 与 "SetVirtualAddressMap" 之间，
   而这一段正是"建 RT 区域的虚拟映射 + 切上下文"——和实测的"切 TTBR 之后彻底静默"完全吻合。

据此先改了一件实打实的差异：MMIO 描述符补上 `EFI_MEMORY_RUNTIME`（`physical-map.c`，之前只有 UC|XP）。
真机固件会给运行时要用的 MMIO 打这个标志，OS 才会在 `SetVirtualAddressMap` 里给它建映射。
**实测：行为不变，仍然静默**（顺带 ExitBootServices 从 785ms 降到 38ms）。保留这个改动，它本来就是对的。

### 还没做的那个关键判定
从头到尾我们只知道"没有串口输出"，从来没确认过它到底是卡死还是**内核已经在跑但不出声**。
GOP 已经指向真实 scanout（`efi_gop_scanout=0xff800000`），所以 ntoskrnl 一旦起来就会在屏幕上画东西。
宿主不能读帧缓冲（会重启手机），只能把 DroidVM 的 VM 画面切到前台后 `adb exec-out screencap`。

### 判定：确实是卡死，内核没起来（2026-12-06）
把 VM 画面切到前台看了一眼：**全黑**，只有 DroidVM 应用自己的加载圈，没有 Windows 的任何痕迹。
GOP 已经指向真实 scanout，ntoskrnl 一起来就会画启动画面——所以"内核已在跑只是不出声"被排除。

### 画屏桩（`kexec_brk_paint=<地址>`）——通道未验证，暂时不可信
想法：切页表之后向量不可达、UART 的 MMIO 也不可达，但**帧缓冲在 winload 自己的页表里一定是映射着的**
（它要画启动画面），所以把断点位置原地改写成 7 条指令——填白 scanout 然后自旋——屏幕就是输出通道。
`prepare.c` 里 `brk_paint` 非零时写这 7 条指令而不是 `brk #4`。

对照实验（桩下在 `link+0`，即 EBS 返回点，已证必定执行到）：**屏幕没有变白**。
所以通道本身有问题，而不是"没执行到"。想在交接前让 AuxOS 自己画一条红带来验证通道，
结果 `mm_phys_to_virt(0xff800000)` 在 `kexec_arm64_enter` 里取不到有效虚拟地址，AuxOS 直接 panic
（scanout 是 `mm_pinned_adopt_phys` 挂进来的外来物理内存，不在内核线性映射里）——这段已撤掉。

待查：scanout 到底要怎么写才会上屏（crosvm 是否需要 flush/刷新通知），以及 winload 的页表里
0xff800000 是否真的可写。通道没验证之前，画屏桩的"没变白"不能当证据用。

### 宿主读 guest 内存：只能读宿主自己钉过的页（2026-12-06）
VM 本来就带 `--protected-vm-pseudo-unprotected`，但这不等于"随便读"：
- `/proc/<crosvm>/mem` 读 guest RAM 是 **EIO**（页不在进程页表里）；
- `/proc/<crosvm>/map_files/<range>`（`/memfd:crosvm_guest` 主窗口，offset 0x600000，**不是**帧缓冲）
  读一页，**手机立刻重启**。guest 自己 demand-page 拿到的页，宿主强读会把宿主内核搞崩。

正确的入口是 `gunyah_host_mod/gunyah_host_share` —— `/dev/gunyah_share` 的 SHARE_BLOB/GuestAccept：
宿主先 `pin_user_pages_fast(FOLL_LONGTERM)` 钉住**自己的**页，再 share 成 RM memparcel 让 guest accept。
这样宿主侧始终有正常映射，读它是安全的。想要一条共享观测通道就得走这条路，而不是去读 guest 的 RAM。

### UART 桩（`kexec_brk_uart=<addr>`）
比画屏靠谱：断点位置原地改写成 7 条指令——往 PL011 连写 16 个 'Z' 然后自旋——输出直接进 console log。
UART 这条路是验证过的（fallback 向量就是这么出字的）。先用 `kexec_brk_link_offset=0`（EBS 返回点，
必定执行到）做对照，再往切页表之后挪。代码已编好推上去了，**还没跑成**：手机重启后 droidvmd 没自动起来。

### 根因级缺口：AuxOS 认不出 PL011 控制台，串口 MMIO 从未恒等映射（2026-12-06）
UART 桩（`kexec_brk_uart=0x6000`）下在 `link+0`（EBS 返回点，必定执行到），结果不是输出 'Z'，而是故障：
```
ESR 0x96000045  EC=0x25 Data Abort, WnR=1, DFSC=0x05 Translation fault level 1
ELR 0x8c73fd04  桩的 str w1,[x0]      FAR 0x6000      x0=0x6000 x1=0x5a x30=link
```
**切页表之前，MMIO 0x6000 在 winload 当时的页表里就已经没有映射。**
（fallback 向量之所以能出字，是因为它写 UART 前先 `bic sctlr,#1` 关掉了 MMU，走的是物理访问。）

顺着查下去，日志里一直有一行被忽略的警告：
```
WARN: acpi_dt_context_create: the tree names no serial console
```
crosvm 的 DTB **有** `stdout-path = "/pl011@6000"`，是 AuxOS 认不出来：
`acpi_dt_find_console()` 遍历所有驱动的 `dt_console` 回调，而**全树只有 `msm-geni-acpi.c` 实现了它**
（只认 `qcom,geni-uart` / `qcom,geni-debug-uart`），**PL011 没有任何 ACPI/DT 支持**。

于是一条链全断：
1. `has_console=false` → SPCR/DBG2 里没有真串口，DSDT 里没有 UART 设备；
2. `efi_native_serial_create()` 拿不到控制台地址 → 不调 `efi_arm64_cpu_map_device_locked()`
   → **EFI domain 页表里没有串口 MMIO 的恒等映射**；
3. `native-serial.c` 开头写得很清楚："firmware context maps the registers identity as Device memory,
   and a loader such as Windows EMS drives the hardware itself" —— 这条设计路径在 crosvm 上从来没生效过。
4. 所以 winload 的 EMS 从第一个字节起就写不出来，而且任何 MMIO 访问都会 translation fault。

**下一步：给 PL011 补一套 `driver_acpi_ops`**（照 `msm-geni-acpi.c` 的形状写 `pl01x-acpi.c`）：
`dt_console` 认 `arm,pl011`，`dt_describe` 出 `_HID "ARMH0011"` 的 DSDT 设备，
`dt_end` 记 DBG2/SPCR 的 subtype 3（ARM PL011）。这同时解决 EMS 输出、SPCR/DBG2 正确性和 MMIO 映射。

### 突破：winload 已经完整跑完并跳进 ntoskrnl（2026-12-06 深夜）
一连串修正，按发现顺序：

1. **`efi create --execution el0` 是错的模式**。el0 下固件的 MMIO 是"陷入 AuxOS 再模拟"，
   交接后 AuxOS 不在了，winload 碰串口就 translation fault（UART 桩实测 ESR 0x96000045, FAR 0x6000）。
   计划里本来写的就是 **`--execution native`**（固件在 CPU0 的真 EL1 上跑），它会走 `efi_native_serial_create()`
   把 SPCR 串口**恒等映射成 Device 内存**。native 要求第二个 CPU 在线 → `maxcpus=2`。
   `auxvm.py winboot -x native`。附带：EBS 从 45 s 提前到 20 s。（`maxcpus=2` 偶尔 AuxOS 自己 init 崩，重跑即可。）
   "the tree names no serial console" 只是 DT-only 的 ACPI provider 的警告；PL011 的 SPCR/DBG2 走的是
   `drivers/base/acpi/pl01x.c` 的 describe 路径，本来就有，不是缺口。
2. **UART 桩 + 先关 MMU**：`kexec_brk_uart=0x6000` 把断点处原地改写成"关 SCTLR.M → 写 16 个 Z → 自旋"。
   winload 的代码一直跑在恒等地址，关 MMU 后 PC 仍有效，所以**切页表之后也能出字**。
   用它证实：之前"卡在第二次 `at s1e1r`"完全是向量不可达造成的假象，那里照常返回。
3. **真正的卡点之一是我自己留的诊断**：`kernel/uefi/retained/image/dispatch.c` 开头的 `brk #2`
   （"Remove when done"）。winload 第一个运行时调用就是 `SetVirtualAddressMap`，进去就是 brk，
   切页表后向量不可达 → 静默死循环。**已删除**，SVAM 随即返回。
4. **SVAM 返回错误**：给 MMIO 描述符补 `EFI_MEMORY_RUNTIME` 之后，retained runtime 的 `prepare_map()`
   找不到这些描述符（不在 retained 快照里）就返回 `EFI_NOT_FOUND`。winload 容忍了这个错误继续走，
   但已改为：快照里没有的 RUNTIME 描述符若是 `efi_mmio`/`efi_mmio_port_space` 就跳过（固件不拥有、也无需搬）。
5. **无损追踪 `kexec_trace=CAVE,SITE,...`**（相对 link 的偏移）：每个 SITE 改成 `b cave_i`，cave 在 winload
   `.text` 末尾的 0 填充（RVA 0x2e6ed0，正好放 8 个探针），探针打一个字母（同样先关 MMU）、重放被替换的
   指令、跳回。一次运行看到整条路径，不再一次一个点二分。SITE 不能是 PC 相对指令。
6. **winload.efi 已取出并在 IDA 里**：在手机上跑静态编译的 arm64 版 `vdrange`（`~/winf2fs` 的 vdcat 改成按范围输出），
   只读 bootdisk.img 里的 pe.vhdx 第 3 分区，`gzip` 流过 `adb exec-out`，本地 `ntfscat` 拿到 winload.efi /
   ntoskrnl.exe（`tmp/winpe/`）。版本 10.0.28000.1450；**winload 的 PDB 公共符号服务器没有（404）**，ntkrnlmp.pdb 有。
   EBS 返回点 link = RVA 0x1acf8。

winload 的 EBS 之后流程（RVA，`start`=0x5fc0 是过渡函数）：
`sub_18001A6C0(1)`（EBS 阶段：EBS → 切回应用上下文 → `BlBdStart` → 把 RT 指针换成虚拟地址 →
SVAM @0x1b384 → 若失败走描述符清理）→ phase 2 → `BlArchKernelSetup` → `sub_180030388` → `sub_18002BF68(2)` →
`sub_180030448` → `sub_18002D960(3)`/`(4)` → … → `BlBdStop` → **`sub_1800014D0(LoaderBlock, KernelEntry)` @0x69b4
= OslArchTransferToKernel**（先 `sub_180025E98` 再跳内核入口）。

最新一次追踪（native、无 brk）：**`REABCDEFGH`，最后一个探针在 OslArchTransferToKernel 的辅助函数里**。
也就是说 winload 已经把控制权交给 ntoskrnl。之后串口没有任何输出，VM 仍在运行。
下一步：看屏幕（内核起来会画启动画面），并把追踪手段延伸到 ntoskrnl（有公共 PDB；但内核跑在高地址，
关 MMU 的桩不能用，要另想输出通道）。

## 2026-12-06 WinPE 已完整开机（黑屏只是显示没接上）

- **核心入口探针**：`efi_kernel_probe=<PE 时间戳>,<RVA>[r|p][,...]`（`boot-exit-backend.c`）。EBS prepare 时在
  LoaderCode/LoaderData 里按页找 `MZ`+时间戳相符的映像（winload 已放好的 ntoskrnl，物理 0xfcba6000 附近），
  把 RVA 改写成 PSCI `SYSTEM_OFF`（`r` 后缀=`SYSTEM_RESET`，`p` 后缀=报告桩：用 PSCI CPU_ON 唤醒 CPU1–3，
  副核 MMU 关着从物理地址跑，把 x0–x2 以 `K<n>=<hex>` 打到 PL011 0x6000，然后关机；源码 docs/kernel-probe-report.S）。
  信号看 crosvm stderr 的 `vcpu requested shutdown/reset`，不依赖页表、不读客户机内存。
- ntoskrnl 10.0.28000（时间戳 0xca5a71a4），KiSystemStartup RVA 0xb04000，KeBugCheckEx 0x259d50（只是 `mov x5,#0; b KeBugCheck2`），
  KeBugCheck2 0x259030，Phase1Initialization 0x6cedf0。ntkrnlmp.pdb 从 msdl 下载在 tmp/winpe/。
- 结果：KiSystemStartup 命中（确认进核心）。一次 KeBugCheckEx=OFF/Phase1=RESET 的运行得到 shutdown（疑似偶发藍屏，未复现）；
  随后 KeBugCheck2 报告桩的运行**没有藍屏**，VM 一直 RUNNING。
- **关键**：PL011 上原来一直有 Windows 的输出——EMS/SAC（`Computer is booting, SAC started and initialized.`、`SAC>`），
  以及 winf2fs Windows 驱动 `boot/vd/disk.c` 的 `f2fsvd: loaded ... /vhd/pe.vhdx: ok ... disk started` 和每 2 秒的 io 统计。
  SAC `t` 显示 smss/csrss/wininit/winlogon/services/lsass/winpeshl/**dwm**/WinPE Shell/explorer/cmd 全在跑，开机 2 分钟，
  页面文件 X:\pagefile.sys。**WinPE 已完整开机到桌面**，之前的"黑屏挂起"实际只是画面没输出。
- SAC 交互：`auxvm.write('...\r')` 写 sbsa1、`console_log()` 读；中文 WinPE，`i` 报无 IP。
- 下一步：显示。bootmgr 菜单当初也没出现，说明 GOP(0xff800000 simplefb) 画面通路从一开始就没被看到；
  用 SAC `cmd` 通道查显示设备/BasicDisplay，并核对 crosvm simplefb 的呈现路径。

## 2026-12-06 HAL 0x5C 藍屏根因：MAT 在 EBS 時重配（已修）

- 現象：部分開機交接後無任何 Windows 輸出、crosvm 完全靜止。KeBugCheck2 回報樁：**0x5C HAL_INITIALIZATION_FAILED (0x5000, 0xC0000001)**，
  來自 `HalpEfiInitialization`（RVA 0xba6800 起）：`EfiMissedMappingsCount!=0` 或 SVAM 失敗。
  在 0xba691c 用 `j` 探針（`RVAjTARGET:A.B.C`，搬暫存器後跳到 8 對齊的回報樁）讀出 **SVAM 狀態 0xC0000225 (EFI_NOT_FOUND)、missed=2**。
  （回報樁本身放在 4 對齊的位置會失效：樁內 8 位元組常量錯位。）
- winload（sub_18001A6C0 case 1）：EBS 前先建好 runtime VA 映射（a2+304），EBS 時拿最終 GetMemoryMap 逐條比對 phys+pages，對不上就 missed++；
  SVAM 傳的是早先那份映射。AuxOS `prepare_map` 遇到快照中沒有的條目回 EFI_NOT_FOUND。
- `efi_trace_runtime_map`（physical-map.c，新 cmdline）顯示 winload 期間一塊 2 頁 RS data 被釋放、換成 3 頁新塊。
  元兇：`configuration.c` `memory_attributes_locked()` 以**整份映射描述子數**決定 MAT 容量，winload 載入映像後描述子 >~204 條，
  EBS 前 refresh 就重配 MAT。是否觸發取決於碎片程度，所以看起來偶發／和 crosvm 版本相關。
- 修正：先快照到 malloc 暫存，MAT 只按 runtime code/data 條目數（+32 餘量）配置，只拷 runtime 條目。修後整個開機 runtime 區域零變動，WinPE 正常開機。

## 2026-12-06 開機選單直接列出 VHDX 裡的 Windows（補丁 0008、0009）

- AuxOS 開機選單（desktop-session `--bootmenu` → bootmenu `--startup`，項目由 bootmgrd 提供）本來就有 UEFI 後端：
  掃 FAT 分割區上的 `/EFI/Microsoft/Boot/bootmgfw.efi`，執行時 bootmgrd 自建 native Runtime（reserve order 12，
  跟 winboot 的 `efi create --pages 4096 --execution native` 相同）。缺的只是 VHDX 的 ESP 在開機時不存在。
- `vhdmap --scan[=DIR] [--depth N]`：列 `/dev` 區塊裝置（跳過 dm-*），讀區塊 0 做 `f2fs_probe()`（0x400 處 magic）
  再 `f2fs_mount()` 驗證，從 DIR（預設 `/`）往下 N 層（預設 2）找 `*.vhdx` 逐一映射；讀不了的目錄略過。
  不用 GPT 類型判定：f2fs 沒有專屬 GUID（bootdisk.img 的 f2fs 分割區是 Microsoft Basic Data，手機 userdata 是廠商 GUID）。
  esysmgr 單次服務 `vhdmap.yaml` 在 bootmgrd 之前跑。
- 選單項目原本顯示 `dm-02 /EFI/Microsoft/Boot/bootmgfw.efi`；vhdmap 把來源寫在 `/run/vhdmap/dm-N`，
  bootmenu 掃到 dm 盤上的分割區就改顯示 `vda2 /vhd/pe.vhdx`。實測 `bootmenu --list`：
  `UEFI  windows:dm-02  Windows Boot Manager  vda2 /vhd/pe.vhdx`。
- 不設預選：選單預設仍是 AuxiliaryOS、倒數 10 秒。
- 注意：AuxOS 自己的 window-manager/desktop-shell 在 crosvm 上會反覆崩潰（12-05 未打補丁時就有），
  所以從 App 直接開 VM 看到的常是空桌面；選單只在開機時出現一次。
