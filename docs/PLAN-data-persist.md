# 持久化 Data 卷（bbk-data-persist）实施方案

用户已确认：**userdata 分区尾部可以占用约 1 GiB**。

## 背景（已查证）

- UniXNU 官方机制见 `UniXNU-main/docs/concepts/userdata.md`：
  "The persistent store serves the disk from a window at the end of the userdata partition.
   Writes use forced unit access … `data-persist=2` opens it for writes."
- 该实现**不在核心仓库**：`UniXNU/UniXNU` 全树只有设备记录文档提到它；
  `hxzbaka/UniXNU-Unisoc` 是空壳；`hxzbaka/UniXNU-t610yp` 是 iOS 16 / XNU 8796 的另一套移植。
- 它属于**设备侧存储驱动**；本设备对应 `drivers/SdhciBlock/NativeSdhciBlock.cpp`。
- 现状：`/private/var` 被 userspace 挂 256 MB tmpfs 覆盖，每启重建 2.2 万文件（≈150 s），
  会话/激活/设置状态全部丢失。这是 ① 与 ② 的共同根因。

## 三步实现

1. **窗口**：`NativeSdhciBlock` 在 userdata 尾部划出窗口
   - 位置：`userdataFirstLba + userdataBlocks - reserveBlocks`，默认 1 GiB（可 boot-arg 调）
   - 必须避开 SHNGROOT 根镜像与 `log-reserve`（默认 1024 MiB）
   - 暴露 raw 读写：`persistRead(lba, buf, blocks)` / `persistWrite(...)`，写用 FUA（CMD23+CMD25 已是写穿路径）
2. **页存储**：把 Data ram block 的"内存页"换成"页号 → 窗口偏移"的持久存储
   - 读：命中即从窗口读；未命中回落 seed（零页/种子页）
   - 写：直接写窗口（FUA），并更新内存缓存
   - 入口：`native_ram_block_volume_seed()` 那条路（`XNU_NATIVE_RAM_BLOCK`）
3. **开关**：`bbk-data-persist=2`（对齐官方 `sheng-data-persist=2`）
   - `0`/缺省：保持现有 RAM 行为
   - `1`：只读校验
   - `2`：可写持久

## 验证

- 串口：`bbk data: persist window lba=… blocks=… reserve=…`、`persist write ok`、`persist read hit`
- 功能：写入 `/private/var/...` 后断电重启，文件仍在 → 设置/激活/会话跨重启
- 连带：tmpfs 重建（150 s）应消失，启动回到 ~230 s 以内

## 回滚

`bbk-data-persist=0` 即回到当前行为；窗口不写时不影响现有 SHNGROOT 窗口。
