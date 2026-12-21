# R24b 准备：分阶段延迟埋点设计

2026-12-22。对应 `docs/R23b-plan.md` 第 3 节：「依次测量关键词结束、主辅候选、复核开始和结束、网关提交、核心接收及首次实际出声……不要直接把整段延迟写入共用的 `lag_ms`，核心还用它判断提示音是否过期。」

本分支已落地 **KWS 门控 C 侧** 的阶段日志（`gate5.c` / `watch13.inc`，已编译与单测）；网关与 Core 的 Rust 侧只给设计与补丁片段，本环境没有 Rust 工具链，不能编译验证。

## 一、为什么绝对不能动 `lag_ms`

现有代码里 `lag_ms` 同时被四处使用（行号为固定上游提交）：

| 位置 | 用途 | 被整段延迟污染的后果 |
|---|---|---|
| `core/lx04-room-followup-candidate.patch:1126` | `remaining_ms = 1_500 - lag_ms` 写 `lx04_wake_ack_deadline` | 复核耗时超过 1.5 s 时提示音被判过期取消（`lx04_wake_ack_deadline_elapsed`） |
| `upstream/home-mate/crates/hm-core/src/voice/reflex.rs:995` | `wake_end_cursor = cursor - lag_ms/80` | 唤醒词尾切片向前漂移，连读/词典对齐错位 |
| `reflex.rs:102, 1011` | `heard = ts - lag_ms`；`elapsed_ms += lag_ms` 算 `pre_wake_ms` | 唤醒仲裁 heard 时间与 `mid_segment_wake_trigger` 800 ms 判定偏移 |
| 网关 `crates/gateway/src/firmware/kws.rs:139` | `wake_phrase_window_ms = 720 + lag_ms` 回看电平窗口 | 电平窗口拉长到错误区间，影响仲裁 rms |

另外 watch13/wake19 的辅助行**本来就没有 `lag_ms`**，Core 按 `None` 处理；把门控复核耗时写进去还会改变辅助路径的 ack 截止时间。因此新增信息必须走**独立字段或日志**。

## 二、阶段划分与数据来源

所有阶段最终用同一台 LX04 的 **epoch 墙钟（ms）**对齐：网关 `now_ms()` 与 Core `id::now_ms()` 都是 `SystemTime::now()`，Core `note()` 自动写 `ts_ms`（`voice/mod.rs:1578`），门控 `[lat]` 用 `gettimeofday` 写 `*_wall_ms`；同时用单调钟算区间，避免墙钟跳变。

| 阶段 | 定义 | 现有/新增字段 |
|---|---|---|
| S0 关键词结束 | 词尾最后一段音频到达设备的时刻。主路径 = `GatewayFrame.ts - lag_ms`（hm-kws 的 `lag_ms = monotonic_ms() - last_feed_ms`，见 `tools/kws/lx04-async-review.patch:115`）。辅助/wake13 = 门控 `kw_end_wall_est_ms = decision_wall_ms - anchor_age_decision_ms`（`anchor_age` 是环形缓冲已多收的音频毫秒，误差约一个 128 ms 读块 + 管道排队） | 已有的 `lag_ms`（仅主路径）；新增门控 `[lat].kw_end_wall_est_ms`、`anchor_age_review_ms`、`anchor_age_decision_ms` |
| S1 候选到达 | 检测器输出事件行到达门控事件循环（等同即将转发给网关） | 门控 `[lat].review_start_wall_ms`、`src`、`route`、`cross24`、`fed_ms`、`repeat`；watch13 候选另有 `t_wall_ms` |
| S2 复核开始 | 即将调用 `verifier_score()` 前 | 门控 `[lat].review_start_wall_ms`；`anchor_age_review_ms` 即 S0→S2 的音频时钟差 |
| S3 复核结束 | `verifier_score()` 返回后（含 fbank+ORT 编码器+CNN head+temporal10+complete12） | 门控 `[lat].review_end_wall_ms`、`review_ms`、`decide_ms`、`score`、`decision` |
| S4 网关提交 | 网关收到 `DriverEvent::Keyword`（`hit_ms`，即 `ts`）与 `north(frame)` 发出 | 现有 `fwlog [kws] HIT ... lag=`；**待加** `[lat] gw_recv/gw_submit`（见第三节） |
| S5 核心接收 | Core `keyword_source` note 的 `ts_ms` 与 `ts`；`keyword_wake` note 的 `ts_ms` 与 `latency_ms = now - ts` | 已有字段，无需改 Core 即可算：`southbound_ms = keyword_source.ts_ms - ts`；`core_wake_ms = keyword_wake.ts_ms - keyword_source.ts_ms` |
| S6 首次实际出声 | (a) `wake_ack` note（`playback.rs:328`，`hub.play(req)` 返回 ticket）→ 提交时刻；(b) `wake_ack_played` note（`playback.rs:354`，收到 `PlayFinished`）→ 播完时刻；(c) 声学首声需 `tools/audio-probe/aaudio-onset.c` 或减去实测网关延迟 | 已有 `ts_ms`、`played_ms`；**待加** `wake_ack` note 的 `submitted_ms/from_keyword_ms` 与 `wake_ack_played` 的 `played_ms/ts_ms` 汇总（见第四节）；基准：提交→accepted 17–50 ms、accepted→麦克风检出自采标记 290–336 ms、提交→device_confirmed 418–502 ms（`docs/LX04-安静对话延迟验收.md`） |

基准记录：客厅实测「词尾估计 → 关段 ~700–820 ms」另见 `lx04-silero-endpoint-dev.json`；本埋点只覆盖 **KWS 唤醒到提示音出声** 这段，不与对话轮次计时混用。

## 三、KWS 门控（已实现，本分支）

`tools/kws/field-r23b/source/gate5.c` 在每次真正进入复核的候选上输出一行（stderr，由启动脚本汇入现场日志）：

```
[lat] {"stage":"kws_gate","src":"live|run6|wake13","route":0|1|2|3|4|5|7,
       "cross24":0|1,"fed_ms":<锚点毫秒>,"anchor_age_review_ms":<u>,
       "anchor_age_decision_ms":<u>,"review_ms":<u64>,"decide_ms":<u64>,
       "review_start_wall_ms":<epoch>,"review_end_wall_ms":<epoch>,
       "decision_wall_ms":<epoch>,"kw_end_wall_est_ms":<epoch>,
       "score":<float>,"decision":"accept|reject|score_error","repeat":0|1}
```

- `src/route/cross24` 与 R24b 路由一致（route 7 = 背景 + cross24）。
- `anchor_age_review_ms = (ring_write_samples - fed_samples)/16`：关键词锚点到复核开始之间，设备已经又进了多少音频（含检测器出事件的延迟、门控排队）。`anchor_age_decision_ms - anchor_age_review_ms` 就是复核+判定期间流入的音频时长，可与 `review_ms` 互相对照（差值反映复核是否拖住了音频消费）。
- `decision_wall_ms - kw_end_wall_est_ms` = 从词尾到门控判定完成的总墙钟；`review_ms` 是纯复核耗时，`decide_ms` 是打分到发日志的极短开销。
- `repeat`：最近 8 个已复核锚点中任意一个与本锚点相差 ≤800 ms（12,800 样本）。进程退出时输出汇总：
  `[lat] {"stage":"kws_gate_summary","reviews":N,"repeat_reviews":M,"repeat_ratio":x,"accepted":A}` —— 直接给出「同一句排队复核两次的占比」。
- watch13 候选行新增 `"cross24"` 与 `"t_wall_ms"`，日志 `[wake13] candidate fed=... peak=... cross24=...`；R24b 的 route 7 已由 `kws_route_for/kws_route_r24b` 单测覆盖。
- 这些日志**不改**转发的 JSON 行和 `lag_ms`。

局限：`anchor_age` 以环形缓冲写入量计，音频泵按 4,096 字节（128 ms）读块写入，故词尾估计误差为 0–128 ms 加读取调度；要更细需要驱动在事件里输出自己的 `last_feed_ms` 差（`lag_ms`）——主路径已经有，辅助路径还没有。

## 四、网关与 Core（设计，待有 Rust 工具链时落地）

### 网关 `crates/gateway/src/firmware/kws.rs`（固定提交 `d7e99fe`）

现状：`DriverEvent::Keyword` 在第 1060 行处理，`let hit_ms = now_ms();`（1077）记接收时刻，`north_keyword(..., wall_ms=hit_ms, ...)` 填 `GatewayFrame.ts`；`north(frame)` 在 1130 行发出。`fwlog!` 无时间戳，需要自带 epoch ms。

建议补丁（只加日志，不动 `lag_ms`）：

```rust
// 1077 附近，hit_ms 之后
let kw_rx_mono = mono_ms();
// 1130 附近，north(frame) 前后
let submit_ms = now_ms();
fwlog!(
  "[lat] {{\"stage\":\"gw_kws\",\"kw\":\"{}\",\"fed_ms\":{},\"lag_ms\":{:?},\
   \"rx_ms\":{},\"submit_ms\":{},\"submit_queue_ms\":{},\"route_hint\":{}}}",
  keyword, fed_ms, lag_ms, hit_ms, submit_ms, submit_ms.saturating_sub(hit_ms),
  deadline_exempt_hint   // 可选：meta 中透传的门控 route 字段
);
```

- `rx_ms - (rx_ms - lag_ms)` 已由 `lag_ms` 表示主路径「词尾→网关接收」；辅助行 `lag_ms=None`，此时用门控 `[lat]` 的 `kw_end_wall_est_ms` 对齐。
- 若希望 Core 直接拿到门控侧数值（推荐后续小改）：在 `KeywordMeta`/`DriverEvent::Keyword` 增加 `#[serde(default)] kws_age_ms: Option<u64>`（门控在转发行里追加 `"kws_age_ms":<anchor_age_decision_ms + review_ms>`，仍**不碰 `lag_ms`**），`GatewayFrame::Keyword`（`protocol.rs:393`）与 Core `frames.rs:399` 同步加 `#[serde(default, skip_serializing_if="Option::is_none")] kws_age_ms: Option<u64>`。该字段只用于诊断与 `pre_wake_ms` 修正，不进入 `heard`/`remaining_ms`。

### Core `crates/hm-core`（固定提交 `7c26a5f`）

现有事件已经够算 S4/S5：
- `keyword_source`（`reflex.rs:808`）：`ts`、`fed_ms`、`lag_ms`、`wake_dur_ms`、`max_gap_ms`、`l2_passed`，note 自带 `ts_ms` → `southbound_ms = ts_ms - ts`，`heard_ms = ts - lag_ms`。
- `keyword_wake`（`reflex.rs:1224`）：`latency_ms = now - ts` → 从网关 ts 到 Core 唤醒决策。

需要补的是 S6「提交与首次出声」的贯通字段（不改变 `lag_ms`）：

1. `reflex.rs` 唤醒状态里记 `last_wake_heard_ms`（`ts - lag_ms`，`lag_ms=None` 时可用门控 `kws_age_ms` 或回退 `ts`）到 `DeviceVoiceState`。
2. `playback.rs:328` `self.note(kind, ...)` 的 `wake_ack` 事件追加：
   `"submitted_ms": now`（该处已有 `let now = id::now_ms()`）、`"from_keyword_ms": now.saturating_sub(last_wake_heard_ms)`。
3. `playback.rs:354` `wake_ack_played` 事件已经带 `played_ms`，note 自动带 `ts_ms`（Core 收到 `PlayFinished` 的墙钟）；聚合时：
   `submit_to_play_done_ms = wake_ack_played.ts_ms - wake_ack.ts_ms`，`keyword_to_play_done_ms = wake_ack_played.ts_ms - keyword_source.ts_ms + lag_ms`。
4. 「首次实际出声」在设备回执里没有比 `device_confirmed/PlayFinished` 更早的硬件真值；用实测 418–502 ms（提交→device_confirmed）或 290–336 ms（accepted→本机麦克风检出）修正，或者现场用 `aaudio-onset.c` 同录。报告时同时给「回执上界」和「减基准偏移估计」，不要二选一。

同时保留 `keyword_wake.latency_ms` 现有含义（Core 处理耗时），不要把它改名或塞入上游阶段。

## 五、聚合方式（每次现场/回放后）

1. 从 `gateway.log`/`mate` 日志提取 `[lat] stage=kws_gate`：按 `decision=accept` 和全部复核分别取 `review_ms`、`decide_ms`、`anchor_age_review_ms`、`decision_wall_ms - kw_end_wall_est_ms` 的中位数与 P95；从 `kws_gate_summary` 读 `repeat_ratio`。
2. 从 Core 事件导出（`/api/v0/events` 或 `voice.log`）取同时间窗的 `keyword_source`、`keyword_wake`、`wake_ack`、`wake_ack_played`，按 `ts` 与门控 `decision_wall_ms`/`kw_end_wall_est_ms` ± 1 s 匹配同一句（主路径也可按 `fed_ms` 精确匹配）。
3. 阶段差值：
   - 词尾→候选 = `anchor_age_review_ms`（音频钟）；
   - 候选→复核开始 = `review_start_wall_ms - t_wall_ms`（watch13）或 `anchor_age_review_ms` 内已含的检测器延迟；
   - 复核 = `review_ms`；
   - 复核结束→网关提交 = `gw_submit.submit_ms - review_end_wall_ms`；
   - 网关提交→Core 接收 = `keyword_source.ts_ms - gw_submit.submit_ms`；
   - Core 接收→唤醒 = `keyword_wake.ts_ms - keyword_source.ts_ms`（≈ `latency_ms + southbound`）；
   - 唤醒→提示音提交 = `wake_ack.ts_ms - keyword_wake.ts_ms`；
   - 提交→播完回执 = `wake_ack_played.ts_ms - wake_ack.ts_ms`。
4. 分别报中位数、P95；同一句重复送审（`repeat=1`）单独列出占比。全部缺失字段直接留空，不用估算补齐。

## 六、验证状态

- 已完成：`gate5.c`/`watch13.inc` 改动后 `test_gate.py` **121 项检查通过**（含 30 项 Muse 实测回归）；五个 C 源文件以 Zig `--target=arm-linux-musleabihf -mfpu=neon -c` 编译通过；`[lat]` 的重复送审环与路由纯函数有单测。
- 未完成（环境限制）：无 NDK r27c，未构建 `gate-r23b` ARM 二进制；无 Rust 工具链，未编译网关/Core 补丁；未在实机/回放上验证 `[lat]` 输出格式与时间精度。落地顺序建议：先在 Muse 的本地 PC 上用 NDK 重建门控并跑现有回放面板，确认 `[lat]` 行可解析且数值量级符合 `anchor_age`（约等于 `lag_ms + 复核耗时`），再加网关/Core 字段。
