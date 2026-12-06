# kexec-win

用 [AuxiliaryOS](https://github.com/BigfootACA/AuxiliaryOS) 當 kexec 系統，從 f2fs 分割區裡的 VHDX 開機 Windows（WinPE）。
AuxOS 自帶 UEFI 執行環境，ExitBootServices 被實作成 kexec continuation：先跑 Windows Boot Manager，
等 winload 退出 Boot Services 時，再把機器交給 Windows。

目前的測試環境是 DroidVM（手機上的 Gunyah + crosvm）裡的 arm64 虛擬機，WinPE 能開到桌面。

開機後 AuxOS 會自動映射 f2fs 分割區上的 VHDX；開機選單會列出其中的「Windows Boot Manager」，
並註明它來自哪個 VHDX（例如 `vda2 /vhd/pe.vhdx`）。選它時 bootmgrd 會在 native EFI Runtime 裡執行 Windows Boot Manager，
做法和 `tools/auxvm.py winboot` 的手動流程相同（從選單點選這一步尚未實測；手動流程已驗證可開到 WinPE 桌面）。

## 目錄

| 路徑 | 內容 |
|------|------|
| `AuxiliaryOS/` | 上游子模組，固定在 `0600aa64b` |
| `patches/` | 對 AuxOS 的改動，分 `generic/`（通用）、`crosvm/`（虛擬化專屬）、`debug/`（除錯工具）三組，見 [patches/README.md](patches/README.md) |
| `configs/crosvm-virt_defconfig` | 給 crosvm 虛擬機用的 AuxOS 設定 |
| `tools/build-auxos.sh` | 用上面的設定建置 AuxOS |
| `tools/auxvm.py` | 透過 DroidVM 的 daemon 操作測試 VM（建立、設定命令列、啟動、走一次 winboot 流程、看串口） |
| `tools/exitprobe/` | 小型 UEFI 程式：模仿載入器退出 Boot Services 後直接寫 PL011，用來區分「交接壞了」和「Windows 自己停了」 |
| `docs/plan.md` | 方案 |
| `docs/progress.md` | 實施記錄：每個問題的現象、定位方法和根因 |
| `docs/kernel-probe-report.S` | `efi_kernel_probe` 回報樁的組語原始碼 |

## 建置

```
git clone --recurse-submodules https://github.com/lateautumn233/kexec-win
cd kexec-win/AuxiliaryOS
git am ../patches/generic/*.patch ../patches/crosvm/*.patch   # 需要除錯工具時再加 ../patches/debug/*.patch
cd ..
tools/build-auxos.sh            # 產物：AuxiliaryOS/build-crosvm/{kernel.kern,initramfs.cpio}
```

`tools/auxvm.py` 依賴 [winf2fs](https://github.com/lateautumn233/winf2fs) 的 `tools/bootvm.py`（DroidVM daemon IPC），
預設路徑是 `~/winf2fs`。

## 幾個關鍵結論

- winload 的 runtime 映射是在 EBS **之前**建好的。EBS 時韌體只要動了任何一塊 RuntimeServices 記憶體，
  SetVirtualAddressMap 就會失敗，HAL 隨即藍屏 0x5C/0x5000。補丁 0001 修的就是這個：AuxOS 的
  Memory Attributes Table 原本會在 EBS 前重配。
- MMIO 必須標 `EFI_MEMORY_RUNTIME`，Windows 才會保留 console 和 GIC 的映射（補丁 0003）。
- 交接後一片黑，不代表系統卡住：Windows 的 EMS/SAC 會一直在 PL011 上輸出，先看串口再下判斷。
