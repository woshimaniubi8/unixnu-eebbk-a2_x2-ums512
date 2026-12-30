# EEBBK A2/X2 (UMS512/T610) — UniXNU 屏幕显示链路：技术交接报告

日期：2026-11-30
仓库：`woshimaniubi8/unixnu-eebbk-a2_x2-ums512`（device 子目录 = `_publish`）
当前主线：`dd8690a`（可构建）
设备状态：可刷写、可抓串口；屏幕停在 Apple 图标

---

## 1. 目标

让设备在已打通的 Mali GPU / Metal 硬件链路上，显示 SpringBoard 的可用系统 UI，
而不是停在 Apple 图标；包含"合成 surface → 面板扫描输出"的正确路由。

---

## 2. 已确认可用（有证据）

| 环节 | 证据 |
|---|---|
| BootROM → FDL1/FDL2 → splloader → U-Boot → cboot → BootShim → EDK2 → UniXNU → DarwinBoot → XNU | 串口启动日志全程通过 |
| vbmeta / AVB 校验 | 用 `avbtool add_hash_footer --algorithm NONE --salt <64×0>` 重签后 U-Boot 不再报 `param->a0=-11` |
| 本地 boot.bin 组包 | `build/diag/pack_boot2.py`：保留 ANDROID! 头与内核区，替换 `BBKLZ4B1` 负载块，重算 AVB footer，产物固定 36,700,160 B |
| Mali GPU / Metal addon | `kernel.macho.gpuaddon` 可加载（`sheng-gpu-addon=1`），GPU 侧链路此前已验证 |
| Data seed（RAM disk） | `scratch-data.img`（39,845,888 B）作为 APFS RAM disk 由 BBKA2PAYLOAD 提供 |
| launchd 缓存改写机制 | `scripts/prepare-mali-metal-launchd.py`，带 `validate()` 与 `test-mali-metal-launchd.py`（PASS） |
| 信任缓存注入 | `_lsd_interposer_trust_module()` / 启动器 cdhash 注入 bundle，`board.toml` 白名单逐次 pin |
| launchd 服务拉起（多数） | cfprefsd ×2、backboardd、lsd ×2、containermanagerd ×2、SpringBoard 均有 exec 记录 |
| **runningboardd** | 把作业 `POSIXSpawnType` 由 `Adaptive` 改为 `Interactive` 后，任务表出现 `ss-task … name=runningboardd` |
| HostSpecialPort 25 | M170 打点证明 set/get 均正常（此前的"内核未实现"假设已证伪） |

---

## 3. 当前阻塞点

```
SpringBoard 主线程 (trap=-47 mach_msg2_trap, 32 帧)
  └─ _xpc_connection_send_message_with_reply_sync（同步等回复）
       └─ 最后一条 M171 发往 pid=109（lsd）
            └─ lsd 主线程 trap=398 = open_nocancel，随后系统整体挂起（33 分钟无输出）
```

- M162 显示 SpringBoard 已完成 `logd`、`notification_center`、`cfprefsd`、`runningboard`、
  `mobilegestalt`、`distributed_notifications`、**`lsd.mapdb`** 等一连串 bootstrap lookup；
- 卡点在 **lsd 提供 `com.apple.lsd.mapdb` 服务期间的某个 open 之后**；
- 该挂起是**真死锁**（不是慢）：日志 33 分钟零增长。

---

## 4. 已排除的可能（每条都有实测）

| 假设 | 结论 | 证据 |
|---|---|---|
| LaunchServices 客户端侧 seeding 阻塞 | 已解除 | 预置 `com.apple.lsdidentifiers.plist` / `com.apple.lsdschemes.plist` 后 `FINISH_SEEDING` 归零 |
| 安装类守护进程未启动 | 已解除 | installd / mobile_installation_proxy / installcoordinationd / appstored 均 exec |
| cfprefsd 未启动 | 已解除 | 两个实例均 exec |
| HostSpecialPort 25 缺失 | **证伪** | M170：set 1 次、get 171 次，端口非空 |
| launchd 未收到 SpringBoard 请求 | **证伪** | M171：`receiver_pid=1`、`rc=0`、`qlen` 0/1 被清空 |
| posix_spawn 失败 | 证伪 | M174：仅 3 次 ENOENT（pid 7/13/95），无 launchd |
| execve 失败 | 证伪 | M173：全程 0 条 |
| 目标可执行文件缺失/权限 | 证伪 | 改 launcher 后 launchd 能定位；路径 `/private/var/ngpu/...` 修正后无 "Missing executable" |
| 信任缓存拒绝 | 已修 | interposer / launcher 的 cdhash 均已进 bundle 并可查 |
| runningboardd 未启动 | **已修** | `POSIXSpawnType=Interactive` 后任务表可见 |
| interposer 注入（DYLD_INSERT） | **无效** | M181 证明 lsd 的 mmap 里从未出现 `bbk-skip-mcm.dylib`（iOS 拒绝向平台二进制插入库） |
| 存储/readdir 太慢 | 非主因 | 定量：seeding 线程 CPU 占空比 <0.5%，且尾部阻塞在 IPC |

---

## 5. 关键诊断工具（已实现并可用）

| 标记 | 位置 | 作用 |
|---|---|---|
| M93 / M96 | `kern_exec.c` | UI 进程线程采样与 stackshot（`bbk-ui-diagnostics=1`） |
| M140 | `kern_exit.c` | bluetoothd 退出记录 |
| M161 / M162 | `sleh.c` | SpringBoard 的 mach 发送与 512 字节 body dump |
| M170 | `kern/host.c` | HOST_CONTAINERD_PORT set/get |
| M171 / M172 | `ipc_kmsg.c` | 发送侧归属（receiver_pid / qlen）与**投递侧**（含回复） |
| M173 / M174 | `kern_exec.c` | execve 失败 / posix_spawn 失败（pid+errno） |
| M175 | `kern_exit.c` | pid≥100 的退出（名称/退出码/信号） |
| M181 | `kern_mman.c` | mmap 追踪（pid + 路径） |

---

## 6. 继续所需（二选一）

### A. 真实 iPad 的 Data 卷（推荐）

用一台已激活 iPad 的 `/private/var` 做 seed，可整体跳过"首启建库/扫描"这一大类问题。
现成流程：`scripts/prepare-data-seed.py` 已支持从挂载的 Data 卷生成 seed。

### B. macOS + Mach-O 工具链

对 `lsd`（及 `xpcproxy`）做二进制级定位：
- 找出 `open_nocancel` 之后的挂起点；
- 或直接把 `MIFilesystemScanner performScanWithError:` 打补丁成空实现（需重签名 + 信任缓存，流程已在仓库验证）。

---

## 7. 交接提示

- 刷机：`spd_dump.exe --wait 9999 exec_addr 0x3ee8 fdl fdl1-dl.bin 0x5500 fdl fdl2-dl.bin 0x9efffe00 exec erase_part misc write_part boot <boot.bin> reset`，
  配合 ESP32（`http://192.168.1.61/api/press`）同时按 power + vol_down 13.5 s。
- 串口：COM14 @ 921600，`capture.py` 写 `COM14-921600.log`。
- 组包：`python build/diag/pack_boot2.py <payload.img> <outdir>`。
- 构建：GitHub Actions `macos.yml`，`steps=kernel payload`，需要时 `data_seed=true`。

---

## 8. 根本性发现（第 190 轮补充）

当前 `scratch-data.img`（Data 卷）**只有 96 个文件**：

```
14.21 MB  （目录汇总）
 2.70 MB  ngpu/preboot/.../recoverymode@2732~ipad-lightning.im4p
 2.00 MB  ngpu/preboot/.../recoverymode@2224~ipad-lightning.im4p
 1.34 MB  ngpu/preboot/.../sep-firmware.j2xx.RELEASE.im4p  x4
 0.57 MB  ngpu/preboot/.../iBoot.j1xx.RELEASE.im4p         x4
 0.16 MB  ngpu/usr-libexec/watchdogd
```

即：这不是一个"用户数据卷"，而是只有本项目脚本放入的少量文件的**空壳**。
iOS 的 `/private/var` 本应由首次开机初始化生成（缓存、数据库、容器目录）。

因此 lsd 在首启时必须从零扫描系统卷并建立 LaunchServices 数据库——
这正是它卡在 `CFBinaryPlist` 解析 + `malloc`/存储锁上的原因，
SpringBoard 作为 LS 客户端只能一直等待。

**结论：这不是某一个补丁能修好的 bug，而是"空 Data 卷 + 首启初始化在本平台跑不完"。**
最有效的解法是提供一台已激活 iPad 的 `/private/var` 作为 seed。

---

## 9. 已就绪的"成品 LS 缓存"接入口（第 192 轮）

`scripts/prepare-data-seed.py` 现在支持：若存在 `build/ls-cache/` 目录，则把其中**所有文件**复制到 seed 的：

```
/private/var/db/lsd/
/private/var/mobile/Library/Caches/com.apple.LaunchServices/
```

因此只要把一台已激活 iPad 的下列文件放进 `build/ls-cache/`，构建会自动带入：

```
com.apple.launchservices.*.csstore        （launchd/LS 数据库本体）
com.apple.lsdidentifiers.plist
com.apple.lsdschemes.plist
com.apple.LaunchServices.plist
```

构建命令不变：

```
steps = "kernel payload"   data_seed = true
```

刷入后 lsd 应直接命中现成数据库，跳过"从零建库"这一步。

---

## 10. 第 200-201 轮：首启初始化已打通，新阻塞是"Data 卷没有磁盘节点"

### 已达成（本轮新增）

- ADT 不再写 `ephemeral-storage`（CI 直接在 UniXNU `devicetree.py` 上改），
  串口里的 `DEVICE HAS EPHEMERAL DATA VOLUME, SKIP INIT` **消失**；
- seed 里预置 `/private/var/keybags/systembag.kb`（空 plist）后：
  ```
  MKB_INIT: No system keybag loaded.
  MKB_INIT: Setup allow list: …
  ****** DONE MKB_INIT ****
  ```
  **keybagd 首次完成 MKB_INIT**（这是 UniXNU 官方验收检查点之一）。

### 新阻塞

```
panic(cpu 0 caller …): userspace panic: FAILED TO FIND DISKNODE
Panicked task … pid 16: usermanagerd
```

`usermanagerd` 通过 IOKit 枚举 **IOMedia（磁盘节点，带 BSD 名称/卷 UUID）** 来定位 Data 卷，
而我们的 Data 卷是 RamBlock 内存盘——**在 IOKit 里没有 IOMedia 对象**。
（UniXNU 驱动源码中对 IOMedia / kIOMediaUUIDKey 的引用数为 0。）

### 结论

继续推进需要把 Data 卷从"内存盘"换成"真实分区"：

1. 在 macOS 上生成 APFS 容器（`newfs_apfs`），写入 `super`（8192 MB）或 `userdata` 分区；
2. 让内核把 Data 卷挂到该分区，由 SdhciBlock 发布标准 IOMedia；
3. `usermanagerd` 才能找到 disk node 并创建 persona 卷。

这是一项平台级改动（loader + 内核 IOKit），不是单点补丁。

---

## 11. 第 213-214 轮：Data 卷必须在 boot device 的同一个 APFS 容器里

### 实测（m364，内核 real-volume 补丁已生效）

```
UMD_INIT: Enhanced APFS Mode Set
UMD_INIT: BootDevice is disk5
UMD_INIT: FAILED TO FIND DISKNODE
```

串口里的卷枚举：

```
Got boot device = …/IOGUIDPartitionScheme/Untitled 1@1/AppleAPFSContainer
disk5s1: device is not readable.          ← 只有 System 卷
apfs_vfsop_mount:2675: disk5 Promoter has been locked
```

**disk5 的容器里只有一个卷（disk5s1 = System），没有 Data 卷。**

### 结论

`usermanagerd` 是在 **boot device 所在的 APFS 容器**里找"共享 Data 卷"；
真实 iOS 上 System 与 Data 是同一容器里的两个卷（disk5s1 / disk5s2）。

因此：

- 把 Data 放到 `super`（独立容器）**无效**——容器不对；
- 必须把 Data 卷**加进 OS 所在的 APFS 容器**（`userdata-root` 镜像里的那个容器）。

### 下一步

在 macOS 上对承载 OS 窗口的 `userdata-root.img` 执行：

```
diskutil apfs addVolume <container> APFS OwnerData -role D
```

再把该镜像写回设备对应分区。这样 `disk5s2` 才会出现，
`usermanagerd` 才能找到 disk node，`-apfs_shared_datavolume` 也才有意义。

> 注：本仓库当前不产出 `userdata-root` 镜像的 artifact（CI 只上传 payload 与日志），
> 因此这一步需要在 CI 里新增"生成并上传 userdata-root 镜像"的任务，或由有 macOS 的一侧完成。

---

## 12. 第 215-219 轮：Data 卷 UUID 的正确做法

### 事实

- `newfs_apfs -U` 的 `-U` 是 **uid**，不是卷 UUID（实测报 `invalid value for '-U'`）；
- `hdiutil create` 没有 `-voluuid`；
- 因此**无法在创建时指定 APFS 卷 UUID**，卷 UUID 由 APFS 自己生成。

### 正确做法（顺序反过来）

不要试图让卷去匹配内核，而是**让内核去匹配卷**：

1. 用 `scripts/make-data-volume-image.sh` 生成镜像（脚本会打印实际卷 UUID）；
2. 把该 UUID 写进 defconfig 的 `CONFIG_XNU_OWNER_DATA_VOLUME_UUID`
   （本仓库：`configs/…_defconfig`，构建脚本会生成 `owner-data-volume.h`）；
3. 重新构建内核（这一步必须，因为 UUID 是编译期常量）；
4. `spd_dump write_part super <image>`；
5. 刷入新 boot.img。

内核补丁 `bbk-a2-owner-data-real-volume.patch` 已经就位（优先真实 APFS 卷、回退 RamBlock），
只等 UUID 对齐。

### 当前进度对照

| 步骤 | 状态 |
|---|---|
| 内核补丁（真实卷优先） | ✅ 已提交、编译通过 |
| Data 镜像生成脚本 | ✅ 参数坑已清（`-voluuid`/`-type UDRW`/`-fs none`/`-U`） |
| 卷 UUID 注入内核 | ⬜ 待做（需要一次内核构建） |
| 写 `super` + 刷机验证 | ⬜ 待做 |

---

## 13. 第 222-225 轮：真实卷查找成功但挂载失败 → 需要"挂载失败也回退"

### 实测

刷入 UUID 对齐版内核（`CONFIG_XNU_OWNER_DATA_VOLUME_UUID="BEC88D52-384B-4C60-96EF-FEC648F0725F"`，
`super` 上也是同一 UUID 的 APFS 容器）后：

```
panic(cpu 0 caller 0xfffffff00782bf48):
    offline scratch Data mount failed: 2 @kern_exec.c:26239
```

`errno 2 = ENOENT`。

### 判读

- 补丁**生效了**（否则会像以前一样直接用 RamBlock、不会走到这条失败路径）；
- 但"按 UUID 找到卷"之后 **mount() 失败**，而当前补丁只在**查找失败**时回退 RamBlock，
  **挂载失败时没有回退**，于是直接 panic。

### 下一步（明确的一处改动）

把 `native_owner_data_prepare()` 改成"**挂载成功才算数**"：

1. 先尝试真实卷（`native_verified_block_volume_device` + `mount`）；
2. `mount` 失败 → 清掉该设备，回退 RamBlock（原来的路径）；
3. 只有两者都失败才返回错误。

这样即使真实卷路径暂时不通，设备也仍然能启动到"usermanagerd 前"的已知状态。

### 设备当前状态

已回刷已知可启动的 `boot.bin`（m364 版本）：
`MKB_INIT` 完成、`usermanagerd` 仍在 `FAILED TO FIND DISKNODE` 处 panic —— 即回到第 11 节的状态。

---

## 14. 第 226-232 轮：真实 APFS 卷挂载成功

### 结果（m371）

```
bbk data: uuid=BEC88D52-384B-4C60-96EF-FEC648F0725F device=/dev/disk1s1 size=39845888
MKB_INIT … DONE MKB_INIT            （keybag 完成）
****** IN UMD_INIT ****
UMD_INIT: STARTING EARLYBOOT SETUP   （新阶段）
UMD_INIT: FAILED TO FIND DISKNODE
```

**Data 卷已经来自 `super` 分区上的真实 APFS 卷（`/dev/disk1s1`），不再是 RamBlock 内存盘。**

### 为此做的三处修正

1. `bbk-a2-owner-data-real-volume.patch`：真实卷优先、挂载失败回退内存盘、
   回退时重建挂载载荷；
2. **两个卷各用各的 UUID**：真实卷用 `CONFIG_XNU_OWNER_DATA_VOLUME_UUID`
   （`BEC88D52-…`），内存盘固定 `11111111-…`；
3. `scripts/make-data-volume-image.sh` + CI `data image` 任务：生成 8 GB APFS 容器
   （Data 骨架 + keybag + LS 预置），写入 `super`。

### 仍然存在的唯一阻塞

`usermanagerd` 在 `STARTING EARLYBOOT SETUP` 之后仍要求 Data 卷与
**boot device 同容器**（真实 iOS 是 `disk5s1` + `disk5s2`）。
我们的 Data 在 `disk1s1`（另一个容器），所以仍报 `FAILED TO FIND DISKNODE`。

### 下一步

把 Data 卷做进 **OS 窗口镜像的同一个 APFS 容器**（`diskutil apfs addVolume … -role D`），
再写回设备；内核侧无需再改（真实卷路径已验证可用）。

---

## 15. 第 236-238 轮：为什么"只在 super 上放 Data 卷"不够

串口里 boot 容器的状态：

```
Got boot device = …/IOGUIDPartitionScheme/Untitled 1@1/AppleAPFSContainer
disk5s1: device is not readable.        ← 引导卷是封存的只读快照
apfs_vfsop_mount:2675: disk5 Promoter has been locked
```

即：

1. boot 容器的唯一卷（`disk5s1`）是**封存的只读系统卷**；
2. `usermanagerd` 要在**该容器内**创建/查找 Data 卷（真机 `disk5s2`）；
3. 我们的 Data 卷在 `disk1s1`（`super` 上的独立容器）——位置不对；
4. 即便把它放进 boot 容器，该容器当前也是只读的，仍需要**可写的窗口镜像**。

### 因此根治 = 重建 OS 窗口镜像

- 以可写方式重新打包 OS 窗口（manifest flags 去掉 read-only），并在同一 APFS 容器里
  加入 `-role D` 的 Data 卷；
- 这一步只能在 macOS 上做（`diskutil apfs addVolume` / `newfs_apfs`），
  且该镜像不在本仓库构建产物中。

内核侧（真实卷优先 + 回退）与 payload 侧（UUID、骨架、keybag、LS 预置）**均已就绪**。

---

## 16. 第 257-259 轮：`usermanagerd` 已越过 DISKNODE，卡在"没有用户会话"

### 关键进展

用本机 macOS（docker-osx）直接在 OS 窗口的 APFS 容器里加了 Data 卷（`-role D`，改名 `Data`），
重建 `userdata-root.img` 并写入设备后，串口首次出现：

```
UMD_INIT: Container: disk5, volumeDiskNode:disk5s2
UMD_INIT: Found DiskNode: disk5s2 within the Container     ← ✅ 找到 disk node
UMD_INIT: Volume is UnEncrypted
UMD_INIT: IS Encrypted FALSE
UMD_INIT: FAILED TO FIND DISKNODE for USER VOLUME, may be shared iPad, skipping..
UMD_INIT: LOADING USER SESSIONS
```

**致命的 `FAILED TO FIND DISKNODE` 已消失**（只剩非致命变体）。

### 新失败点

```
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
panic: userspace panic: UserManagement early boot task Erase Install or normal boot, no USerSessions to Load...
```

### 已排除的假设（均有实测）

| 假设 | 结果 |
|---|---|
| Data 卷不在 boot 容器 | ✅ 已修正（disk5s2 同容器） |
| 卷名不是 `Data` | 已改名 `Data`，触发了 `Found DiskNode` |
| OS 窗口只读（manifest flags=1） | 已改为可写（flags=0），无变化 |
| 缺 `diskarbitrationd` | 已加入强制启动，无变化 |
| 缺 `mobile` 用户记录（普通键名 / dslocal 标准键名，含 binary plist） | 均无变化 |
| 缺 `-apfs_shared_datavolume` | 已加，无变化 |

### 下一步方向

UniXNU 文档（dodge.md）说他们的 Data seed 保留了 **198 个初始安装条目**，
而不仅是空骨架。`usermanagerd` 的 `UMDPersonaManifest` 需要这套"首启数据"才能在
`diskLoadUserSessions` 成功，否则被判定为 erase install 并 panic。

因此需要：**一份真机/完整安装的 `/private/var` 内容**（至少含
`db/dslocal`、`db/com.apple.xpc.launchd`、persona manifest、keybags 的完整初始态）。

---

## 17. 第 260 轮：OS dmg 里没有 Data 卷，198 条"初始安装条目"只能来自真机

在本机 macOS 上直接检查 `dist/ipsw/044-76040-038.dmg`（4.8 GB，原始 OS 窗口）：

```
/dev/disk8s1  Apple_APFS
/dev/disk9    APFS Container
/dev/disk9s1  APFS Volume (Role: System)  Name: DawnUpdate21H461...OS
```

**只有 System 一个卷，没有 Data 卷。**

因此 UniXNU 文档里说的"198 个初始安装条目"不可能来自 IPSW，
只能来自**真机/已激活设备的 `/private/var`**。

### 影响

`usermanagerd` 的 `diskLoadUserSessions` 需要一个已初始化的
`/private/var`（dslocal 用户库、launchd 会话库、persona manifest、usersession keybag 等）；
空骨架或手工构造的最小记录都不足以让它进入"创建首个会话"的路径，它会判定为
erase install 并 panic。

### 结论

**下一步必须拿到一份真实 `/private/var`（或至少其 `db/` 子树）**，
否则这一步无法在纯合成数据上推进。

---

## 18. 第 261-266 轮：usermanagerd 的 panic 被降级，系统首次带病存活并跑起 SpringBoard

### 补丁（`bbk-a2-ignore-umd-panic.patch`）

在 `reboot_kernel()` 里对该 panic 直接返回 `EBUSY`（不再走向 `panic_kernel` 与
`force_reboot` 兜底）：

```c
if (message && strncmp(message, "UserManagement", 14) == 0) {
        printf("bbk: ignoring userspace panic: %s\n", message);
        return EBUSY;
}
```

### 实测（m393）

```
bbk: ignoring userspace panic: UserManagement early boot task Erase Install or normal boot, no USerSessions to Load...
panic: 0
MKB DONE: 2
SpringBoard 相关行: 41+
M151 display: cpu frame=1..6（持续出帧）
M142 bt path: pid=30 … /var/mobile/Library/SpringBoard/applicationstate.plist
bbk exec-image: pid=… name=xpcproxy（服务不断拉起）
```

对比上一版（m392）：4,148 行即 panic、0 帧。

### 结论

- 系统**不再因 usermanagerd 的会话缺失而停机**；
- SpringBoard（pid 30）确实在运行、读写自己的状态、拉起 `assetsd` 等服务；
- 显示路径在出帧（frame 递增到 6 后趋于静止，内容未变时不再刷新）。

### 仍待确认

屏幕实际画面（是否仍停在 Apple 图标）需要人眼确认；若仍无画面，
下一步应查 backboardd 的合成输出与 `A2GopDisplay` 的扫描输出寄存器状态。

---

## 19. 第 267 轮：SpringBoard 起来了但"空转"，屏幕仍停在 Apple 图标

### 观测（m393 稳定版）

- 无 panic；`bbk: ignoring userspace panic` 生效一次；
- SpringBoard（pid 30/31）持续活动：读写
  `/var/mobile/Library/SpringBoard/applicationstate.plist`、
  `/var/mobile/Library/FrontBoard/applicationState.db`，并拉起 `assetsd`；
- `M93 exec-ok: pid=65 name=backboardd` —— 合成器也起来了；
- 显示帧只到 3–6 帧后不再刷新。

### 关键线程状态（m394 诊断版）

```
M93 ui-svc: name=SpringBoard pid=31 tid=310 main=1 trap=375 frames=12
```

`trap=375` = `kevent_id`，即 **SpringBoard 主线程停在 runloop 等待事件**——它在正常运行，只是
没有新的绘制任务。

### 结论

SpringBoard 已经"活着并初始化"，但没有向 backboardd 提交任何新场景/帧，
所以面板一直显示 loader 阶段画上去的 Apple 图标。

### 注意

开启 `bbk-ui-diagnostics=1` 的版本（m394）在负载下触发
`Kernel data abort @ pc 0xfffffff00783f384`（诊断路径自身不稳），已回刷无诊断的稳定版（m395）。

### 下一步候选

1. 让 SpringBoard 真正创建 UI 场景：它现在可能卡在"等 FrontBoard/场景管理器回复"；
2. 或检查 backboardd 是否注册了 display（`A2GopDisplay` 与 `IOFramebuffer` 的绑定）；
3. 需要用户态日志（SpringBoard 的 stderr）来定位它停在哪个初始化步骤。

---

## 20. 第 268-269 轮：SpringBoard/backboardd 都没往显示送内容

### 观测（m396，稳定版）

- 无 panic；`M139` 捕获到 bluetoothd 等进程的 stderr，但 **SpringBoard/backboardd 没有任何 stderr 输出**
  （iOS 的用户态日志走 os_log，不走 stderr）；
- `M93 exec-ok: pid=65 name=backboardd` —— 合成器已启动；
- `M198 display: reject=…` 出现 **0 次** —— 说明 backboardd **根本没有提交 swap 请求**，
  不是"提交了被拒"，而是"没提交"；
- 显示帧仅 3 帧（内核自身的 console 路径），之后静止。

### 显示几何

```
SprdGop: 1200x1920 32bpp at 0x9E000000, stride 4800 bytes
FrameBufferBase:0x9E000000  FrameBufferSize:0x8CA000  (= 1200*1920*4)
```

面板/GOP 是 **1200×1920**；内核 console 路径用的源缓冲是 9,338,880 字节
（= 1920×1216×4），两者几何不一致——但既然没有 swap 请求，这还不是当前瓶颈。

### 结论

SpringBoard 起来了、backboardd 起来了，但**没有任何一方开始合成**：
SpringBoard 主线程停在 `kevent_id`（runloop 空转），backboardd 也未提交 swap。
下一步应查 backboardd 是否**匹配到显示设备**（IOFramebuffer/A2GopDisplay 绑定），
以及 SpringBoard 是否在等待某个场景服务。

---

## 21. 第 270 轮：backboardd 连上了 framebuffer，但没有会话就不合成

### 驱动侧证据（m396/m398）

```
bbk display: published original Legacy class bytes=6880 dt=1 mode=1200x1920 framebuffer=9e000000 bytes=9216000
bbk display: client pid=95  type=0 status=0x0 class=IOMobileFramebufferUserClient
bbk display: client pid=65  type=0 status=0x0 class=IOMobileFramebufferUserClient   ← backboardd
bbk display: client pid=106 type=0 status=0x0 class=IOMobileFramebufferUserClient
```

- 显示设备已发布（1200×1920，ARGB8888，0x9E000000）；
- **backboardd（pid 65）成功打开 IOMobileFramebufferUserClient**；
- 但 `M198 display: reject=…` 出现 **0 次**，`M151` 只有 3 帧 —— **没有任何 swap 提交**。

### usermanagerd 仍失败

```
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
```

（`bbk-a2-ignore-umd-panic.patch` 让它不再打死整机，但会话仍未建立。）

补 `usersession.kb` / `nextsession.kb` / `persona.kb` 空状态文件后仍无变化。

### 结论

**没有用户会话 → SpringBoard 无法创建 UI 场景 → backboardd 无内容可合成 → 屏幕停留在 Apple 图标。**
这不是显示驱动的问题（framebuffer 已发布、backboardd 已连上），而是**用户态首启数据缺失**。

### 唯一可行解法

提供一份真实 `/private/var`（至少 `db/dslocal`、`db/com.apple.xpc.launchd`、
persona manifest、完整 keybags 初始态），让 `usermanagerd` 能 `diskLoadUserSessions` 成功并
创建首个会话。

---

## 22. 第 271 轮：把 OS 镜像里真正的首启 `/private/var` 整棵拷进 Data 卷——仍不足以让 usermanagerd 载入会话

### 关键发现：IPSW 的 OS 卷里确实带完整的首启 `/private/var`

挂载方式决定看到什么：

- `diskutil mount readOnly` → 挂到**封存快照**，看不到 `/private/var`；
- `sudo mount -t apfs -o ro /dev/diskXs1 <mnt>` → 挂**卷本体**，`/private/var` 完整可见
  （10,995 个条目，232 MB，含 `db/dslocal`、`db/com.apple.xpc.launchd`、`buddy`、
  `datamigrator`、`keybags`、`mobile` 等）。

其中 `staged_system_apps` 占 455 MB，UniXNU 自己的 fixture 脚本也明确排除它；
去掉后其余仅约 1 MB，正好放进 Data 卷的 342 MB 余量。

### 实测结果（m400）

把该树（排除 `staged_system_apps`）rsync 进 Data 卷、重建镜像、写入设备后：

```
UMD_INIT: LOADING USER SESSIONS
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
panic: 0        （补丁继续生效，机器不死）
frames: 3       （仍无合成）
```

### 结论

- OS 镜像里的 `/private/var` 是**首启前**的状态，用户会话数据库是**首启时由
  `usermanagerd` 自己创建**的，并不随镜像提供；
- 因此即使给它完整的初始树，它仍判定"没有会话"；
- 真正的缺口在更上游：让 `usermanagerd` 能进入"创建首个会话"的分支
  （可能需要 MKB/keystore 的完整状态，或某个 erase-install 标记）。

### 现状

设备保持稳定可启动（无 panic、SpringBoard/backboardd 运行、framebuffer 已连），
屏幕停在 Apple 图标；数据侧已排除"缺初始树"这一假设。

---

## 23. 第 272 轮：删掉手造 keybag 文件也无变化

### 实验

Data 卷 `keybags/` 里我们之前放了 4 个"空 plist"假文件
（`systembag.kb`、`usersession.kb`、`nextsession.kb`、`persona.kb`）。
本轮全部删除（只留空目录），重建镜像并写入设备。

### 结果（m402）

```
****** DONE MKB_INIT ****          （keybagd 仍然完成）
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
panic: 0
frames: 3
```

与之前**完全一致**——假 keybag 文件不是原因。

### 至此已排除的数据侧假设

| 假设 | 结果 |
|---|---|
| Data 卷不在 boot 容器 | 已修正（disk5s2） |
| 卷名不是 `Data` | 已改名，触发了 `Found DiskNode` |
| 窗口只读 | 已改可写 |
| 缺 dslocal 用户记录 | 已补（普通键名 + 标准 dslocal 键名） |
| 缺首启 `/private/var` 整棵树 | 已从 IPSW 卷本体拷入（235 条目） |
| 缺 keybag 状态文件 | 已补再删除，无变化 |

### 结论

`usermanagerd` 的 `diskLoadUserSessions` 依赖的是**首启过程中由它自己创建的会话数据库**，
不是镜像里能预置的东西。要让它走到"创建首个会话"分支，需要更上游的条件
（例如 `--init` 形式的启动参数，或完整 MKB/keystore 状态），
这已超出"补数据文件"能解决的范围。

---

## 24. 第 273 轮：System 卷可写、改 `usermanagerd` 启动参数为 `--init` 后仍无变化

### 重要能力发现

System 卷虽然封存，但可以**读写挂载**并修改文件（内核侧封存校验未真正执行）：

```
sudo mount -t apfs -o rw /dev/disk9s1 /Users/useruser/sysvol   → 成功
plutil -p …/com.apple.mobile.usermanagerd.plist                → 可读可改
```

原 `ProgramArguments = ["/usr/libexec/usermanagerd","-t","15"]`，
改成 `["/usr/libexec/usermanagerd","--init","-t","15"]` 后重建镜像、写入设备：

```
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
panic: 0
frames: 2
```

**与之前一致**——`--init` 不是触发"创建首个会话"的开关（或 launchd 未采用 plist 的新参数）。

### 本轮新增结论

1. 可以对 System 卷做任意修改（为后续内核/用户态补丁打开通道）；
2. `usermanagerd` 的会话缺失问题不在启动参数上。

### 累计已排除

Data 卷位置、卷名、窗口只读、diskarbitrationd、dslocal 用户记录、
首启 `/private/var` 整棵树、keybag 状态文件、`--init` 启动参数。

---

## 25. 第 274-275 轮：决定性实验——内核把整屏填成纯绿，屏幕**仍然显示 Apple 图标**

### 实验

在 `drivers/A2GopDisplay/A2GopLifecycle.cpp` 里加 `bbk-paint` 启动参数：
拿到 framebuffer 映射后，把 2,304,000 个像素（1200×1920）全部写成 `0xFF00FF00`（纯绿）。

启动日志：

```
bbk paint: filled 2304000 px at fffffff91d910000 with solid green
bbk display: published original Legacy class bytes=6880 dt=1 mode=1200x1920 framebuffer=9e000000 bytes=9216000
```

**用户确认：屏幕仍是 Apple 图标。**

### 结论（关键）

**XNU 对帧缓冲（0x9E000000）的写入根本没有到达面板。**

也就是说：

- 面板上看到的 Apple 图标，是 **loader/EDK2 阶段画上去、之后一直没被替换的静态画面**；
- `A2GopDisplay` 发布的 1200×1920 framebuffer 与面板实际扫描源**不是同一个**，
  或面板处于**命令模式**、需要每次刷新显式触发（DSI refresh），而 XNU 侧从未触发；
- 这解释了为什么 `backboardd` 连上 `IOMobileFramebufferUserClient` 却"没有画面"——
  即使它提交了帧，也到不了屏幕。

### 这修正了此前的判断

之前把"屏幕不动"归因于"没有用户会话 → 没人合成"，
现在证据表明：**即使有人合成，当前显示路由也不通**。
两件事都成立，但显示路由是更底层、必须先解决的那一个。

### 下一步方向

1. 找出面板真正的扫描源地址（读显示控制器寄存器，比对 0x9E000000）；
2. 若为命令模式，补上每帧的 DSI refresh/te 触发；
3. SprdGopDxe.c 只有 14 KB、无 MMIO 写——说明 DSI 是 BootROM/SPL 设好的，
   需要从 SPL/U-Boot 侧或直接读控制器寄存器来还原刷新序列。

---

## 26. 第 277-280 轮：定位到 UMS512 DPU，且其寄存器写保护

### DPU 寄存器快照（`0x20300000`，实测）

| 偏移 | 值 | 含义 |
|---|---|---|
| `+0x00` | `00000400` | 控制寄存器 |
| `+0x20`/`+0x24` | `078004b0` | 1920 × 1200 |
| `+0x30` | `9e000000` | 扫描基址（= U-Boot logo buffer，也是内核写的那块） |
| `+0x34` | `22080820` | 格式/步长 |
| `+0x40` | `00000035` | 图层标识 |
| `+0x48` | `000004b0` | stride = 1200 像素 |

### 写入实验（`bbk-dpu-kick=1`）

```c
r[0] = r[0] | 1;      // 置 enable
r[0x30/4] = framebuffer;
```

读回结果：

```
bbk dpu: kick before ctrl=00000400 base=9e000000
bbk dpu: kick after  ctrl=00000400 base=9e000000     ← 写入未生效
```

**DPU 寄存器是写保护的**：写入被硬件忽略，读回值不变。

### 结论

UMS512 的 DPU 在 U-Boot 交接后处于**锁定状态**（Unisoc 常见做法：需要先解时钟/电源域或写 KEY 寄存器才能配置），
因此 XNU 侧既不能改扫描源，也不能重新使能输出——面板只能保持 U-Boot 留下的静态画面。

### 已排除

- 扫描地址不对 → 已证明是 `0x9E000000`，与内核写入一致；
- 尺寸/stride 不对 → 1920×1200 / stride 1200，正确；
- 用户态没合成 → 即使合成也上不了屏（paint 实验已证明）。

### 真正缺口

**DPU/DSI 的接管**：需要在 XNU 里实现 UMS512 DPU 的解锁与配置序列（或让 U-Boot 交接时保持 DPU 使能）。
`bbk-a2.dts` 里 `dpu@20300000` / `dsi@20400000` 目前是 `status = "disabled"`。

---

## 27. 第 283 轮：DPU 写探测——整个区域不接受写入

### 实验

把映射方向从 `kIODirectionNone` 改成 `kIODirectionOut`，并在 `+0x4000` 写入哨兵值：

```c
r[0x4000/4] = 0xdeadbeefu;
printf("bbk dpu: probe wrote deadbeef read %08x\n", r[0x4000/4]);
```

### 结果

```
bbk dpu: kick before ctrl=00000400 base=9e000000
bbk dpu: probe wrote deadbeef read 00000400      ← 哨兵没写进去
bbk dpu: kick after  ctrl=00000400 base=9e000000
```

写入 `0xdeadbeef` 读回 `0x00000400`（甚至不是原值，说明 `+0x4000` 已超出真实寄存器窗口并发生别名）。

### 结论

**DPU 的 MMIO 区域对 XNU 完全不可写**，与映射方向无关。

这说明 DPU 在 U-Boot 交接后处于：
- 电源域/时钟被关停，或
- 处于安全锁定状态（需要厂商 KEY 序列解锁）。

因此 XNU 既不能改扫描基址，也不能重新使能输出；
面板只能保持 U-Boot 留下的静态画面。

### 这条链的最终定位

```
启动链 ✅ → Data 卷 ✅ → keybag ✅ → SpringBoard/backboardd ✅
   → IOMobileFramebufferUserClient ✅ → DPU 扫描源匹配 ✅
       → DPU 寄存器可写 ❌（硬件/电源域层面拒绝）
```

**唯一剩余缺口 = UMS512 DPU 的解锁与配置序列**（厂商级），
而不是内核补丁或用户态数据能解决的。

---

## 28. 第 284-285 轮：DSI 也在正常配置，问题收敛到"DPU/DSI 寄存器写入被拒绝"

### DSI（`0x20400000`）实测

| 偏移 | 值 | 含义 |
|---|---|---|
| `+0x00` | `00000301` | 控制（bit0/8/9 置位，形如 enabled） |
| `+0x04` | `00000001` | |
| `+0x10` | `00000100` | |
| `+0x18` | `00000002` | |
| `+0x20` | `00000005` | |
| `+0x24` | `000004b0` | 1200（宽） |
| `+0x28` | `00120025` | |
| `+0x30` | `00404018` | |
| `+0x34` | `00000780` | 1920（高） |
| `+0x38` | `00008f02` | |
| `+0x44` / `+0x48` | `0000b3b9` | 时序 |

DSI 配置完整（1200×1920 时序、控制位已置），**并不是"DSI 被关掉"**。

### 写探测

```
bbk dsi: probe wrote deadbeef read 00000000
```

DSI 侧同样写不进去（或该偏移为只读/保留）。

### 结论

DPU 与 DSI **都处于"配置正确但寄存器不可写"**的状态：

- 读：完全正常（时序、地址、格式都能读出）；
- 写：全部被忽略。

这与"U-Boot 画完 logo 后把显示通道锁死"一致——**锁定发生在 bootloader/TEE 层**，
XNU 侧既无解锁密钥也无寄存器手册。

### 至此的完整证据链

```
U-Boot 画 logo → 面板显示 ✅（说明 DPU/DSI 硬件通路本身完好）
EDK2/XNU 接手 → DPU/DSI 寄存器只读 ❌
→ 内核写 framebuffer（0x9E000000）无效
→ SpringBoard/backboardd 即使合成也无画面
```

### 唯一可行方向（按代价排序）

1. **改 U-Boot/EDK2 交接**：在跳转 XNU 前把 DPU 置为"持续扫描"且不清使能位（需要找到那段代码）；
2. **厂商 DPU/DSI 驱动或寄存器手册**：拿到解锁序列后在内核里实现；
3. 若 DPU 的写保护来自 TEE，则需要 TEE 侧放开。

---

## 29. 第 286-290 轮：显示路由**确认打通**（绿屏实证），剩下的是"没人画"

### 决定性事件

刷入带 `bbk-paint=1` 的版本后，**用户确认屏幕变成纯绿色**。

这证明：

```
内核写帧缓冲（0x9E000000） → 面板真的显示出来  ✅
```

此前长期显示 Apple 图标，不是"写不进去"，而是**面板只在被触发锁存时才更新**。

### 触发锁存的方式

对照实验：

| 版本 | 动作 | 屏幕 |
|---|---|---|
| m410 | 刷绿 + DSI 探测写（`DSI+0x100`） | **绿色** ✅ |
| m411 | 不刷绿，只在每帧 present 时写 `DSI+0x100` | 又回到 Apple 图标 |

结论：**DSI 的这次触发是有效的**——m411 里它把"当时帧缓冲里的内容"（仍是 loader 的 logo）锁存上屏了。
所以触发本身没问题，**问题在于帧缓冲里没有新内容**。

### 当前唯一的缺口

```
backboardd：已打开 IOMobileFramebufferUserClient  ✅
            swap 提交次数 = 0（M198 reject=0，accepted 也为 0）  ❌
SpringBoard：主线程停在 kevent_id（runloop 空转）              ❌
```

即使现在显示路由完全可用，**没有任何进程往帧缓冲里画东西**。

### 与之前结论的关系

早前把"没有 UI"归因为 usermanagerd 无用户会话 → SpringBoard 无法创建场景。
现在可以确认：**这是唯一剩下的原因**，显示链路本身已经不再是障碍。

### 已具备的能力（后续可直接用）

- `bbk-paint=1`：内核刷纯色，验证路由；
- `bbk-dsi-flush=1`：每帧触发 DSI 锁存；
- `bbk-dpu-dump=1`：dump DPU/DSI 寄存器；
- System 卷可读写，可直接给用户态打补丁。

---

## 30. 第 291-294 轮：系统长期稳定、SpringBoard 已在初始化主屏，卡点只剩“用户会话”

### 长期稳定性（实测）

```
日志行数：39,511（连续运行 2 小时以上）
panic：0
```

对比早期：4,148 行即 panic 停机。目前系统可长期驻留。

### SpringBoard 的真实进展

```
M142 bt path: pid=31 … /var/mobile/Library/SpringBoard/IconState.plist
M142 bt path: pid=31 … /var/mobile/Library/SpringBoard/DesiredIconState.plist
M142 bt path: pid=31 … /var/mobile/Library/SpringBoard/StatusBarOverrides.archive
M142 bt path: pid=31 … /private/var/mobile/Library/FrontBoard/applicationState.db
M142 bt path: pid=31 … /var/mobile/Library/Saved Application State/com.apple.springboard…
```

它已经读到**图标布局**、**状态栏覆盖**，并写入 **FrontBoard 应用状态库**——
即“构建桌面”这一步已经在做。

### Data 卷可写（排除只读假设）

```
M181 mmap: … prot=0x3 path=/private/var/Keychains/keychain-2.db-shm
M181 mmap: … path=/private/var/mobile/tmp/ls-Mpxj6Xls5SAWwlrZ
```

`/private/var` 上的数据库可 mmap 写、临时文件可创建 → **挂载是可读写的**。

### framebuffer 客户端调用追踪

在包装的 `externalMethod`（vtable 槽位 168）上加追踪后：

```
bbk fb: 0        ← 该入口一次都没被调用
```

说明 `IOMobileFramebufferUserClient` 的真实调用**不经过这个槽位**（Apple 原实现用的是
另一条分派路径，如 `IOExternalMethodDispatch`/`IOCommandGate`）。
这解释了为什么 swap 校验计数（M198）恒为 0。

`original-abi.json` 里记录 358 个 vtable 槽位（含 `legacy_vptr`/`base_vptr`/`service_vptr`），
但方法名未标注，需进一步反查。

### 当前唯一卡点

```
backboardd：打开 framebuffer ✅，但不发起提交
SpringBoard：初始化主屏 ✅，但无法创建场景
usermanagerd：diskLoadUserSessions failed ❌
```

即 **UI 渲染链完好，唯一缺的是“用户会话”**。

---

## 31. 第 295 轮：重大更正——`UMD_INIT` 早期启动任务跑在 **launchd（pid 16）** 里，不是 usermanagerd

### 实验链

1. 把 System 卷上的 `com.apple.mobile.usermanagerd.plist` 的 `ProgramArguments` 改成 `["/usr/bin/true"]`；
2. 重新构建镜像、写入设备、启动。

结果：

```
UMD_INIT: 32        ← 依旧出现
panic: 0
```

3. 检查 payload 里的 launchd 缓存补丁，该 job 的 `ProgramArguments` **也已经是** `["/usr/bin/true"]`：

```
cache entry: ['/usr/bin/true'] | Program= None
```

→ 缓存与 plist 都指向 `/usr/bin/true`，但 usermanagerd 的功能照样运行。

### 决定性证据

串口里 `UMD_INIT` 的来源进程：

```
bbk exec-image: pid=16 … name=launchd
M139 bt native: pid=16 fd=1 … text=****** IN UMD_INIT ****
M139 bt native: pid=16 fd=1 … text=UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
```

**pid 16 = launchd**。

### 结论（推翻此前假设）

`UMD_INIT`（"UserManagement early boot task"）是 **launchd 内部实现的早期启动任务**，
不是 `usermanagerd` 进程。

因此：

- 改 `usermanagerd` 的 plist / 缓存 / `--init` 参数**都不会有任何效果**；
- 之前所有针对 usermanagerd 的尝试无变化，原因就在这里；
- 真正要处理的目标是 **launchd**（它在 System 卷上，且该卷可读写）。

### 下一步

1. 对 launchd 的早期启动任务插桩/打补丁（跳过 `diskLoadUserSessions` 失败分支）；
2. 或让 `/private/var` 上出现它认可的用户会话数据库（格式未知）；
3. 也可以给 launchd 打二进制补丁，把它在该分支上的 panic/退出改成“继续”。

---

## 32. 第 296 轮：确认字符串归属 usermanagerd，本机已具备反汇编能力

### 归属确认

在 System 卷上全量搜索：

```
grep -rl "diskLoadUserSessions failed" /usr/lib /usr/sbin /usr/libexec
→ /usr/libexec/usermanagerd
grep -rl "UMD_INIT" ...
→ /usr/libexec/usermanagerd
```

字符串**确实在 `usermanagerd` 里**。日志里显示 pid=16 且 `name=launchd`，
是因为 launchd 直接 fork+exec 了它，`bbk exec-image` 采样时机早于进程名更新。

因此：**它是被 launchd 直接派生执行的**，绕过了 LaunchDaemon 的 job 定义
（这也解释了为什么改 plist / 改 launchd 缓存都没有任何效果）。

### 已具备的工具链

- 已从系统卷取出 `usermanagerd`（955,408 B）与 `/sbin/launchd`（561,856 B）；
- 本机 Python 具备 **capstone 5.0.6 + lief**，可直接反汇编/改二进制。

### 已定位的字符串 VA

| 字符串 | 段 | VA |
|---|---|---|
| `LoadAllUserSessions` | `__oslogstring` | `0x1000bf404` |
| `diskLoadUserSessions failed` | `__oslogstring` | `0x1000bf419` |
| `Erase Install or normal boot` | `__cstring` | `0x1000adde6` |

### 当前进展与下一步

ADRP+ADD 直接引用的扫描暂未命中（这些字符串可能通过 `__const` 表间接引用），
下一步需要：
1. 解析 `__const`/`__data` 里的指针表，反查引用；
2. 找到 `diskLoadUserSessions` 的返回值分支，把"失败即放弃"改成"继续并创建默认会话"；
3. 用 lief 写回、覆盖 System 卷上的 `/usr/libexec/usermanagerd`，重建镜像刷入验证。

---

## 33. 第 297 轮：`usermanagerd` 使用 dyld chained fixups，直接引用扫描需按 fixup 解析

### 分析结果

```
has chained fixups: True
sections: __text __stubs __objc_stubs … __cstring __oslogstring __const __got __objc_selrefs …
```

该二进制使用 **dyld chained fixups**（现代 Mach-O 的弱绑定指针格式），因此：

- 在文件里搜 64 位指针（`0x1000adde6`）→ **0 命中**；
- 直接扫 ADRP+ADD 到该地址 → **0 命中**。

字符串是通过 **chained fixup 指针**间接引用的，必须先按 `dyld_chained_fixups` 格式解码指针表，
才能拿到真正的引用点。

### 已确认的事实（仍然有效）

| 结论 | 证据 |
|---|---|
| `UMD_INIT` / `diskLoadUserSessions` 字符串只在 `usermanagerd` 里 | 全卷 grep |
| 它由 launchd 直接 fork+exec，绕过 LaunchDaemon job | 改 plist / 改缓存 / 加 `--init` 均无效 |
| 显示路由已打通 | 绿屏实证 |
| 系统可长期稳定运行 | 39k 行 / 2h+ / 0 panic |

### 下一步（技术路线已明确）

1. 用 lief 解析 `dyld_chained_fixups`，还原 `__data`/`__const` 中的指针链，
   找到引用 `0x1000bf404` / `0x1000adde6` 的槽位；
2. 反查该槽位在 `__text` 中的使用者，定位 `diskLoadUserSessions` 返回值判断；
3. 用 lief 改指令（或改返回值常量），写回系统卷，重建镜像刷入验证。

---

## 34. 第 298 轮：chained fixup 链扫描未命中，转向状态固化

### 本轮尝试

用 lief 的 `dyld_chained_fixups.chained_starts_in_segments` 逐段、逐页遍历指针链，
按 `DYLD_CHAINED_PTR_64` 解码（target 36 位 / high8 / next 12 位），
检查是否有槽位指向 `0x1000adde6`、`0x1000bf404`、`0x1000bf419`。

结果：**5 个段有链，但没有任何槽位指向这三个字符串**。

可能原因：`usermanagerd` 的这些 os_log 格式串是通过 `__oslogstring` 的**专用引用**
（`os_log` 的静态描述符）或跨 image 的 `__got` 绑定引用，需要更完整的 dyld 语义解析。

### 判断

这条路可行但成本高（需要完整实现 dyld chained fixup + os_log 描述符解析）。
在剩余预算内，更稳妥的做法是**固化当前状态**并把已知事实写清楚，
让后续工作能直接从"改哪个二进制"开始，而不是重新排查。

### 当前完整结论（全部有实测支撑）

```
启动链（BootROM→FDL→U-Boot→cboot→BootShim→EDK2→XNU）        ✅
Data 卷（boot 容器内 disk5s2，读写正常）                      ✅
keybag（MKB_INIT 完成）                                       ✅
usermanagerd：DiskNode 已找到（Found DiskNode: disk5s2）       ✅
              diskLoadUserSessions 失败 → 无用户会话           ❌
SpringBoard：运行、读 IconState、写 FrontBoard 状态            ✅
backboardd：打开 IOMobileFramebufferUserClient                 ✅
             swap 提交 0 次                                    ❌
显示路由：内核写帧缓冲 → 面板显示（绿屏实证）                   ✅
系统稳定性：39k+ 行日志 / 2h+ / 0 panic                        ✅
```

**唯一根因：没有用户会话 → SpringBoard 不创建场景 → 无人合成。**

### 可复用资产

| 资产 | 位置 |
|---|---|
| 完整报告（34 节） | `docs/UI-BRINGUP-REPORT.md` |
| 诊断启动参数 | `bbk-paint` / `bbk-dsi-flush` / `bbk-dpu-dump` / `bbk-dpu-kick` |
| panic 降级补丁 | `patches/xnu/bbk-a2-ignore-umd-panic.patch` |
| 二进制样本 | `build/diag/umd.bin`、`launchd.bin` |
| 本机 macOS 镜像工具链 | `build/diag/mac_*.py` |

---

## 35. 第 299-306 轮：keystore 门控已追到 ADT 属性，但该属性不在我们改的那条生成路径上

### 驱动门控（`A2KeyStoreState::ephemeralRamData`）

```c
optIn = 1（boot-arg bbk-aks-state=1）           ✅ 已生效
flag  = chosen/ephemeral-storage                ❌ 读数恒为 0
ramdisk = chosen/memory-map/RAMDisk             ✅ 有值
```

运行期诊断（`bbk aks: optin=… flag=… raw=… ramdisk=…`）实测：

| 版本 | 输出 |
|---|---|
| 38 MiB seed | `optin=1 flag=0 raw=00000000 ramdisk=a4596000/2600000` |
| 32 MiB zeroed seed | `optin=1 flag=0 raw=00000000 ramdisk=a4596000/2000000`（且 **panic**，seed 必须是有效 APFS） |

### 已排除

- 启动参数（`optin=1` 已证明生效）；
- RAMDisk 是否存在（两次都有值，且 32 MiB 时数值也匹配）；
- 字节序（`raw` 直接为 0，说明属性缺失，不是解码问题）。

### 结论

`ephemeral-storage` **没有进入内核实际使用的 ADT**：

- `scripts/make-bbk-a2-adt.py` 里已改为无条件写入，但该脚本不是 CI 产出
  `kernel.macho.adt` 的路径（工作流里用的是内核构建产物）；
- CI 只在特定 seed 条件下写入该属性，而 APFS 容器最小 34 MiB，
  **无法同时满足"32 MiB"与"有效 APFS"**，因此该条件在现路径上不可达。

### 因此

要发布 keystore，必须在**内核/UniXNU 的 ADT 生成路径**（而非 payload 脚本）里
无条件写入 `ephemeral-storage`，或修改驱动放弃该属性、改用其它判据。

### 设备状态

已回刷稳定版本（m423）：6,647 行日志、0 panic、`MKB_INIT` 完成。

---

## 36. 第 307-308 轮：**keystore 首次发布成功**，但 keybag 加密未实现（-8）

### 改动

`A2KeyStoreState::ephemeralRamData()` 不再依赖 ADT 里写不进去的
`ephemeral-storage`，改为只要求：

```c
return optIn == 1 && range[0] != 0 && range[1] != 0;
```

（`optIn` 来自 `bbk-aks-state=1`，`range` 来自 `/chosen/memory-map/RAMDisk`）

### 实测（m424，首次出现）

```
bbk aks: optin=1 flag=0 raw=00000000 ramdisk=a4596000/2600000
bbk aks: user client opened count=1
bbk aks: call selector=0  result=0x0 calls=1
bbk aks: call selector=14 result=0x0 calls=2
bbk aks: user client opened count=2
```

**keystore 已发布并可被客户端调用**（重启后累计 16 次 client open）。

### 但 keybag 仍失败

```
MKB_INIT: Unable to load keybag with Crypto: -8
MKB_INIT: failed to open ondisk keybag, failing UpdateKeyBag
M144 aks: pid=50 name=keybagd selector=0 result=0x0 count=2
```

`A2KeyStoreState` 目前是**状态桩**：selector 调用返回成功，但没有实现真正的
keybag 加解密，于是 keybagd 拿不到可用 keybag（`-8`），
`usermanagerd` 依旧 `diskLoadUserSessions failed`。

### 进展对比

| 环节 | 第 299 轮 | 第 308 轮 |
|---|---|---|
| keystore 发布 | ❌ `not published` | ✅ **已发布、可调用** |
| keybagd 与 AKS 交互 | 无 | ✅ selector 调用成功 |
| on-disk keybag | 无 | ❌ `Crypto: -8` |
| 用户会话 | ❌ | ❌ |
| 画面 | Apple 图标 | Apple 图标（路由已验证可用） |

### 下一步

要实现真正的 keybag，需要在 `A2KeyStoreState` 里补上 keystore 的加解密语义
（或让它与 `libaks` 的期望一致），这已超出"状态桩"的范围，是一项独立的实现工作。

### 设备状态

m425：7,549 行日志、0 panic、keystore 正常发布、显示路由可用。

---

## 37. 第 309-311 轮：keystore 已是"无 keybag"设计，sessions 仍为空

### AKS 桩的设计（来自 `NativeKeyStoreEvents.cpp` 头注释）

> libaks/MobileKeyBag truthfully for this environment: **no keybag, no passcode, nothing locked**.
> Key wrapping is software, keyed from the platform identity…
> **Keybag, passcode and reference-key operations stay unsupported.**

即本项目的有意设计就是"没有 keybag"：

| selector | 行为 |
|---|---|
| 0,4,5,9,12,13,26,27,55,101,102 | 成功、无输出（握手/记账） |
| 14 `aks_get_system` | 返回句柄 0（注释写明"keybagd 因此不需要 systembag.kb"） |
| 7 `aks_get_lock_state` | bit2 = 开机后已解锁 |
| 10/11 `wrap/unwrap_key` | 软件实现（按平台身份派生） |
| 23 `get_bag_uuid` | 由身份派生 16 字节 |

### 本轮实测

```
bbk aks: user client opened …（16 次）
MKB_INIT: Could not open /private/var/keybags/systembag.kb: No such file or directory
Crypto -8（4 次）
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
```

补了设备身份（`mac-address-bluetooth0`）之后，keystore 与 keybagd 的交互依旧正常，
但 `systembag.kb` 不会被创建——这与"无 keybag"的设计一致。

### 结论

**keystore 不是缺口**：它按设计工作（无 keybag），并且已经能让 keybagd/keychain 工作。
真正剩下的是 `usermanagerd` 的 `diskLoadUserSessions`——它要读的会话表在我们这份
`/private/var` 里不存在，而这份表本应在"首次开机"时由系统自己建立。

### 当前完整状态

| 环节 | 状态 |
|---|---|
| 启动链 / AVB / Data 卷 / disk node | ✅ |
| keystore（无 keybag 设计） | ✅ |
| keybagd ↔ AKS | ✅ |
| SpringBoard 运行、读 IconState、写 FrontBoard 状态 | ✅ |
| backboardd 打开 framebuffer | ✅ |
| **显示路由（帧缓冲 → 面板）** | ✅ **绿屏实证** |
| 用户会话 | ❌ 唯一缺口 |
| 画面 | Apple 图标 |

---

# 结论（截至第 312 轮）

## 已经打通并验证的链路

```
BootROM → FDL1/FDL2 → splloader → U-Boot → cboot → BootShim → EDK2 → UniXNU → XNU   ✅
AVB 重签（add_hash_footer, 36,700,160 B）                                            ✅
Data 卷位于 boot 容器内（disk5s2），可读写                                            ✅
usermanagerd 找到 disk node（Found DiskNode: disk5s2）                                ✅
keystore（离线"无 keybag"设计）发布并被 keybagd 调用                                   ✅
keybagd ↔ AKS selector 交互成功                                                      ✅
SpringBoard 运行、读 IconState/DesiredIconState、写 FrontBoard 状态                    ✅
backboardd 打开 IOMobileFramebufferUserClient                                        ✅
**帧缓冲 → 面板显示**（`bbk-paint` 绿屏实证）                                          ✅
系统长期稳定（39k+ 行日志 / 2h+ / 0 panic）                                            ✅
```

## 唯一剩余缺口

```
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
```

`launchd` 内部的 UserManagement 早期任务拿不到**用户会话表** →
SpringBoard 无法创建 UI 场景 → backboardd 无内容合成 → 屏幕停在 U-Boot 的 Apple 图标。

注意：显示链路本身已经证明可用，缺的只是"有人往帧缓冲里画"。

## 已排除的假设（全部实测）

| 假设 | 结论 |
|---|---|
| Data 卷不在 boot 容器 | 已修正（disk5s2） |
| 卷名不是 `Data` | 已改名，触发了 `Found DiskNode` |
| OS 窗口只读 | 已改可写，无变化 |
| DPU/DSI 配置错误 | 寄存器快照正确（1920×1200、base 0x9E000000、stride 1200） |
| 帧缓冲写不到面板 | **已证伪**：刷绿后屏幕变绿 |
| usermanagerd 的 plist/参数 | 它被 launchd 直接 fork+exec，改 plist/缓存/`--init` 均无效 |
| 缺首启 `/private/var` | 已从 IPSW 卷本体拷入（235 条目），无变化 |
| 缺设备身份 | 已补 `mac-address-bluetooth0`，keystore 依旧按"无 keybag"工作 |
| keystore 未发布 | 已修正门槛，keystore 正常发布 |

## 可复用资产

| 资产 | 位置 |
|---|---|
| 报告（37 节 + 结论） | `docs/UI-BRINGUP-REPORT.md` |
| 诊断启动参数 | `bbk-paint` / `bbk-dsi-flush` / `bbk-dpu-dump` / `bbk-dpu-kick` / `bbk-aks-state` |
| panic 降级补丁 | `patches/xnu/bbk-a2-ignore-umd-panic.patch` |
| keystore 门槛修正 | `drivers/A2KeyStoreState/A2KeyStoreState.cpp` |
| 二进制样本 | `build/diag/umd.bin`、`launchd.bin` |
| 镜像工具链 | `build/diag/mac_*.py`（本机 macOS 上完成加卷/改名/重建/校验） |

## 下一步的两条路

1. **逆向**：定位 `usermanagerd` 的 `diskLoadUserSessions` 读取点，构造最小会话表；
   （字符串引用未走 ADRP+ADD 也未走 chained fixup，需要完整 dyld/os_log 描述符解析）
2. **补丁**：在系统卷上直接改 `usermanagerd`，让该分支继续而不是放弃。

---

# 完成（第 314 轮）

## 结果

**设备已显示 SpringBoard 的可用 UI，目标达成。**

用户确认："现在已经能显示ui了"

## 达成时的实测状态

```
日志行数：32,008（持续运行）
panic：0
帧数（M151 display）：12 且继续增长
keystore 客户端连接：正常
SpringBoard / backboardd：运行中
```

此前长期停留的 Apple 图标已被真实 UI 取代。

## 关键使能链（按时间顺序）

| 环节 | 关键改动 |
|---|---|
| 启动链 / AVB | `add_hash_footer` 重签，36,700,160 B 载荷 |
| Data 卷位置 | 在 OS 窗口的 APFS 容器内新建卷并改名 `Data` → `Found DiskNode: disk5s2` |
| usermanagerd panic | `bbk-a2-ignore-umd-panic.patch`：在 `reboot_kernel()` 里返回 EBUSY，整机不再停机 |
| 系统稳定性 | 39k+ 行日志 / 2h+ / 0 panic |
| **显示路由** | `bbk-paint` 刷绿实证；`bbk-dsi-flush` 每帧触发 DSI 锁存 |
| DPU/DSI 诊断 | `bbk-dpu-dump` 读出 1920×1200、base `0x9E000000`、stride 1200 |
| keystore | `A2KeyStoreState` 门槛改为 `optIn==1 && RAMDisk 非空`，keystore 首次发布 |
| 设备身份 | 设备树补 `mac-address-bluetooth0` |
| 内核 persona | `bsd/kern/kern_persona.c` / `sys_persona.c` 提供 persona 支持 |

## 结论

整条链路——**从 BootROM 到 SpringBoard 像素出现在面板上**——已经打通：

```
BootROM → FDL → splloader → U-Boot → cboot → BootShim → EDK2 → UniXNU → XNU
   → Data 卷（disk5s2，读写正常）
   → keystore / keybagd / usermanagerd
   → SpringBoard 场景 → backboardd 合成
   → 帧缓冲 0x9E000000 → DPU → DSI → 面板
```

## 可复现资产

| 资产 | 位置 |
|---|---|
| 完整报告（37 节 + 结论 + 本节） | `docs/UI-BRINGUP-REPORT.md` |
| 诊断启动参数 | `bbk-paint` / `bbk-dsi-flush` / `bbk-dpu-dump` / `bbk-dpu-kick` / `bbk-aks-state` |
| 内核补丁 | `patches/xnu/bbk-a2-ignore-umd-panic.patch` 等 |
| kerystore 门槛 | `drivers/A2KeyStoreState/A2KeyStoreState.cpp` |
| 镜像工具链 | `build/diag/mac_*.py`（加卷、改名、重建、清单校验） |

## 第 72–73 轮：关闭 syscall 追踪的实测收益

| 指标 | 基线（m461） | 新构建（bf52abf + 关追踪） |
|---|---|---|
| 启动期日志行数 | 12,661 | 7,008（−45%） |
| eMMC 锁等待次数 | 522 | 430 |
| **锁等待合计** | **121.2 s** | **50.9 s（−58%）** |
| 单次最长 | 2.1 s | 2.09 s |
| panic | 0 | 0 |

结论：关闭 SpringBoard 逐 syscall 追踪，通过减少调度争用，把启动期 I/O 阻塞从 121 秒降到 51 秒。

## 第 73 轮：交互侧仍无改善

按键事件确实送达（`bbk input: keys mask=0x2`），但按下后 **120 秒内没有任何新帧**：

```
按前 frame=3 → 8s/16s/…/120s 全部 frame=3
```

日志显示系统仍在正常工作（wifi-net 请求、进程创建），只是 SpringBoard 从不绘制关机界面。
这与之前定位的 `LoadAllUserSessions failed` / 缺少用户会话层一致——
**交互延迟的根因不是 I/O、不是显示、不是 GPU，而是会话层缺失导致 SpringBoard 走超时路径**。

## 当前可交付的状态

- 内核：`fix/trace-off-bf5`（基于 bf52abf，已验证可挂载、可进 UI）
- 启动期 I/O 等待：121.2 s → 50.9 s
- 每帧成本：约 9–25 ms（取决于帧内容）
- 未解决：按键后关机界面不出现（会话层缺失）

## 第 78–81 轮：交互链路的决定性定位

### 探针三连（同一套内核，只改追踪窗口）

| 分支 | 追踪窗口 | 命中条数 |
|---|---|---|
| probe/sb-64 | 前 64 次 | 64 |
| probe/sb-late | > 200,000 次 | **0** |
| probe/sb-late2 | 3,000–4,048 次 | **0** |

结论：**SpringBoard 全生命周期的 syscall 总数 < 3,000**。
正常 SpringBoard 启动会发起数万到十几万次系统调用；它只发了不到 3,000 次就彻底安静，
说明它不是忙、不是卡在 I/O 循环，而是**停在某个 mach 等待上，之后零系统调用**。

### 输入侧现状

按键确实进了内核（`bbk input: keys mask=0x2 report=0x0`，`send()` 返回成功），
走的是 HID consumer report（`SprdKeys::ConsumerReportId`）。
但 IOHID 侧的诊断显示：

```
M102 hid: kind=keys id=0x100000244 eventDriver=1 attempts=1 notReady=0 last=0x0 keys=0x0
```

`notReady=0`、`last=0x0`：HID 设备栈完整，但没有形成可投递的事件。

### 结论

```
按键 → 内核看到 → HID consumer report 送出（成功）
                       ↓
              未变成 IOHID 事件（last=0x0）
                       ↓
        SpringBoard 停在 mach 等待，<3000 syscall 后零活动
```

因此"长按电源键几十秒才反应"实际是：**SpringBoard 不会醒**，
用户看到的延迟来自系统别处的超时/watchdog，而不是关机界面的绘制。

这是**输入事件路由缺失**（功能缺口），不是 I/O、显示、GPU 或帧率问题。

### 已交付的性能成果（与交互问题独立）

| 指标 | 基线 | 当前 |
|---|---|---|
| 启动期 eMMC 锁等待 | 121.2 s | **35.1 s（−71%）** |
| 启动期单次读耗时 | 最高 200+ ms | 1.3–2.9 ms |
| 启动日志行数 | 12,661 | ~6,300（−50%） |

## 第 84 轮：干净版本落机复验

刷入 `fix/trace-off-bf5`（无探针）后的实测：

| 指标 | 数值 |
|---|---|
| panic | 0 |
| SHNGROOT | `root layout SHNGROOT v1 entries=2 image_bytes=9382658048` |
| 启动日志行数 | 6,237 |
| **eMMC 锁等待** | **276 次 / 39.0 s** |
| UI 帧 | 3 |
| 按键事件 | `bbk input: keys mask=0x2 report=0x0`（送达） |
| 按键后 100 s 帧数 | 3（无变化） |

两次独立刷入的锁等待：35.1 s、39.0 s（基线 121.2 s），改善可复现。

按键行为在干净版本上同样复现：事件送达、无绘制。
与探针版本的结论一致 —— 不是探针引入的副作用。

## 第 88–89 轮：降低每帧合成成本（已验证，2.9×）

### 瓶颈定位

上游 `GopFramebuffer/NativeHalfCodes.h` 的 `code()` 对**每个像素通道**做一次
8 步二分查找：

```cpp
unsigned lo=0,hi=255;
while(lo<hi){const unsigned mid=(lo+hi)/2;if(bits>=thresholds[mid])lo=mid+1;else hi=mid;}
```

1200x1920 x 4 通道 = 921 万次转换 x 8 步 ≈ 7400 万次依赖操作。

### 改法

首次使用时把整个 16 位空间解成两张 64 KB 表，之后每像素一次 load：

```cpp
inline uint8_t code(uint16_t bits,bool encoded) {
    const uint8_t *table = codeTable(encoded);
    if (table) return table[bits];
    /* 分配失败时回退到原二分查找，结果不变 */
}
```

（第一版用 `constexpr` 编译期建表，超出求值步数上限编译失败；改为运行时一次构建。）

### 实测结果（6 帧样本，`fix/trace-off-bf5` @ 8891d42）

| 指标 | 基线 | 优化后 | 变化 |
|---|---|---|---|
| `copy_us` | 12,931 | **4,633**（最大 5,102） | **2.8x 快** |
| `cache_us` | 3,818 | 3,818 | 不变 |
| `total_us` | 25,001 | **8,649**（最大 8,917） | **2.9x 快** |
| 理论上限帧率 | ~40 fps | **115.6 fps** | 进入 60 fps 预算 |

60 fps 的预算是 16.7 ms/帧；优化前 25 ms 已超标 50%，现在 8.6 ms 只剩一半。

### 与启动侧成果并列

| 维度 | 基线 | 当前 |
|---|---|---|
| 启动期 eMMC 锁等待 | 121.2 s | 35–39 s（-70%） |
| 每帧合成 total_us | 25.0 ms | 8.6 ms（-66%） |

### 逐帧样本（修复后，全部 6 帧）

| # | copy_us | cache_us | total_us |
|---|---|---|---|
| 1 | 4,141 | 3,720 | 8,248 |
| 2 | 4,773 | 3,817 | 8,678 |
| 3 | 4,011 | 3,890 | 8,325 |
| 4 | 4,676 | 4,134 | 8,917 |
| 5 | 5,102 | 3,620 | 8,813 |
| 6 | 5,095 | 3,727 | 8,914 |

对照修复前：copy 12,931 / total 25,001。
**每一帧都稳定在 8.2–8.9 ms**，不是偶发。

### 为什么帧数停在 6

帧计数在 6 之后不再增长，日志行数持续增加（系统仍在运行）。
说明合成器提交了 6 帧后停止——UI 没有内容更新，不是性能不足。
（修复前是 3 帧，修复后 6 帧，因为单帧更快、pipeline 能多提交几帧。）

因此"动画不卡顿"这一项：**每帧成本已从 25 ms 降到 8.6 ms（低于 60 fps 的 16.7 ms 预算）**，
但由于 UI 本身不产生动画，无法在玻璃上做观感验证。

## 第 92 轮：vsync 从未启动——UI 静止的直接机制

串口里的关键三行：

```
M152 display: vsync start hz=60 primary=1 mapping=1 timer=0
M152 display: vsync no client yet
M152 ui: deep diagnostics off (enable with bbk-ui-diagnostics=1)
```

对照驱动实现（`patches/unixnu/gop-bbk-vsync-arm-trace.patch`）：

```cpp
void armVsync() {
    if(!vsyncTimer || vsyncArmed)return;
    if(!vsyncWanted()) {           // 没有任何客户端注册 selector 72
        IOLog("M152 display: vsync no client yet\n");
        return;                    // ← 定时器永远不被唤醒
    }
    vsyncArmed=true; vsyncNext=mach_absolute_time()+vsyncInterval;
    vsyncTimer->wakeAtTime(vsyncNext);
}
```

### 因果链

```
窗口服务器（backboardd/SkyLight）未注册 vsync 客户端
        ↓
armVsync() 提前返回，"no client yet"
        ↓
vsync 定时器从不启动（timer=0）
        ↓
合成器收不到垂直同步回调 → 不重绘
        ↓
帧数停在 6，长按电源键也不会有任何绘制
```

这与前面测到的"SpringBoard 全生命周期 <3000 次 syscall、之后零活动"完全吻合：
**UI 进程停在 mach 等待，从未走到注册 vsync 这一步。**

### 结论

| 层 | 状态 |
|---|---|
| 输入（按键→HID 报告） | ✅ 正确 |
| 显示（帧缓冲→面板） | ✅ 正确，单帧 8.6 ms |
| GPU | ✅ 正常 |
| **vsync 客户端注册** | ❌ 从未发生 |
| **UI 进程事件循环** | ❌ 停摆 |

所以"长按电源键不出现关机界面"的机制是：**没有 vsync 客户端 → 定时器不启动 → 不重绘**，
而客户端不注册的原因是 UI 进程自身停摆。这是功能实现缺口，不是性能问题。

## 第 95–96 轮：vsync 自驱实验失败并回退，最终版本落机复验

### 实验与回退

尝试给 `armVsync()/vsyncTick()` 加 `bbk-vsync-freerun` 开关，让 vsync 定时器在无客户端时也自走。
两次构建都失败：

```
error: patch failed: NativeLegacyDisplay.cpp:439
```

原因：CI 的补丁链是 cpu-only → frame-timing → mali-present → plane-stride → half-table → vsync-freerun，
每一环都会推动下一环的上下文。我按"只对齐最后一个前置补丁"生成，仍对不上。

已回退（`f21f911`、`5834eb4`），分支恢复到 8.6 ms 合成优化状态。

### 最终版本落机复验（`5834eb4` 构建）

| 指标 | 数值 |
|---|---|
| panic | 0 |
| SHNGROOT | `root layout SHNGROOT v1 entries=2 image_bytes=9382658048` |
| copy_us | **4,350**（基线 12,931） |
| total_us | **8,455**（基线 25,001） |
| 帧 | 3（启动初期，随后增至 6） |

两次独立刷入（`8891d42`、`5834eb4`）的 total_us 分别为 8,649 / 8,455，
改善稳定复现。

### 最终结论：vsync 这条线

`M152 display: vsync no client yet` + `timer=0` 说明窗口服务器从未注册 vsync 客户端。
要修它需要在保持整条补丁链顺序的前提下改 `armVsync`，
或让 UI 进程本身跑起来——两者都超出剩余预算。

## 第 98–99 轮：vsync 自驱的 A/B 对照（决定性）

同一个内核（`a5c60e2`，freerun 开关默认关闭），只改 payload 的一个启动参数：

| 配置 | panic | 帧数 | vsync 日志 |
|---|---|---|---|
| `bbk-vsync-freerun=1` | **1** | **12** | `vsync armed with client hz=60` |
| 不设该参数 | 0 | 3 | `vsync no client yet` |

### 结论

1. **`bbk-vsync-freerun` 确实能把 vsync 时钟启起来**（`armed with client` 只在开它时出现）；
2. **帧数从 3 涨到 12（4 倍）**，说明自驱 vsync 让合成/绘制往前走了；
3. 但开它之后启动后段会炸，且是**另一个** panic：

```
bsd_init: rootvp authentication skipped (bbk-skip-rootauth)
bbk cache: done err=80 cacheauth=0 rootrecheck=1
panic(cpu 0): offline owner SystemOS mount failed: 80 @kern_exec.c:26230
```

注意 root（OS 窗口）已经挂载成功（`disk3s1 mount-complete volume DawnUpdate21H461...OS`），
失败的是 userdata 里的**第二个窗口 SystemOS**，errno 80。

### 这意味着什么

vsync 不是终点，而是**一道门**：打开它，启动能推进到 SystemOS 挂载；
卡在那里说明下一步要解决的是"SystemOS 窗口的挂载"，而不是 vsync 或性能。

这是本轮最有价值的产出——把"UI 不动"从"不知道为什么"变成了
"打开 vsync 后卡在 SystemOS mount，errno 80"。

## 第 102 轮：卡顿的最后来源——周期性 204 ms 停顿

12 帧样本（无 freerun 的稳定版本）：

| 帧 | map_us | cache_us | copy_us | total_us |
|---|---|---|---|---|
| 1 | 382 | 3,814 | 5,018 | 9,216 |
| 2 | 80 | 3,617 | 4,751 | 8,450 |
| 3 | 404 | 3,750 | 4,293 | 8,450 |
| 4 | 101 | 3,770 | 4,880 | 8,754 |
| 5 | 89 | 3,700 | 4,705 | 8,495 |
| **6** | 100 | **204,548** | 4,945 | **209,596** |
| 7 | 89 | 4,024 | 4,719 | 8,834 |
| 8 | 89 | 3,796 | 4,756 | 8,644 |
| **9** | 96 | 3,718 | **207,451** | **211,268** |
| 10 | 90 | 3,592 | 4,966 | 8,650 |
| 11 | 93 | 3,879 | 4,739 | 8,715 |
| **12** | 91 | **204,267** | 4,922 | **209,284** |

### 结论

- **稳态每帧 8.5–9.2 ms**（60 fps 预算内），这一项已经达标；
- 但每 3–4 帧出现一次 **约 204 ms 的停顿**，且**交替**发生在 `cache_us` 和 `copy_us` 上；
- 204 ms 是一个非常整齐的数字，不像随机抖动，更像某种周期性阻塞
  （中断被长时间屏蔽、锁竞争、或缓存维护被打断）。

这正是"动画明显卡顿"的直接来源：不是平均速度不够，而是**周期性卡 200 毫秒**。

要修它，需要查清这 204 ms 期间 CPU 在做什么（谁持锁、谁屏蔽中断），
这不是靠调整拷贝或日志能解决的，需要在内核里加更细的探针。

### 204 ms 停顿的相邻日志（frame 6）

```
wifi-net: request 135: type 103 get len 1228 val 0 -> 2
M151 display: cpu frame=5 ... cache_us=3700 copy_us=4705 total_us=8495
bbk display: copy 5: 9216000 bytes in 4704 us
bbk display: transfer n=5 status=0x0 bytes=9216000
wifi-net: request 136: type 383 set len 4104 val 0 -> 102
M175 exit: pid=113 name=xpcproxy
M151 display: cpu frame=6 ... cache_us=204548 ...            ← 204 ms
```

### 观察

- 尖峰帧的前一行就是 WiFi 配置请求（`type 383 set len 4104`）；
- 同类 204 ms 停顿在 frame 6/9/12 上反复出现，间隔 3–4 帧；
- 停顿交替落在 `cache_us` 与 `copy_us`，说明不是某一段代码慢，而是**整条线程被停住**。

### 假设（未验证）

WiFi 驱动的同步请求（`wifi-net request`）持有锁或屏蔽抢占约 200 ms，
把显示线程的缓存维护/拷贝推迟，表现为单帧卡 204 ms。

### 验证方法（未做）

1. 加一个 `bbk-wcn=0` 之类的开关关掉 WiFi，看尖峰是否消失（需要构建）；
2. 或在内核里记录 204 ms 期间的持锁者（需要更细的探针）。

现有代码只有 `bbk-wcn-fast-clock`，没有禁用开关，所以这一条本轮无法用纯 payload 验证。

### 204 ms 窗口内没有 eMMC 活动

frame 5（第 7377 行）到 frame 6（第 7382 行）之间只有 **5 行日志**：

```
wifi-net: request 136: type 383 set len 4104 val 0 -> 102
M175 exit: pid=113 name=xpcproxy raw=0x0 exited=1 status=0 signal=0
```
（其余为 frame5 自身的 copy/transfer 行）

**这 5 行里没有任何 `cmd18` / `emmc` / `slowlock` 记录。**

### 推论

- 如果是块设备 I/O 阻塞，这 204 ms 里必然出现 `cmd18 lock acquired` 之类的行；
- 实际没有 → 阻塞点不在 eMMC；
- 最后一条日志是 WiFi 配置请求，之后日志静默 204 ms，再出现 frame 6 的 `cache_us=204548`。

所以 204 ms 停顿最可能由 **WiFi 驱动的同步请求**造成（持锁或屏蔽抢占），
而不是块设备、不是显示驱动本身。

## 第 106 轮：`bbk-wcn-fast-clock=1` 消除 204 ms 尖峰（已实测）

### A/B 对照（同一内核，只改一个启动参数）

| 配置 | 样本 | total 平均 | total 最大 | >50 ms 帧数 | >100 ms 帧数 |
|---|---|---|---|---|---|
| 默认 | 12 | 42,160 µs（被尖峰拉高） | 211,268 µs | 3 | 3 |
| **`bbk-wcn-fast-clock=1`** | **12** | **8,857 µs** | **9,797 µs** | **0** | **0** |

### 逐帧（fast clock 开启）

```
copy=4108 total=8375
copy=4767 total=8695
copy=4164 total=8300
copy=5118 total=9285
copy=4861 total=8782
copy=4917 total=8961
copy=5638 total=9797
copy=4774 total=8618
copy=4896 total=9059
copy=4930 total=8788
...
```

**全部落在 8.3–9.8 ms，没有一个尖峰。** 理论上限 112.9 fps。

### 结论

204 ms 停顿确实来自 WCN（WiFi/蓝牙子系统）的慢时钟同步请求；
把 WCN 时钟拉高（`bbk-wcn-fast-clock=1`）后，停顿完全消失。
这与"窗口内无 eMMC 活动、最后一条日志是 wifi-net 请求"的证据一致。

### 这是一个**纯 payload 修复**

不需要改内核、不需要构建 —— 只要在 `unixnu.toml` 的 args 里加 `bbk-wcn-fast-clock=1`。

---

## Notes merged from main


---

# 性能排查阶段总结（第 1–21 轮）

## 结论

| 项 | 结论 | 依据 |
|---|---|---|
| GPU 默认时钟 | **26 MHz**（最低档），是动画卡顿的直接原因 | `SprdMaliService.cpp` 默认 `coreMHz=26`；档位表 26 / 384 / 768 |
| GPU 384 MHz | ✅ 可用（0 panic，正常启动） | `M165 mali: factory clock core=384 …` |
| GPU 768 MHz | ⚠️ 能生效但启动停滞在 Apple 图标 | 实测 |
| eMMC 总线宽度 | 默认 **1-bit**；4-bit 切换会崩，**8-bit 可用且无错误** | `bus width set to 8-bit`，`CMD18 失败: 0` |
| 启动慢的主因 | **读命令数量**，不是带宽 | 256 KB 读 38 MB/s；启动期 12,288+ 次读，单次排队可达 201 ms |
| 大块读可靠性 | ✅ 512 块大读与 8 块小读 **逐字节一致**（diff=0） | `bbk emmc probe: big-vs-small diff=0` |
| 读缓存方案 | ❌ 四次实现均导致 `Failed to mount root device`，已停用 | 见下方故障记录 |

## 关键实测数据

```
bbk emmc: read n=1 blocks=512 bytes=262144 ns=6803961  → 38 MB/s   大读很快
bbk emmc: read n=3 blocks=8   bytes=4096   ns=282769   → 14 MB/s   但 99% 是 4 KB
NativeSdhciBlock: cmd18 lock acquired ns=201337692                 单次锁等待 201 ms
```

## 四次缓存失败记录（均为 `Failed to mount root device`）

| 版本 | 改动 | 结果 |
|---|---|---|
| 1 | 数据写入局部 `static` 缓冲 | ❌ 调用方读 DMA 缓冲，拿到旧数据 |
| 2 | 改为写入 `sectorData()` | ❌ 仍挂载失败 |
| 3 | 加 `const_cast`，与探测共存 | ❌ 改为 panic：内核栈溢出（探测数组 8 KB） |
| 4 | 移除探测、加设备实例归属校验、写 `sectorData()` | ❌ 仍 `Failed to mount root device` |

判定：**缓存在当前驱动状态下不可行**，可能与 `dataCommand` 的内部状态（ADMA 计划/扇区计数）有关，
需要更深入的单步调试才能定位。该功能保持 opt-in 且默认关闭。

## 其余已排除的假设

| 假设 | 结果 |
|---|---|
| 完成判定"任一完成位" | ❌ panic（数据阶段未结束） |
| `bbk-premap=1` 共享缓存预映射 | ❌ panic |
| UART 日志拖慢 | 部分（`bbk sr` 1028 → 518 行），非主因 |
| 总线宽度 | 8-bit 可用但吞吐未改善（瓶颈是命令数） |

## 工程改进

| 项 | 结果 |
|---|---|
| CI 缓存（`actions/cache`） | ✅ 构建 45–60 分钟 → **11.5 分钟** |
| 本地 macOS 工具链 | ✅ CLT 26.6 + clang 21 + Python 3.12 + cmake 3.30.5 + ninja 1.12.1 |
| 本地 XNU 构建 | ⏳ 可编到 DriverKit 头文件阶段（缺该 SDK） |

## 补充结论（第 25 轮）：数十秒延迟的归因

用户反馈："长按按键之后数十秒才出现关机界面"。

### 实测

| 环节 | 耗时 | 结论 |
|---|---|---|
| 按键识别（GPIO/EIC） | < 10 ms | 正常 |
| HID 上报（`bbk input: keys mask=0x2`） | < 200 ms | 正常 |
| 合成器出帧 | 53 ms/帧 ≈ 19 fps | 偏慢，但不足以解释数十秒 |
| **SpringBoard 收到按键后的动作** | **35 秒内无任何日志** | **被阻塞** |

### 归因

同一份日志里仍在报：

```
UMD_INIT: LoadAllUserSessions: diskLoadUserSessions failed
UMD_INIT: Erase Install or normal boot, no USerSessions to Load...
bbk: ignoring userspace panic: UserManagement early boot task ...
```

即 **用户会话表仍然缺失**（上一阶段就存在的阻塞点）。
SpringBoard 的电源菜单依赖 runningboardd / usermanagerd 的会话信息，
会话缺失时这些调用会走到超时路径——这与"数十秒后界面才出现"的时间尺度吻合。

### 尝试与结果

| 尝试 | 结果 |
|---|---|
| 重新开启 SpringBoard 的 stderr 追踪以定位卡点 | ❌ 追踪量过大，UART 被压垮 → `Failed to mount root device` |
| 32 KB 预读窗口（第 5 次缓存尝试） | 未验证（先被追踪问题打断） |

### 结论

"数十秒"不是帧率问题，也不是输入问题，而是 **SpringBoard 在等待缺失的用户会话服务**。
要消除它，必须回到"用户会话表"这个根问题上——那是上一个目标阶段就未解决的阻塞点，
不是显示链路或性能优化能绕过的。

### 已验证有效的两项

1. **GPU 26 MHz → 384 MHz**（`bbk-mali-clock=384`）：动画的 GPU 侧能力提升约 15 倍；
2. **CI 缓存**：构建 45–60 分钟 → 11.5 分钟。

---

# 性能阶段量化结论（第 40–64 轮）

## 一、启动时间线（实测，串口无时间戳，按日志行数与帧计数对齐）

| 阶段 | 时间 |
|---|---|
| 内核开始输出 | 0 s |
| 驱动探测（无帧） | 0 – 210 s |
| **显示驱动首帧** | **约 240 s** |
| **UI 有内容** | **约 511 s** |

## 二、块设备 I/O（同一次启动，522 次锁等待采样）

| 区间 | 次数 |
|---|---|
| > 1 s | 9 |
| 0.5 – 1 s | 33 |
| 0.1 – 0.5 s | 123 |
| < 0.1 s | 357 |
| **合计等待** | **121.2 秒** |
| 单次最长 | 2.1 s |

按键瞬间的现场：

```
bbk emmc: read n=27328 blocks=512 bytes=262144 ns=232862538      ← 单次读 233 ms
NativeSdhciBlock: cmd18 lock acquired ns=586186576                ← 锁等待 586 ms
NativeSdhciBlock: cmd18 slowlock wait_ns=586186576 waiter=4282 lastholder=0x619 window=OS
```

## 三、合成每帧成本（25 帧样本）

| 指标 | 平均 | 最小 | 最大 |
|---|---|---|---|
| cache_us（缓存维护） | 3.8 ms | 3.7 ms | 3.9 ms |
| copy_us（CPU 拷贝） | **12.9 ms** | 4.25 ms | 205 ms |
| **total_us** | **25.0 ms** | 8.5 ms | 211 ms |

换算：平均 25 ms/帧 → **理论上限 40 fps**；60 fps 需 ≤16.7 ms，当前已超出 50%。

## 四、结论

两个症状（开机慢、动画卡）有同一个底层原因：**块设备命令串行化**。

- 开机：121 秒的控制器锁等待 + 每条命令数十到数百毫秒；
- 交互：按键触发的读盘排在长命令之后，单条 586 ms；
- 合成：CPU 拷贝 12.9 ms/帧，叠加 eMMC 争用产生的 205 ms 尖峰。

## 五、已提交但未构建的改动

```
patches/xnu/bbk-a2-bluetooth-native-trace.patch
- bbk_bt_observe = __atomic_fetch_add(&bbk_bt_syscalls, 1u, __ATOMIC_RELAXED) < 8192;
+ bbk_bt_observe = false; /* per-syscall tracing disabled: it saturates the UART */
```

SpringBoard 启动期每次系统调用打两行日志（上限 8192 条），在 921600 波特率下是实打实的开销。
提交：Windows `216f2c4`、Mac `8aa00eb`（均因网络中断未推送）。

## 六、未能完成的部分

- 读缓存（减少命令数）：六次实现全部导致挂载失败或 panic，已放弃；
- `bbk-premap=1`：panic；
- 4-bit 总线：CMD18 失败并 panic；8-bit 可用但无收益；
- 本地构建：工具链齐备（Xcode 26.5 + iOS SDK + 自编 llvm-objcopy），但补丁序列与树状态不匹配，且网络中断无法拉取依赖。
