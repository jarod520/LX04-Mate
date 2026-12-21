# R25：GATEWAY_PCM_TEE 只读非阻塞 PCM 分流（真实电视采集 → Shadow B）

2026-12-22。基线分支 `feat/r25-dual-anchor-and-latency`（`fe04365`）。**未上机、未动 `main`（`c96b7ff`）、未触碰客厅现场 `192.168.0.192:5555`。**

## 1. 为什么落在这里

客厅 LX04 的采集链是：

```
AAudio 3ch S16 16 kHz
  → gateway/src/main.rs capture_read()            (Rust 适配层，读 3 路原始 PCM)
  → upstream capture.rs downmix / VPM              (单声道 16 kHz S16LE)
  → KwsFeed → kws/run.sh → gate-r23b stdin
  → gate5.c audio_pump() 读取 stdin
  → 原样转发给 hm-kws.real stdin（run6 按需喂） + 环形缓冲供复核
```

- 现场主麦克风被 `gateway` / `gate-r23b` 独占，另外打开 AAudio 只能录到全零静音。
- Shadow B 回放需要的是 **gate-r23b 实际听到并喂给 `hm-kws.real` 的 16 kHz 单声道 S16LE PCM**。
  本分支在 `tools/kws/field-r23b/source/gate5.c` 的 `ring_append_and_forward()`（audio_pump 线程读完 stdin、写完 live/run6 之后）加了一次 `pcmtee_push(&g_pcm_tee, buf, n)`：
  - 复制的就是刚转发给 `hm-kws.real` 的同一块字节，不改 `buf`、不改写入顺序与时机；
  - 新模块 `tools/kws/field-r23b/source/pcmtee.h` 自行管理一个有界 SPSC 队列 + 独立写线程，**绝不阻塞 audio_pump**；
  - `gateway/`（Rust）、Core、上游补丁均未改动：本环境没有 Rust 工具链，且 Rust 侧重编后风险与收益不成比例；放在 C 门控内还能用仓库既有 `test_gate.py` + Zig ARM 编译在这里完整验证。
  - 默认关闭时不创建线程、不打开文件、不分配内存，`pcmtee_push()` 只看一次 `enabled`（0）即返回。

数据流：

```
gate5.c audio_pump (主循环，绝不阻塞)
  └─ ring_append_and_forward(): write(hm-kws.real stdin) ─→ 原有字节/时序不变
       └─ pcmtee_push(buf, n): 只读 memcpy 进 32×4096B 的 SPSC 环（满则丢弃计数）
            └─ pcmtee 写线程（独立线程）
                 ├─ file  : 单文件（首次截断，重连追加）
                 ├─ fifo  : O_WRONLY|O_NONBLOCK，无读者 ENXIO 计数重试
                 ├─ unix  : AF_UNIX SOCK_STREAM 非阻塞 connect/send(MSG_NOSIGNAL)
                 └─ dir   : 滚动分段 pcm-<epoch_ms>-<seq>.s16（0600）
```

## 2. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `GATEWAY_PCM_TEE` | 未设置/`0` | **总开关**。`1` 开启；未设置或 `0` 完全关闭（零开销）。 |
| `TEE_PATH` | 无 | 目标路径。缺失时即使开关为 1 也保持关闭并打一行 `[pcm-tee] ... disabled`。 |
| `TEE_MODE` | `auto` | `auto\|file\|fifo\|unix\|dir`。auto：以 `/` 结尾或已存在目录 → `dir`；已存在 FIFO → `fifo`；已存在 socket 或 `.sock` 结尾 → `unix`；其余 → `file`。 |
| `TEE_SEGMENT_SECS` | `60` | `dir` 模式分段时长（秒，16 kHz mono S16 = 32,000 B/s，60 s = 1,920,000 B）。`0` = 不滚动。 |
| `TEE_SEGMENT_BYTES` | — | 直接指定分段字节数（覆盖 `TEE_SEGMENT_SECS`，便于精确调小）。 |
| `TEE_KEEP_SEGMENTS` | `0` | `dir` 模式只保留最新 N 个 `pcm-*.s16`（0 = 全部保留）。开启后每次滚动会删除目录内较旧的 `pcm-*.s16`（含上次运行遗留）。 |
| `TEE_LOG_SECS` | `60` | 周期统计行间隔（秒）；`0` = 只打 start/summary。 |
| `TEE_DROP_LOG` | 无 | 可选文件路径，把统计行同时追加到该文件（0600）。 |
| `TEE_RETRY_MS` | `1000` | 打开/连接失败后的冷却（毫秒），期间到达的块直接丢弃计数。 |
| `TEE_WRITE_TIMEOUT_MS` | `100` | FIFO/socket 写满（`EAGAIN`）时写线程最多 poll 等待多久再丢弃该块；`0` = 立即丢弃。 |
| `TEE_QUEUE_SLOTS` | `32` | 队列深度（每槽 4096 B，32 槽 = 4 秒音频缓冲）。 |

## 3. 行为与统计（Muse 排查用）

- 写线程遇到以下情况都只计数、不崩溃、不影响主循环：
  - 队列满（`pcmtee_push` 直接丢弃该 4096 B 块）；
  - 打开/连接失败（FIFO 无读者 `ENXIO`、目录不存在、socket 无监听等）→ `tee_open_err++`，按 `TEE_RETRY_MS` 冷却后重试；
  - 对端慢/缓冲满（`EAGAIN`/`EWOULDBLOCK`）→ 最多等待 `TEE_WRITE_TIMEOUT_MS`，超时丢弃该块（已写出的前半段计入 `tee_written_bytes`）；
  - 对端关闭/断连（`EPIPE`/`ECONNRESET` 等）→ `tee_write_err++`，关闭 fd，冷却后由下一块触发重连（`tee_reconnects++`）；进程已 `signal(SIGPIPE, SIG_IGN)`，socket 另用 `MSG_NOSIGNAL`。
- 统计行（stderr → `gateway.log`；设置 `TEE_DROP_LOG` 时同时追加到该文件）：

```
[pcm-tee] start|stats|summary {"mode":"fifo","path":"/data/local/tmp/pcm-tee.fifo",
  "tee_written_bytes":123456,"tee_dropped_chunks":0,"tee_open_err":1,
  "tee_dropped_bytes":0,"tee_write_err":0,"tee_segments":0,
  "tee_reconnects":1,"tee_queue_highwater":3}
```

| 字段 | 含义 |
|---|---|
| `tee_written_bytes` | 已成功写入目标的 PCM 字节数（16 kHz mono S16LE）。 |
| `tee_dropped_chunks` | 丢弃的块数（队列满 / 未连接 / 写超时 / 断连 / 退出时未写完）。 |
| `tee_open_err` | 打开/连接失败次数（按冷却节流，不是每块都加）。 |
| `tee_dropped_bytes` | 被丢弃的字节数（与 `tee_written_bytes` 之和 = 推入的音频数据量）。 |
| `tee_write_err` | 写错误次数（EPIPE/ECONNRESET/ENOSPC 等）。 |
| `tee_segments` | `dir` 模式已创建的段文件数。 |
| `tee_reconnects` | 失败后重新打开/连接成功的次数。 |
| `tee_queue_highwater` | 队列历史最高深度（判断主循环是否被拖慢/对端是否太慢）。 |

## 4. 编译

与现有 R23b/R25 门控相同（Muse 本地 NDK r27c）：

```powershell
& "./tools/kws/field-r23b/source/build.ps1" -Compiler '<NDK>/toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd' -OutFile "$PWD/tools/kws/field-r23b/gate-r23b"
python "tools/kws/field-r23b/test_gate.py" '<本机C编译器路径>'
```

云端交叉编译检查（本环境实际执行）：

```sh
cd tools/kws/field-r23b/source
for f in gate5.c verify11.c temporal11.c complete12.c fbank.c; do
  /workspace/.tools/cc --target=arm-linux-musleabihf -mfpu=neon -O2 -Wno-implicit-function-declaration -I. -c "$f" -o "/tmp/$f.o"
done
```

## 5. 与 Shadow B 管线对接

现场门控由 `kws/run.sh`（R23b 是 `r23b.sh`）启动；env 由 `matectl` 启动的 gateway 进程继承并传给侧车。最小改动是在设备的 `kws/mate-r1/r23b.sh` 顶部（`exec ./gate-r23b` 之前）临时加上 `export`，然后用 `matectl stop && matectl start` 重启；测完删掉这几行再重启即恢复原样（注意 `Mate.ps1` 会校验 `run.sh` 哈希，现场手动试验时勿走 install 流程覆盖）。

### 方式 A：FIFO 流式到 PC（推荐，不占设备磁盘）

设备侧：

```sh
mkdir -p /data/local/tmp/pcm-tee
mkfifo /data/local/tmp/pcm-tee/live.fifo 2>/dev/null || true
# r23b.sh 顶部临时加：
#   export GATEWAY_PCM_TEE=1
#   export TEE_PATH=/data/local/tmp/pcm-tee/live.fifo
#   export TEE_LOG_SECS=30
```

PC 侧（先起 `cat` 做读者，再重启 Mate；`cat` 退出/重启期间 tee 只记丢弃并在读者回来后重连）：

```powershell
adb -s 192.168.0.192:5555 shell "cat /data/local/tmp/pcm-tee/live.fifo" > "D:\Codex\2026-12-20\lx04\outputs\R24-validation\tv-live.s16"
```

- 输出是裸 PCM：**16 kHz、mono、S16LE、无文件头**（与 `gate-r23b` stdin 完全一致，可直接喂影子门控或先包 WAV 44 字节头）。
- 读取端断开时 `tee_write_err`/`tee_dropped_chunks` 增长，恢复后 `tee_reconnects` 增长，不会阻塞现场唤醒。
- 需要用 `TEE_DROP_LOG=/data/local/tmp/pcm-tee/stats.log` 时把统计落到单独文件，避免只翻 `gateway.log`。

### 方式 B：Unix domain socket

`TEE_MODE=unix TEE_PATH=/data/local/tmp/pcm-tee/live.sock`，设备上起一个监听该 socket 并转出的收集器（设备 Android 8.1 没有现成 Python；可用随包小工具或直接采用方式 A/FIFO）。tee 在监听未就绪时 `tee_open_err` 递增并自动重试。

### 方式 C：滚动目录（有限磁盘分段）

```sh
mkdir -p /data/local/tmp/pcm-tee/seg
# r23b.sh 顶部临时加：
#   export GATEWAY_PCM_TEE=1
#   export TEE_PATH=/data/local/tmp/pcm-tee/seg/
#   export TEE_SEGMENT_SECS=60          # 每段 1.92 MB
#   export TEE_KEEP_SEGMENTS=2          # 只留最新 2 段（约 3.8 MB 上限），防止 /data 写满
```

PC 侧循环 `adb pull` 未处理的分段后 `adb shell rm`（或依赖 `TEE_KEEP_SEGMENTS` 自动滚动删除）；每段文件名 `pcm-<开始墙钟 ms>-<序号>.s16`，可与 `[lat]` / `gateway.log` 的 epoch 毫秒对齐。注意客厅机 `/data` 可写空间历来只有约 40–100 MiB，**不要**把 `TEE_KEEP_SEGMENTS` 设为 0 长期跑滚动目录。

### 回放与 Shadow B

1. 把采集到的裸 PCM 按现有面板方式切段/包 WAV（16 kHz mono S16LE），直接回放到影子候选 `gate-r23b`（`fe04365 1/1` + `VERIFIER_THREADS=1` + `nice10`）。
2. 与现场 R23b 日志按 `pcm-<epoch_ms>` 或事件时间戳对齐，累计 ≥20h 电视时长，记录误唤醒率（门槛 ≤0.25/h、diff 新增=0）。
3. 每段回放完成只保留特征/分数/`[lat]`/diff 统计，**立即删除原始 PCM**。

## 6. 隐私与清理

- 所有输出文件/段文件以 `0600` 创建；`gateway.log` 只有字节数/计数，不含音频内容。
- 优先 FIFO/流式（不落盘）或短分段 + `TEE_KEEP_SEGMENTS` 有界保留；不要长期保留原音。
- 回放生成特征/统计后删除原音：`rm -f /data/local/tmp/pcm-tee/seg/pcm-*.s16`、`rm -f /data/local/tmp/pcm-tee/live.fifo /data/local/tmp/pcm-tee/stats.log`，PC 上同步删除 `tv-*.s16`。
- 结束试验：删除 `r23b.sh` 里的 `export` 行并 `matectl stop && matectl start`，用 `pidof gate-r23b` 和 `grep 'kws active after' gateway.log` 确认现场恢复；确认 `gateway.log` 里不再有新的 `[pcm-tee]` 行。

## 7. 本分支验证记录

- `python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc`：**309 checks passed**（原有 196 项 + 新增 113 项 `tee.*`：默认关闭零行为/无文件、环境变量解析、auto 模式识别、file 字节完全一致、dir 滚动拼接一致与 keep 裁剪、FIFO 无读者/缺目录 open_err、FIFO 阻塞对端下 `push` 非阻塞且丢弃计数守恒、EPIPE 后不崩溃并重连、Unix socket 晚监听重连/字节一致/断连、`TEE_DROP_LOG` 统计字段）。
- Zig ARM 交叉编译检查：`gate5.c`（含 `pcmtee.h`）/`verify11.c`/`temporal11.c`/`complete12.c`/`fbank.c` 在 `--target=arm-linux-musleabihf -mfpu=neon -O2` 下全部 rc=0。
- 未完成：真机/NDK 构建与实机采集验证、与 Shadow B 的端到端回放（需 Muse 本地执行）。
