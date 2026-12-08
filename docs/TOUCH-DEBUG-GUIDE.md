# 触摸排查手册（1h190 / GT9xx）

> 当前设备已刷入**原始触摸代码**（提交 `b5f822d` 的状态），可在此基线上自由试验。

## 一、代码位置

| 文件 | 作用 | 关键函数 |
|---|---|---|
| `drivers/SprdPlatform/SprdPlatform.cpp` | 平台驱动：I2C 初始化、触摸识别、触点读取 | `prepare()` / `identifyTouch()` / `recoverTouchReset()` / `readTouch()` |
| `drivers/SprdPlatform/SprdTouchPins.h` | 触摸的复位/中断/引脚复用 | `TouchPins::resetToAddress14()` |
| `drivers/SprdPlatform/SprdBus.h` | ADI / GPIO / I2C 的寄存器协议 | `I2c::message()` / `readRegister()` |
| `drivers/SprdInput/NativeHidInput.cpp` | HID 设备（按键 + 触摸） | `start()` / `send()` |

## 二、原厂参考值（来自 `analysis/extracted/boot/boot-appended.dts`）

```dts
i2c3 = "/soc/ap-apb/i2c@70600000";          // 触摸所在总线
gpio@32070000 { phandle = <0x22>; };        // 触摸复位/中断所在 GPIO 控制器

gt9xx@14 {
    compatible = "goodix,gt9xx";
    reg = <0x14>;                            // I2C 地址（INT 高时）；INT 低时为 0x5D
    reset-gpios = <0x22 0x91 0>;             // GPIO145
    irq-gpios   = <0x22 0x90 0>;             // GPIO144
    vdd_ana-supply = <0x27>;                 // LDO_VDD28，regulator-always-on
    touchscreen-size-x = <0x4b0>;            // 1200
    touchscreen-size-y = <0x780>;            // 1920
};
```

## 三、日志判读表

| 日志 | 含义 |
|---|---|
| `bbk touch: Goodix@14 status=0 id=39 31 31 …` | **正常**：读到 "911"，GT9xx 应答 |
| `bbk touch: Goodix@14 status=0 id=00 00 00 00` | **幻影 ACK**：bus3 基址错误（`0x60000000` 不是 I2C 控制器） |
| `bbk touch: Goodix@14 status=-2` | **Timeout**：总线卡死在 BUSY（SCL 被拉低/悬空） |
| `bbk touch: Goodix@14 status=-4` | **NACK**：总线正常，但该地址无器件 |
| `M105 touch: factory reset result=0` | 复位脉冲执行成功 |
| `M105 touch: factory reset result=-1` | 被 `owned` 标志挡住（函数只允许执行一次） |
| `bbk input: touch HID published kind=1` | **触摸设备已发布**（成功的标志） |

## 四、I2C 状态字（`st`）含义

来自 `I2c::message()` 的轮询：

| 位 | 含义 | 正常值 |
|---|---|---|
| bit0 | BUSY | 成功/NACK 时应为 0 |
| bit1 | NACK | NACK 时为 1 |
| bit2 | DONE | 完成时为 1 |

实测对照：

```
成功（bus4 充电器）: st=0x21022c   bit0=0 bit2=1
NACK（bus4 空地址）: st=0x210406   bit1=1 bit2=1
超时（bus3）      : st=0x14401    bit0=1 bit2=0   ← 卡死
```

## 五、我试过且**无效**的改动（供参考，避免重复）

1. I2C 基址改为 `0x70600000`（消除了幻影 ACK，但变成 Timeout）
2. 复位门控改为无条件执行
3. 复位 GPIO 改用 `gpio@32070000`
4. 移除 `owned` 守卫
5. 总线速率 400k → 100k
6. 打开内部上拉
7. GPIO 9 脉冲总线恢复
8. 打开 AP_APB 全部 16 个时钟门
9. 传输超时 50ms → 200ms
10. 面板区 25 个 pad 全部复用为 func1
11. 探测 GT9xx 备用地址 `0x5D`

**结论：全部无效，`st` 始终 BUSY。**

## 六、当前怀疑

在"复位确实执行、基址正确、引脚复用通过"的前提下仍 BUSY，
最可能是**排线开路导致信号与上拉同时中断**（该板 pad 上拉位全为 0，依赖面板侧上拉）。

## 七、快速试验方法

改完代码后：

```powershell
# 1. 提交并触发 CI
cd D:\PROJECT\a2_x2-ios\_publish
git add -A; git commit -m "你的说明"; git push origin fix/trace-off-bf5

# 2. 派发构建（token 用 git credential fill 取）
# 3. 等构建完成，下载 payload artifact，用 pack_boot2.py 打包
# 4. spd_dump 刷入（power+vol_down 13.5 秒进 FDL）
# 5. capture.py 抓 COM14 日志
```

参考脚本都在 `build/diag/` 下（`pack_boot2.py`、`m514_args2.py`、`m461-good/capture.py`）。
