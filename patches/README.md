# AuxiliaryOS 補丁

基底：AuxiliaryOS `0600aa64b`（tests: stabilize bluetooth desktop fixture）。
按編號順序套用；三組按依賴關係排列，可以只套前一組或前兩組（兩種組合都已單獨編譯驗證）。

```
cd AuxiliaryOS
git am ../patches/generic/*.patch                 # 通用
git am ../patches/crosvm/*.patch                  # 再加 crosvm/虛擬化專屬
git am ../patches/debug/*.patch                   # 再加除錯工具（可選）
```

本地分支 `kexec-win-split` 就是三組補丁依序提交的結果；工作樹目前等於它的頂端。

## generic/（0001–0009）：任何平台都需要（真機 kexec 也適用）

| # | 內容 | 為什麼 |
|---|------|--------|
| 0001 | Memory Attributes Table 按 Runtime 條目數配置 | 原本按整份映射配置，描述子超過約 204 條時，會在 EBS 前重配這塊 RS data。winload 的 runtime 映射因此失配，結果是 missed=2、SVAM 回 EFI_NOT_FOUND、HAL 藍屏 0x5C/0x5000 |
| 0002 | SetVirtualAddressMap 略過不屬於韌體的 MMIO | OS 自己要保留的 MMIO 帶有 RUNTIME 屬性，但不在保留快照裡，不應讓整份映射失敗 |
| 0003 | MMIO 描述子帶 EFI_MEMORY_RUNTIME | Windows 只會映射標成 RUNTIME 的 MMIO；不標的話，console（EMS）和 GIC 在 winload 切換頁表後就消失了 |
| 0004 | ACPI DBG2 | Windows 必須有除錯埠表，沒有就找不到 KD transport |
| 0005 | VBAR 預設指向交接頁向量 | 載入器沒設 VBAR 時，原本會跳進已丟棄的 host 向量 |
| 0006 | dm 分割區掃描 + 控制節點 + `vhdmap` | 把 f2fs 上的 VHDX 映射成區塊裝置，ESP/NTFS 才會出現（復用 winf2fs bootdisk.c） |
| 0007 | qcom-smp 只在 CONFIG_QCOM_SOC 時編譯 | 非 Qualcomm 的設定才能連結 |
| 0008 | `vhdmap --scan` + 開機服務 `vhdmap.yaml` | 開機時在每個 f2fs 分割區（superblock 驗證 + 完整掛載）找 `*.vhdx`，從 `/` 往下 2 層（`--depth` 可調），映射成 dm 盤；在 bootmgrd 之前跑，所以開機選單第一次掃描就有 VHDX 裡 ESP 上的 Windows Boot Manager |
| 0009 | 開機選單以映像來源命名 | VHDX 裡的項目原本顯示 `dm-02 /EFI/...`；改為 vhdmap 記在 `/run/vhdmap/` 的來源，例如 `vda2 /vhd/pe.vhdx` |

## crosvm/（0010–0014）：虛擬化/crosvm 專屬（真機 Qualcomm 用不到）

| # | 內容 | 為什麼 |
|---|------|--------|
| 0010 | PL011 邊沿中斷 | crosvm 把 PL011 接成上升沿 SPI |
| 0011 | ECAM 只要求頁對齊 | crosvm arm64 的 ECAM 在 0x10000 |
| 0012 | PL011 串口窗口模擬 | 原本只模擬 Qualcomm GENI；crosvm/QEMU 的 console 是 PL011（Windows EMS 直接驅動它） |
| 0013 | `efi_nt_errata=0` | 用來跳過 Qualcomm 核心勘誤；VM 不需要這些勘誤，不過目前預設仍是開 |
| 0014 | `efi_gop_scanout=` + `mm_pinned_adopt_phys` | GOP 直接畫進 crosvm `--simplefb` 的宿主 scanout，交接後畫面才看得到 |

## debug/（0015–0016）：除錯工具，不進上游

| # | 內容 |
|---|------|
| 0015 | kexec/arm64：回報型 fallback 向量（`kexec_vector_uart=`、單步 `kexec_entry_step=`）、入口 dump、`kexec_brk_*` 斷點/UART/塗色樁、code cave 無損 UART 追蹤 `kexec_trace=` |
| 0016 | UEFI：`efi_dump_memory_map`、`efi_trace_runtime_map`、`efi_kernel_probe=`（PSCI OFF/RESET 樁、CPU_ON 回報樁、`j` 跳轉）、各種交接日誌 |

用法和實測記錄見 `docs/progress.md`。

## 不在這裡的相關改動（其他 repo）

- crosvm `devices/src/pci/msix.rs`：重新啟用 MSI-X 時按向量表重建路由（kexec 後的觸控）。未提交，待驗證。
- [winf2fs](https://github.com/lateautumn233/winf2fs) `boot/vd/disk.c`：失敗的 SRB 附在 io 統計裡印出（504d485）；
  不支援的探測另計 `unsupported`（0f80374）。已推送。
