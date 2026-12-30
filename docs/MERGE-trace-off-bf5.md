# fix/trace-off-bf5 合并说明

## 分支关系

```
bf52abf  ← 已验证可挂载 root 的基线（内核构建时间戳 Sat Dec 5 13:04:45 UTC 2026 对应）
  └─ fix/trace-off-bf5   只加一处改动
       └─ probe/sb-64       探针：前 64 次 syscall
       └─ probe/sb-late     探针：>200000（未触发）
       └─ probe/sb-late2    探针：3000-4048（未触发）
```

## 相对基线的唯一改动

`patches/xnu/bbk-a2-bluetooth-native-trace.patch`：

```c
- bbk_bt_observe = __atomic_fetch_add(&bbk_bt_syscalls, 1u, __ATOMIC_RELAXED) < 8192;
+ bbk_bt_observe = false; /* per-syscall tracing disabled: it saturates the UART */
```

## 为什么不能基于当前 main

`main` 上的 `ad70816` / `0c7b848` / `893664e` 编出的内核**都无法挂载 root**：

```
NativeSdhciBlock: root layout SHNGROOT v1 entries=2 image_bytes=9382658048   ← 清单能读
panic(cpu 0): Failed to mount root device @IOKitBSDInit.cpp:984              ← 随后失败
```

同一份 `userdata-kb.img`，只有 `bf52abf` 这一系的内核能挂载。
`1aea19d` 甚至无法编译（`bbkStart` 未声明）。

所以合并方向应是：**用 `bf52abf` 替换 main 的内核谱系**，而不是把改动 cherry-pick 到 main。

## 验证方法（可复现）

1. 构建：`steps=kernel payload`，分支 `fix/trace-off-bf5`；
2. 刷入：`spd_dump write_part boot <boot.bin>`（userdata 无需重刷，已验证）；
3. 期望串口出现：
   ```
   NativeSdhciBlock: root layout SHNGROOT v1 entries=2 image_bytes=9382658048
   UMD_INIT: Found DiskNode: disk5s2 within the Container
   M93 exec-ok: pid=31 name=SpringBoard cdhash_err=0
   M151 display: cpu frame=1 ...
   ```
4. 期望指标：panic=0、UI 出帧、启动期 eMMC 锁等待约 35 s（基线 121 s）。

## 回滚

刷回 `build/diag/m461-good/boot.bin`（sha256 `B5B621F6…`）即可，
userdata 不需要动。

## 遗留问题（未解决）

- `M102 hid: ... eventDriver=1 notReady=0 last=0x0 keys=0x0`：按键送出的 consumer report 未形成 IOHID 事件；
- SpringBoard(31) 与 backboardd(65) 均未崩溃，但各自 <3000 次 syscall 后完全静默；
- `IOHIDEventServiceUserClient` 存在，说明事件服务客户端已打开，问题在更上层的事件投递或显示事务。

这一层需要设备端调试（lldb 附加 SpringBoard）才能继续，
不在性能调优范围内。
