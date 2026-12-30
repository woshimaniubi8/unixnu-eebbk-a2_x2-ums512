# HANDOFF 2026-12-13 — keybagd / systembag 分析

## 设备现状

- `build/diag/m992-persist/boot.bin`：8 GiB RamBlock store（m991 用 `data-reset=1` 重置过，
  m992 已去掉 `data-reset`），m978 marker-删除内核，keybag stash 默认关闭。
- 串口：`bbk data: persist mode=2 window ... 8192 MiB`，`STARTING EARLYBOOT SETUP`，
  `SpringBoard` frame=1；设备在 Hello，长抓包 `m993-wait` 开着。

## 本轮排除的 keybag 方向

1. **空 `systembag.kb`**：`bbk-a2-owner-data-keybag.patch` 现在会在 RamBlock 后端
   也写 `keybags/systembag.kb`（相对路径），但日志里出现的是
   `/private/var//private/var/keybags/systembag.kb`（旧 m984 的全路径残留），
   且 `MKB_INIT` 仍报 `Failed to validate keybag file: -1, 0`，空 plist 不被接受。
2. **AKS selector 135**（Enhanced-APFS keybag cookie）直接返回成功：
   m989 启动即 `offline owner SystemOS mount failed: 80` panic，已回退。
3. **`PongVolatileSoftwareKeybag` 挂到 events 服务**：m981 能启动，但 keybag 行为不变。
4. **marker 删除**：m978 内核已包含，`unlink1` 版本可编译；当前 m992 使用它。

## keybagd 二进制线索（`Y:\tmp\a2_x2-ios\ipsw\os-raw\usr\libexec\keybagd`）

字符串里有：

- `KBLoadSystemKeyBag` / `KBSaveSystemBagHandle`
- `Saving SystemBag with NO EFFACEABLE ROLL`
- `Saving SystemBag with EFFACEABLE ROLL`
- `KBUpdateKeyBag` / `failed to open ondisk keybag, failing UpdateKeyBag`
- `dt = %d, bootarg = %d`（我们的日志是 `dt = 1, bootarg = 1`）
- `Retrieved keybag Cookie from AKS, setting in APFS volume`
- `aks_set_keybag_for_volume_with_cookie ...`
- `MKBDeviceSupportsEnhancedAPFS`

说明 `MKB_INIT` 走的是 **load → update** 路径，而不是创建新 systembag：
`KBLoadSystemKeyBag` 失败后进入 `UpdateKeyBag`，没有走到
`KBSaveSystemBagHandle`。要让 `keybagd` 真正保存一个新 systembag，需要让它
认为现有 on-disk keybag 是一个可更新的有效 bag，或者让它走
“NO EFFACEABLE ROLL” 的新建分支。

## 下一步

1. 抓用户完成激活时的 `keybagd` 日志（m993-wait），确认是否调用
   `KBSaveSystemBagHandle` / `Saving SystemBag with NO EFFACEABLE ROLL`。
2. 若仍然只走 `UpdateKeyBag`：在 `bbk-a2-owner-data-keybag.patch` 里写一个
   **最小的有效 systembag plist**（需要 `KeyBagVersion`/`KeyBagUUID`/`KeyBagKeys`
   结构），或让 `keybagd` 以 `-create` 模式运行（需要 launchd job 覆盖）。
3. 不再尝试 selector 135 直接成功、空 plist、events 属性这三种已排除方向。

## 不要做

- 不要再给 AKS 未实现的 selector 返回成功；m989 已证明会让 SystemOS mount 失败。
- 不要刷真实 Data 卷做测试（`/.b/8` 全量拷贝会卡死）。
- 不要给内核做字符串二进制补丁（UniXNU loader 会 `Load Error`）。
