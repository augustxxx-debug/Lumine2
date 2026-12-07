# Fork 说明：单机采集与键鼠注入链路改造

本 fork 只改两件事：**怎么拿到画面**、**怎么送键鼠**。模型、SASH 记忆、动作协议、提示词、server 全部保持上游原样，便于后续跟上游合并。

- 上游：`LumineResearch/Lumine2`
- 本 fork：`augustxxx-debug/Lumine2`
- 分支：`feat/driver-input-hdmi-capture`
- 目标环境：单台 Windows 笔记本（Razer Blade 16 / RTX 5090 Laptop 24GB），游戏、client、server 同机
- 目标场景：MMORPG PVE 组队副本（AI 陪玩，非竞技代打）
- 硬约束：不买采集卡、不改游戏客户端、不读游戏内存

---

## 1. 结论先行：威胁模型决定方案

反作弊检测的不是"截屏频率高"，而是**可归因的信号**：

1. 有一个进程在向系统索要游戏画面；
2. 有输入事件带着注入标记进入游戏。

Windows 会给每一个 `SendInput` 事件打上 `LLKHF_INJECTED`（`KBDLLHOOKSTRUCT.flags`，文档明写），游戏不用猜就知道这不是人手按的。而截屏侧，不管是 GDI、WGC 还是 DXGI，都绕不开一个事实：**读取者就是本机的一个进程**。换更快的采集 API 不会让读取者消失，只会换个名字。

因此本 fork 的选择是：

| 环节 | 上游做法 | 本 fork 做法 | 意图 |
|---|---|---|---|
| 采集 | Windows Graphics Capture（窗口/监视器合成会话） | **DXGI Desktop Duplication**（显示器输出复制） | 拿到的是 GPU 真正扫描输出的画面（等价云游戏的采集路径），不开针对游戏窗口的截屏会话 |
| 注入 | `SendInput` | **Interception 内核 filter driver** | 事件不再带注入标记，对游戏呈现为普通键盘设备 |

仍然存在的可归因面，必须在部署时接受（不掩饰）：

- Python 进程本身仍在同一台机器上运行；
- Interception 驱动是知名软件，Vanguard 与部分 EAC 版本会**直接拒绝启动游戏**；
- Win11 加载测试签名驱动需要开测试模式（桌面出现水印）。

MMORPG PVE 的反作弊强度远低于竞技游戏，上述风险可接受；如果换到竞技游戏，这套方案不成立，需要另一套威胁模型。

---

## 2. 后端矩阵

采集（`--capture-backend`）：

| 名字 | 实现 | 需要 | 焦点守护 | 说明 |
|---|---|---|---|---|
| `wgc` | `windows-capture`（WGC） | 无 | 是 | 上游默认，保持兼容 |
| `dxgi` | `bettercam`（IDXGIOutputDuplication） | `pip install bettercam` | 是 | **单机推荐**；检测全黑帧并报错，避免把黑屏喂给模型 |
| `ffmpeg` | ffmpeg 子进程 | ffmpeg 二进制 | 否 | 采集卡 / `udp://` / `rtsp://` / 文件 / 合成源；跨机与自检用 |

`ffmpeg` 的别名：`hdmi`、`stream`、`capture-card`。

输入（`--input-backend`）：

| 名字 | 实现 | 需要 | 说明 |
|---|---|---|---|
| `sendinput` | `user32!SendInput` | 无 | 上游默认；事件带 `LLKHF_INJECTED` |
| `interception` | Interception 驱动 | 驱动 + `interception-python` | **单机推荐**；无注入标记 |
| `kmbox` | KMBox Net 硬件 HID | 硬件盒子 | **ACE / Vanguard 等内核反作弊下的首选**；无需驱动、无需测试模式，游戏看到的是真 USB 设备 |

`interception` 的别名：`driver`；`kmbox` 的别名：`hardware`、`hid`。

### 关于硬件 HID 的更正

本文档早先写过"kmbox 本机不采用"——那个判断的理由是"用户只说了不要采集卡"，不是"硬件 HID 不适用"。这两件事必须分开：

| 载体 | ACE / Vanguard 视角 | 结论 |
|---|---|---|
| `sendinput` | 事件带 `LLKHF_INJECTED` | 不可用 |
| `interception` | 需要测试签名模式；**ACE 检测到测试签名会直接拒绝运行或风控**；驱动本身可被枚举 | 不建议用于 ACE 游戏 |
| `kmbox` | 真 USB HID 设备，无注入标记，raw input 与光标位移一致 | **首选** |

结论：**如果目标游戏用 ACE，就必须上硬件 HID；Interception 在这个场景里比它想解决的问题更危险。** 如果游戏是普通 MMORPG（无内核反作弊），`interception` 够用且零硬件。

---

## 3. 怎么跑

单机推荐配置（DXGI 采集 + Interception 注入）：

```powershell
lumine2-client --game genshin_impact_cn --process-name GenshinImpact.exe `
  --capture-backend dxgi --capture-device-index 0 `
  --input-backend interception
```

同样的设置可以固化在 `client/config.json`（CLI 参数优先）：

```json
"runtime": {
  "capture": {"backend": "dxgi"},
  "input": {"backend": "interception"},
  "focus": "auto"
}
```

`focus: auto` 的含义：采集源读本机桌面（`wgc`/`dxgi`）时守护前台窗口；读外部信号（`ffmpeg`）时把焦点策略整个关掉，允许玩家随时切窗口，且动作连续性不会因为失焦而中断。

采集链路自检（不需要游戏，不需要硬件）：

```powershell
# 列出 ffmpeg 能打开的采集设备
lumine2-client --list-capture-devices

# 用合成源验证解码管线（应立刻开始出帧，Ctrl+F12 停止）
lumine2-client --game <game> --capture-backend ffmpeg `
  --capture-input-format lavfi --capture-device "testsrc2=size=1280x720:rate=30"
```

---

## 4. Interception 驱动部署

1. 下载 https://github.com/oblitum/Interception/releases ，管理员运行 `install-interception.exe`，重启。
2. `pip install interception-python`。
3. Win11 若加载失败：管理员执行
   ```
   bcdedit /set testsigning on
   ```
   重启（桌面右下角出现"测试模式"水印）。
4. 验证：`python -c "from interception import Interception; c=Interception(); print(c.valid)"` 应为 `True`。
5. 回滚：`bcdedit /set testsigning off` 后重启，再卸载驱动。

启动日志会打印实际选中的后端与焦点策略，例如：

```
Input backend: interception
Capture backend: dxgi output=0 device=0 full-output fps<=60; focus policy: enforce
```

---

## 5. 鼠标轨迹（可选，默认关闭）

上游每个 33ms slice 发送**一次**相对移动，位移量精确等于模型输出。这是整条链路里最像机器的特征：人手不会每 33ms 跳一次、跳一个整数像素、方向笔直、速度恒定。

`--motion human` 把一次 slice 的位移拆成 6–11 次子移动，沿带曲率的贝塞尔路径、按"慢-快-慢"速度曲线分布，加 ±2px 抖动（抖动只作用在中间点，终点精确落位，保证不漂准），总耗时控制在 slice 时长的 55% 以内。`--motion flick` 是"甩枪"变体：起步快、尾巴长。

```powershell
lumine2-client ... --motion human --motion-seed 42
```

默认 `off`，与上游完全一致——因为开启会改变时序，影响 benchmark 的可比性。`--motion-seed` 让轨迹可复现，便于回放日志。

## 6. ACE 环境怎么做（分层对策）

| 层 | ACE 看什么 | 本 fork 的对策 | 残余风险 |
|---|---|---|---|
| 环境 | 测试签名模式、调试器、可疑/被拉黑驱动 | 不开测试签名 → 因此**不用** Interception，改用硬件 HID | 低 |
| 进程 | 注入游戏的 DLL、读取游戏内存、已知外挂特征 | 不注入、不读内存、只复制显示器输出（与录屏/直播同类） | 中：Python 进程仍在同机 |
| 输入 | 注入标记、轨迹形状、节奏规律 | 硬件 HID + 贝塞尔轨迹 + 抖动 + 随机间隔 | 低到中 |
| 行为 | 24 小时在线、固定路线、无社交、毫秒级重复技能循环 | 人为接管、换路线、聊天 | **高，代码解决不了** |

必须说清的边界：本 fork 不做**欺骗性伪装**——不伪造设备 VID/PID、不隐藏或伪装驱动、不注入游戏进程、不改游戏内存。上面每一层都是"让输入真的像人、让采集真的不碰游戏"，而不是"骗过检测逻辑"。前者是工程，后者是把项目做成事故。

## 7. 预算

- **延迟**：WGC 与 DXGI 都是单帧级（约 1 帧），差别主要在 DXGI 不依赖 DWM 会话、独占全屏下更稳。真实数字需在 Windows 上实测，本仓库不含实测值。
- **显存**：Lumine2 server 峰值 14.1GB，Blade 16 的 5090 Laptop 是 24GB，与游戏共池。若出现显存不足，把 server 挪到远程 GPU（上游支持 `--model-api-url`），client 侧无需改动。
- **节奏**：MMORPG PVE 对 200ms 的决策预算不敏感，采集链路省下的几十毫秒不是重点；**连续无人值守的固定路线刷本**才是真正会被判定 bot 的特征，这一点代码解决不了。

---

## 8. 验收状态（分三档，别混读）

**已在 macOS 实测通过**（`client/` 下 `.venv` + `pytest`）：

- 动作协议里的每个键名都能映射到扫描码/VK（`tests/test_backends.py::test_every_protocol_key_has_a_hardware_code`）
- 后端工厂、别名解析、焦点策略推导
- ffmpeg 采集后端真实解码：`testsrc2` 源 2 秒读到 1119 帧、`(720, 1280, 3)`、`uint8`、`on_closed` 正常触发
- `game_env` 接线：假后端注入后帧能进 `_read_observation`，`_set_key` / 移动 / 滚轮都走后端，`focus_mode` 随采集源切换
- `config.json` 的 `runtime` 段校验（未知字段、非法 focus 值会报错）
- 鼠标轨迹：步数和恒等于位移、终点零残差、总耗时不超过 slice 预算、种子可复现、默认关闭时仍是"一 slice 一次移动"
- 全量回归：`62 passed, 4 skipped`

**接口已定、未在 Windows 验证**：

- `dxgi` 后端（bettercam）：混合显卡笔记本上 `device_index`/`output_idx` 的选择、独占全屏能否复制
- `interception` 后端：设备槽位选择、滚轮与扩展键的 stroke 编码
- `wgc` 后端重构后与上游行为一致性

**需硬件/需真机**：

- `kmbox` 后端（未上过真盒子）
- 任何"游戏里会不会被封"的结论——本仓库无法给出，也不承诺

---

## 9. 改动落在哪

```
client/lumine2_client/env/
  keymap.py                     新增：name → 扫描码 / VK / extended，纯数据，三档后端共用
  backends/
    __init__.py                 新增：工厂 + 别名 + focus_mode_for
    base.py                     新增：CaptureBackend / InputBackend 协议
    capture_wgc.py              抽取：上游 WGC 逻辑
    capture_dxgi.py             新增：Desktop Duplication（单机推荐）
    capture_ffmpeg.py           新增：ffmpeg 子进程源（采集卡/网络流/合成源）
    input_sendinput.py          抽取：上游 SendInput 逻辑
    input_interception.py       新增：驱动级注入
    input_kmbox.py              新增：硬件 HID（可选）
  windows_input.py              修改：键表移入 keymap，SendInput 改为首次调用时解析（可在非 Windows 上 import）
  game_env.py                   修改：_init_input/_init_capture 走工厂；焦点策略按后端能力开关
client/lumine2_client/cli.py    修改：--capture-* / --input-* / --focus-policy / --list-capture-devices
client/lumine2_client/config.py 修改：runtime 段校验与优先级
client/config.json              修改：runtime 默认值（等价上游行为）
client/tests/test_backends.py   新增：契约测试 + 集成测试
```

设计约束：**所有改动落在接缝层**（新包 + env 两处接线），`config.json` 默认值保持上游行为，不配置时与上游完全一致，便于 `git merge upstream/main` 与一键 A/B。

---

## 10. 明确没做的事

- 没有做人手键盘的按键节奏（按下-抬起时长仍固定；motion 只管鼠标）
- 没有做任何反作弊对抗/伪装（不伪造设备身份、不隐藏驱动）
- 没有改模型侧、动作协议、提示词
- 没有在 Windows 上跑过一次真实游戏（本机是 macOS）
