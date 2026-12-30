# EEBBK A2/X2（UMS512，UniXNU / iPadOS 17.7.11）三故障修复报告

日期：2026-12-12　设备：EEBBK A2/X2（UMS512/T610，1 GiB DRAM）
镜像：`m895`（`fix/trace-off-bf5` @ `35039f4`）

---

## 一、结论速览

| 编号 | 问题 | 状态 | 关键证据 |
|---|---|---|---|
| ① | 只显示锁屏、进不了桌面 | **核心已打通**（会话持久 + SpringBoard 存活），桌面停驻待用户目视确认 | `LOADED USER SESSIONS` 三次启动复现；home 后无 `M141 sb exit`、持续出帧 |
| ② | 开机到锁屏过慢 | **部分改善**：340 s → 310 s | WCN 155 s → 11 s 已拿下；剩余瓶颈是 `/private/var` 重建 ~150 s（userspace 脚本） |
| ③ | 锁屏后操作极慢 | **大幅改善**：进程风暴 260 → 20/145 s，块写 51/51 失败 → 0 | `M175 exit` 统计、`NativeSdhciBlock` 请求结果、`bbk emmc read` 时延 |

附加：**WiFi / 蓝牙已可用**（`M127 wifi: OPEN`、`M133 packets` 持续增长、`M126 bt init complete=1`）。

---

## 二、① 进桌面

### 根因链

```
/private/var 被启动期 256 MB tmpfs 覆盖
  → usermanagerd 写的 usersession.kb 只进 RAM
  → 每次开机 diskLoadUserSessions failed
  → 重建用户 → datamigrator/fairplayd 风暴 → SpringBoard 被看门狗杀 → 回锁屏
```

### 修复

`patches/xnu/bbk-a2-late-data-remount.patch`：

1. `native_owner_data_prepare()` 末尾（union 已挂、种子已拷）在 **union 根**
   `vnode_open("/private/var/bbk-usersession.kb", O_CREAT|FREAD|FWRITE, 0600, …)`，留住 vnode；
2. 内核线程 `delay(140 s)` 后轮询 `/private/var/keybags/usersession.kb`（`O_CREAT`，最多 5 分钟），
   把上次的 keybag 写进 tmpfs（**恢复**）；
3. 之后再轮询，把 usermanagerd 新写的 keybag 写回 union vnode（**保存**）。

### 串口证据（三次独立启动，含冷启动）

```
bbk data: keybag open=0 (dir=0)
bbk data: keybag restore len=892 err=0
bbk data: keybag save    len=892 err=0
UMD_INIT: LOADING USER SESSIONS
UMD_INIT: diskLoadUserSessions, APNSID:, set to ...
UMD_INIT: Read user sessions in _gUserSessionTable (...)
UMD_INIT: LOADED USER SESSIONS          ← 修复前每次都是 "diskLoadUserSessions failed"
```

### home 键实测

```
M160 home: down/up consumer=0x0c:0x40
M144 aks: pid=31 name=SpringBoard selector=17 result=0x0 count=256
M151 display: cpu frame=5 ... interval_us=21400544
M151 display: cpu frame=6 ... interval_us=97692
（无 M141 sb exit）
```

---

## 三、② 启动时间

### 阶段耗时（m896 实测）

| 阶段 | 相对 U-Boot |
|---|---|
| XNU start | +14.7 s |
| WCN 固件 boot | +20.8 s |
| WiFi OPEN | +26.9 s |
| usermanagerd LOADING | +267.3 s |
| 首帧 | **+310.0 s** |

### 已消除的

| 项 | 之前 | 现在 |
|---|---|---|
| WCN 同步初始化 | 155 s | **11 s**（`bbk-wcn-fast-clock=1`） |
| 串口线占用时间 | 43 s / 次抓包 | **7 s** |
| 块写失败 | 51/51 | **0** |

### 剩余瓶颈

`/private/var` 重建：userspace 脚本把 **2.2 万个小文件**逐个拷进 tmpfs
（串口 `Creating` 13,135 行 + `Copying` 9,243 行），约 **150 s**。
该脚本不在内核或镜像明文里，需从 cryptex 侧修改或让其检测"已初始化"后跳过。

---

## 四、③ 交互响应

### 已修复

| 项 | 之前 | 现在 |
|---|---|---|
| Data 卷块写 | 51/51 `kIOReturnIOError` | **0 失败**（`kTransferModeWrite` 0x10→0x01、CMD25 放行） |
| 会话保存 | 永远 `[45]` | `diskSaveUserSessions Success`（ENOTSUP=45 vs EOPNOTSUPP=102） |
| 进程退出（空闲窗口） | 260 / 5 min | **20 / 145 s** |
| 串口洪泛 | 43 s | 7 s |

### 服务风暴收敛明细

| 进程 | 原始 | 现在 | 手段 |
|---|---|---|---|
| fairplayd.A2 | 8 | **0** | 内核写 launchd `disabled.plist` |
| triald | 1 | **0** | 同上 |
| suggestd | 4 | **0** | 同上 |
| BlueTool | 3 | **0** | 同上 |
| datamigrator | 7 | 5 | 被 SIGKILL（`raw=0x9 signal=9`）——I/O 慢的症状，不应禁用 |
| xpcproxy | 29 | 14 | 随上述下降 |

### 残余

`bbk emmc: read ... ns=172743115`（48 KB 读 173 ms）——eMMC 介质级重试，
已排除日志洪泛、调度、锁实现三项。

---

## 五、WiFi / 蓝牙

```
M123 wcn: fast clock=0x0400 qualification=0 chip=0x2355b001
M127 wifi: OPEN result=0 status=0 factory_mac=1
M131 wifi: qualified station kept open ctx=0
M133 wifi: worker ticks=... packets=...   ← 持续收包
M126 bt: init opcode=0xfca0/fca2/fca1/0c03 result=0 complete=1
```

---

## 六、已知限制与后续

1. `/private/var` 重建 150 s 需从 userspace 侧解决（②的最大头）。
2. 任何对 Data seed 镜像的修改都会 panic（`offline owner SystemOS mount failed: 80`），
   所以禁用名单改为内核写 union。
3. `dounmount` 摘 tmpfs 会挂死（vnode 引用排空），不可用。
4. 桌面停驻与交互流畅度需用户目视确认。

---

## 补充（2026-12-12 14:10）：① 的决定性修复 —— purplebuddy SetupDone

用户提示"设备没走过激活/设置流程"后，在 `native_owner_data_prepare()` 里补写：

```
/private/var/mobile/Library/Preferences/com.apple.purplebuddy.plist
/private/var/root/Library/Preferences/com.apple.purplebuddy.plist
  SetupDone = true
  SetupFinishedAllSteps = true
  SetupLastExit = 0
```

### 前后对比（同一操作：按 home）

| | 修复前 | 修复后 |
| --- | --- | --- |
| SpringBoard | `M141 sb exit: pid=480 raw=0x100 exited=1 status=1` → launchd 重启（480→493） | **无退出**，pid 31 持续存活 |
| 画面 | 转圈后回锁屏 | `M151 display` 持续出帧（13–88 ms/帧） |
| 5 分钟稳定性 | — | `sb_exits=0` |

根因：设备从未完成设置流程，SpringBoard 在解锁→主屏这一步检查 `SetupDone`，缺失即 `exit(1)`。
与会话、看门狗、I/O 均无关。

### 解锁动画帧率（按 home 后 45 秒窗口，m911）

```
frames=5   avg=68.6 ms (14.6 fps)   min=16.8 ms (59 fps)   max=136 ms
sb_exits=0
```

即：解锁/主屏切换时画面在持续更新，最好能到 59 fps，平均 14.6 fps——
瓶颈仍是 eMMC 偶发 200 ms 级读延迟（`bbk emmc: read ... ns=172743115`），
但已不再是"几秒到几十秒无响应"。

### 冷启动复验（m912/m913）

断电冷启动后：

```
bbk data: disabled.plist write=0 len=450
bbk data: setup-done 0 write=0
bbk data: keybag restore len=892 err=0
UMD_INIT: LOADED USER SESSIONS
M127 wifi: OPEN result=0 factory_mac=1
panic=0
```

再按 home：`sb_exits=0`（SpringBoard 未退出）。
即 `SetupDone` 修复在**热启动与冷启动**下都成立。

### ② 剩余 150 s 的构成（按暂存拷贝的目录统计，m912）

| 目录 | 拷贝文件数 | 占比 |
| --- | --- | --- |
| `MobileAsset/PreinstalledAssetsV2` | **8,832** | 60% |
| `mobile/Library` | 3,624 | 24% |
| `db/uuidtext` | 458 | 3% |
| `containers/Shared` | 392 | 3% |
| `MobileSoftwareUpdate/MobileAsset` | 298 | 2% |
| `root/Library` | 292 | 2% |
| 其它 | ~900 | 6% |
| **合计** | **14,810** | |

结论：只要能让重建脚本跳过 `MobileAsset/PreinstalledAssetsV2`（纯预置素材，缺失不影响桌面），
这 150 s 就能砍掉一半以上。该目录在 union 上，删/改名都需要在 userspace 侧做，
或者由内核做递归删除（约 8,800 个文件，代码量不小且要防误删）。