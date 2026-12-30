# BBK A2/X2 持久 Data 卷与启动时间实机结果（2026-12-12 夜）

设备：EEBBK A2/X2（UMS512/T610，1 GiB DRAM），iPadOS 17.7.11（21H461）。
镜像：`fix/trace-off-bf5`，内核含 `native_ufs_store_*`、tmpfs 抑制与 watchdogd 禁用。

## 结论速览

| 项 | 基线（m915） | 现在（m953/m954） | 证据 |
|---|---|---|---|
| `/private/var` | 256 MiB tmpfs 覆盖 | **真实 APFS Data 卷 `/dev/disk3s2`** | `on /private/var (apfs, local, journaled, noatime)`；无 `tmpfs on /private/var` |
| tmpfs 覆盖 | 每次启动 150 s 重建 2.2 万文件 | **内核抑制该次 tmpfs 挂载** | `bbk data: suppressing volatile tmpfs on /private/var` |
| 用户会话 | 每次 `diskLoadUserSessions failed` | **跨重启 `LOADED USER SESSIONS`** | m951 首次启动、m954 重启均加载；`diskSaveUserSessions Success` |
| 首帧 | +310 s | **+141 s**（m954），+120 s（m951） | `analyzer report.py` |
| SystemOS cache | — | **重启 `bbk cache: done err=0 cacheauth=1`** | m954 第 1974 行 |
| watchdogd | 退出触发 panic | **disabled.plist 禁用，无 panic** | `disabled.plist write=0 len=382` |
| 块写 | 51/51 IOError | **0 失败** | 既有 `NativeSdhciBlock` 写路径修复 |

## 关键实现

1. **真实 Data 卷**：`native_owner_data_prepare()` 先按 UUID
   `491012DB-64E6-4248-8439-54D3B749D5EF` 找到 eMMC 上的 APFS Data 卷
   `disk3s2`，直接 `mount("apfs", "/private/var", ...)`，不再用 RAM seed 做
   union 下层（RAM 下层会让 iOS `mount` 打印 `encountered ramdisk`）。
2. **tmpfs 抑制**：`bbk-a2-no-data-tmpfs.patch` 在 `__mac_mount()` 里对
   `fstype=tmpfs` 且 `path=/private/var` 的挂载返回成功但不覆盖，于是
   `mount-phase-2` 的 `/.b/8` 暂存内容最终写进 APFS Data 卷而不是内存盘。
   开关：`bbk-no-data-tmpfs=1`。
3. **watchdogd 禁用**：`bbk-a2-late-data-remount.patch` 写入的
   `disabled.plist` 增加 `com.apple.watchdogd`，避免 watchdogd 退出触发
   `watchdogd[...] exited` 内核 panic。m943 内核用等长/更短的 plist 字符串
   做二进制替换验证过，源码补丁已同步。
4. **AKS**：`A2KeyStoreState` 不再要求 RAM seed，`bbk-aks-state=1` 即发布
   `persistent-software-wrap` 软件 AKS；keychain 状态随真实 Data 卷保留。
5. **官方 RamBlock 持久化**：`NativeSdhciBlock` 实现了
   `native_ufs_store_mode/open/read/write/write_cached/sync/gpt_check`，
   RamBlock 的 8 GiB 稀疏 seed 能打开 8 GiB 窗口（
   `bbk data: persist mode=2 window lba=0x1adefba blocks=2097217`），
   并在 `data-reset=1` 时初始化 `SHNGDATA` 头。实测该路径在本 OS 上
   `usermanagerd` 仍按 boot container 的 `disk5s2` 找 UserVolume，
   RamBlock 的独立磁盘会得到 `UMD FAILED DISKNODE`，因此**本机型最终
   采用真实 APFS Data 卷 + tmpfs 抑制**；RamBlock 窗口保留为可选后端。

## 复现配方（当前可用）

- Payload：无 Data seed / 无 `initrd`，ADT 不含 `RAMDisk`（`XAMDisk`），
  内核为 m943 + watchdogd 禁用。
- 启动参数：`bbk-no-data-tmpfs=1 -apfs_shared_datavolume bbk-wcn-fast-clock=1
  bbk-dsi-flush=1 bbk-vsync-freerun=1 ... bbk-aks-state=1`。
- 串口验收：
  - `bbk data: uuid=491012DB-... device=/dev/disk5s2`
  - `bbk data: suppressing volatile tmpfs on /private/var`
  - `UMD_INIT: LOADED USER SESSIONS`
  - `bbk cache: done err=0 cacheauth=1`
  - `M151 display: cpu frame=1 ...`

## 残余

- `mount: encountered ramdisk` 仍由 payload 的 RAMDisk 属性触发；已用
  无 seed payload 消除，tmpfs 最终挂载由内核抑制兜底。
- `diskLoadUserSessions` 的 APNSID 行仍打印 `18446744073709551615`（无
  Apple 推送 ID），不影响会话加载。
- 交互流畅度需用户目视确认；帧间隔 8–9 ms，偶发 eMMC 200 ms 级读延迟
  仍是 ③ 的剩余项。
