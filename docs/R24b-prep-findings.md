# R24b 准备：规则分析与待核对项

2026-12-22。基线为仓库 `main` 的 R23b（`c96b7ff`）。本分支 `feat/r24-prep-latency-and-tests` 按 Muse 在聊天里转述的 R24b 改动重建了门控逻辑，版本未上机、未推送。

> **证据边界**：本地电脑上的 `r24b.patch`、`R24b-plan.md` 和候选缓存不在本仓库，也无法从本环境访问。下面关于 7 条漏检和 `blind-202` 的结论来自 R23b 文档的汇总计数与 `verify11.c` / `gate5.c` 的实际判定式，属于规则层面的可恢复区间推导，不是对候选缓存的逐条统计。逐条数字要等 Muse 的三方回放（R23b / R24 / R24b）与 `R24b-validation.md`。

## 一、R23b 到 R24b 的改动（按 Muse 描述重建）

| 文件 | R24b 改动 | 本分支实现 |
|---|---|---|
| `source/wake13.inc` | wake13 等待期内，wake19 最近 6 帧 ≥3 帧 >5 且峰值 ≥6，记 `cross24=1` | `cross24` 作为候选 JSON 字段 `"cross24":1` 随行传给门控，避免与事件循环抢同一全局变量；在等待窗重置时清零 |
| `source/gate5.c` | 背景通道（`review=3`）且 `cross24` 时升为 `review=7` | 抽出 `kws_route_for()` / `kws_route_r24b()` 纯函数并加单测；只有 route 3 + cross24 才升 7 |
| `source/verify11.c` | `review=7` 增加补检路径：辅助分 ≥0.90 且完整度 ≥0.90；主通道 `max_gap_ms≥500` 时完整度门槛 0.30→0.85 | route 3/7 共用背景分支并 CALL `(aux>=.90f && complete>=.90f)`；`dispersed21` 的 cutoff 由 `0.30f` 改为 `0.85f` |
| `source/build.ps1` | 输出名 `gate-r24b-lab` | 未改（保留 `-OutFile` 参数，避免破坏 R23b 的命令与哈希核对） |

**需要 Muse 确认的关键歧义**：Muse 的描述是「review=7 新增补检通道」。本分支按**加法**实现——route 7 仍保留 R23b 原来的 route 3 两条放行条件，再 OR 上 `aux≥0.90 && complete≥0.90`。如果本地 `r24b.patch` 是把 route 3 **替换**成只看 `aux≥0.90 && complete≥0.90`，则 R24b 会新丢一批 R23b 原本能过的背景候选（见下文第四节）。三方回放里若 R24b 相对 R23b 在新出现漏检、且集中在 `complete∈[0.30,0.90)` 的背景组，就说明实际补丁是替换式，需要对齐。

## 二、各路由的判定式（R23b 基线）

`temporal11.c` 的 `allow10(prob,aux)`：
`(prob≥0.30 && aux≥0.20) || (prob≥1e-5 && aux≥0.50) || (prob≥1e-6 && aux≥0.90)`。

`verify11.c`（本分支行号）：

| route | 来源 | 放行条件 |
|---|---|---|
| 0 | 主检测 live（有 `l2_passed`） | 先过 `prob<1e-4 && aux<0.98` 拒绝 → 再过 `allow10`/`prob≥1e-8 && aux≥0.995`/`wake13_review && aux>.9` 之一 → 完整度 ≥ `dispersed21 ? 0.85 : 0.05`（R23b 是 0.30；`allow10` 为假时 0.50） |
| 1 | wake13/wake19 辅助，非 consensus、无尾段重叠 | 同主路径的通用 else 分支（cutoff 0.05/0.50，`wake13_review=1` 时 `.85` 弱一致下限、`aux<.50` 拒绝） |
| 2 | 辅助 consensus | **绕过完整度**（`complete>=0 || wake13_review==2`），R23b 交接已列为观察项 |
| 3 | 辅助有尾段重叠（`rms≥.006` 且后 400 ms RMS ≥20% 整段 RMS） | `(aux≥.98 && complete≥.30) || (aux≥.85 && prob≥1e-4 && complete≥.50)` |
| 4 | wake19 `strong19=1`（peak≥7） | `aux≥.90 && complete≥.50`（不看 cnn） |
| 5 | wake19 `strong19=0` | `aux≥.90 && complete≥.50 && prob≥1e-6` |
| 7 | R24b：route 3 且 `cross24` | route 3 的条件 **OR** `aux≥.90 && complete≥.90`（本分支加法实现） |

`dispersed21` 只在主检测（`!is_run6`）且 `timing21(line,"\"max_gap_ms\"")>=500` 时为 1（`gate5.c:779`）。watch13/wake19 的行没有 `max_gap_ms`，`timing21` 返回 −1，因此不会进入 0.85 分支。

## 三、7 条漏检：规则层面的来源与可恢复区间

R23b 验证表（安静 / 背景低 6 dB / 同音量 / 干扰句误通过）：

| 数据组 | R21e | R23b | 正例损失 | 负例减少 |
|---|---|---|---|---:|---:|
| lower | 18/17/8/2 | 18/17/8/2 | 0 | 0 |
| audit12 | 27/23/12/10 | 27/22/9/10 | 4（低6dB 1 + 同音量 3） | 0 |
| mixed0.02 | 0/17/9/3 | 0/16/8/3 | 2（低6dB 1 + 同音量 1） | 0 |
| unseen | 18/15/6/8 | 18/15/6/7 | 0 | 1 |
| high | 18/13/6/8 | 18/13/5/7 | 1（同音量 1） | 1 |
| 合计 | | | **7（低6dB 2 + 同音量 5）** | **2** |

R23b 相对 R21e 收紧了两处（交接文档）：

1. **route 3（背景辅助）**：R21e 只看 `aux≥0.40`；R23b 要求满足 A 之一：`(aux≥.98 && complete≥.30)` 或 `(aux≥.85 && prob≥1e-4 && complete≥.50)`。损失区间是 `aux∈[0.40,0.98)` 中不满足 A 的全部候选，以及 `aux≥.98 && complete<.30`。
2. **主路径弱一致下限**：`prob<1e-4` 时 `aux` 下限从 0.85 提到 0.98。损失区间是 `route=0 ∧ prob∈[1e-6,1e-4) ∧ aux∈[0.90,0.98)`（`allow10` 第三款原本放行）。

没有安静组损失，与两处收紧只在背景/同音量路径生效一致。

### R24b 能补回哪一块

本分支的 route 7 补检 `B = (aux≥0.90 && complete≥0.90)`。它相对 R23b **真正新增**的通过区域（在 R21e 原本能过的 `aux≥0.40` 内）恰好是：

```
route=3（被升为 7） ∧ cross24
∧ 0.90 ≤ aux < 0.98
∧ prob < 1e-4
∧ complete ≥ 0.90
```

- `aux≥0.98` 且 `complete≥0.90` 本来就走 A 的第一款，不是新增；
- `aux∈[0.85,0.90)` 不满足 B 的 0.90 下限；
- `complete<0.90` 一律不在 B；
- 主路径 `prob∈[1e-6,1e-4) ∧ aux∈[0.90,0.98)` 的损失不在 route 3/7，补检够不到。

因此：**7 条里能被 R24b 补回的只能落在上述交集**（并且还要满足 `cross24`：wake13 等待窗内 wake19 ≥3/6 帧 >5、峰值 ≥6；以及 `overlap` 而非 `consensus`）。任何 `complete<0.90` 的漏检、`aux<0.90` 的漏检、以及主路径弱一致下限造成的漏检，R24b 都补不回来。此外 0.85 长间隔门槛只会让主路径**更严**，不会补回漏检，反而可能新丢慢速/中间停顿的正例（R24b-plan 要求拆分验证的正是这一点）。

**建议 Muse 在回放缓存里直接统计**（列名按本地工具为准）：对这 7 条分别记录 `route`、`cross24`、`aux`、`prob`、`complete`、`max_gap_ms`，即可知道：(a) 哪些落进上面交集能被 route 7 补回；(b) 哪些被 `dispersed≥500 → 0.85` 新拦（原本 R23b 能过、R24b 不能过）。

## 四、`blind-202` 近音误触发：R24b 能拦住的精确条件

Muse 给的结论是 `blind-202` 在 R23b 与 R24 两版都误报，R24b 计划先处理它。「双路补检对它没用」与引入「长间隔限制 0.30→0.85」一致：R24b 里唯一能新增拒绝它的规则就是主路径 dispersed cutoff。

在 R23b 判定式下，R24b 的 0.85 规则能拦住 `blind-202` 当且仅当同时满足：

1. 来源是**主检测 live**（`!is_run6`，即 route 0）。watch13/wake19 等辅助来源 `dispersed21` 恒为 0；
2. 该行带 `max_gap_ms ≥ 500`；
3. 已经过弱一致检查：`prob≥1e-4`，或 `prob≥1e-6 ∧ aux≥0.98`（否则 R23b 本来就拒绝了，谈不上误报）；
4. 走了 `allow10` 分支（`allow10(prob,aux)` 为真，或 `wake13_review && aux>.9`/`aux≥.995` 旁路前）；
5. R23b 下 `complete ≥ 0.30` 才误过，而 R24b 需要 `complete < 0.85` 才能拦住。

换句话说，若 `blind-202` 的 `complete ≥ 0.85`，或 `max_gap_ms < 500`，或它实际是 route 2（consensus，绕过完整度）/route 4（strong19，完整度门槛 0.50）/route 1/3/5，R24b 都拦不住它。请 Muse 从缓存回报 `blind-202` 的 `route、max_gap_ms、prob、aux、complete`；若 `route=0、gap≥500、complete∈[0.30,0.85)` 则 R24b 应能将其转拒，否则需要改规则或把它归入残差。

还应注意主路径的宽松面：`allow10` 第二款 `prob≥1e-5 && aux≥0.50` 一旦满足，非 dispersed 时完整度只要求 0.05；dispersed 时 R23b 只要求 0.30。这意味着**不满足 `gap≥500` 的近音仍可在 `complete` 很低时通过主路径**——这是 R24b 之后仍可能残留的原路误报面。

## 五、其他代码层观察（与漏检/误报、时延有关的硬事实）

1. `temporal10` / `complete12` 都要求 `n==42`（编码器有效帧数），否则返回 −1，门控按 `score=?` 拒绝。`r23b.sh` 设 `VERIFIER_SEG_MS=1760`；`gate5.c` 默认值是 `2500`（第 92 行），若不经 `run.sh` 直接启动，段长变化导致帧数 ≠42 时会**全部 fail-closed**。上线/回放脚本必须保持 1760。
2. watch13/wake19 产生的辅助事件行（`watch13.inc`）**没有 `lag_ms` 字段**。网关解析为 `None`、Core 侧 `heard = ts`、`wake_end_cursor = cursor - 0`、`HM_LX04_CUE_DURING_CAPTURE` 的 `remaining_ms = 1500 - 0`。这会把门控复核（约 1 秒量级）与候选等待漏掉，既影响 `mid_segment_wake_trigger` 的 `pre_wake_ms` 判定，也影响 ack 过期判断——正是 R23b-plan 警告「不要把整段延迟写进共用 lag_ms」的原因。正确做法是另加字段（见 `R24b-latency-instrumentation.md`），不要改 `lag_ms`。
3. `fragmented21(line, g_seg_ms)` 在门控里对主路径把 `g_seg_ms` 当整词时长上限（`wake_dur_ms > g_seg_ms && max_gap_ms ≥ 1000` 拒）。`r23b.sh` 设 `VERIFIER_SEG_MS=1760`，所以现网口径是 `wake_dur_ms > 1760` 才配合长间隔判碎片；若不经脚本启动走默认 `2500`，整词上限会同步放宽到 2500（且如第 1 条所述，帧数不匹配会先 fail-closed）。
4. route 2（consensus）在 `verify11.c` 里 `prob=complete<0 ? -1 : (complete>=cutoff || wake13_review==2)`，完整度实际不起作用（`complete>=0` 即过）。R23b 交接文档已点名第 2 路有绕过完整度可能；本分支用一条特征化断言把现状钉住（`test_gate.py` r24b.34），后续若收紧该路，用例会直接提示更新。
5. `timing21` 对缺失/负数/超过 60000/引号/尾随字符均返回 −1；`dispersed21` 与 `fragmented21` 因此**fail-open**（解析失败按非 dispersed 处理，走 0.05 低门槛）。上游网关的 `parse_event_line` 用 `serde_json` 严格解析，正常情况下不会遇到这些坏值，但替换行/旧驱动时值得留意。
6. 去重只按 `g_last_forward_fed`（仅 ACCEPT 时更新，窗口 1000 ms）。被拒候选不记录，同一句可被重复送审；`[lat]` 日志新增了 800 ms 锚点窗口的 `repeat` 标志与 `kws_gate_summary.repeat_ratio`，直接回答 R23b-plan「同一句排队复核两次的占比」。
7. `cross24` 若按 Muse 描述用全局变量在 watch13 与事件循环间共享，watch13 在下一轮循环清零时事件循环可能尚未读走 → 漏标。本分支改为把 `cross24` 写进候选 JSON 行（`"cross24":1`），由门控 `kws_cross24(line)` 解析，无竞态；网关 `serde_json` 解析时忽略未知字段，向后兼容。

## 六、本分支已做的验证

- `python3 tools/kws/field-r23b/test_gate.py <cc>`：**91 项检查全部通过**（R23b 原 13 项 + R24b route 7 / dispersed 0.85 / 高音 route 4/5 / route 1 / route 2 现状 / timing21 与 fragmented21 解析边界 / 路由与 cross24 提升 / 重复送审环）。环境无 gcc/clang，使用 pip 下载到工作区的 Zig 0.17.1 `zig cc` 作为本机 C 编译器。
- 全部 5 个 C 源文件（`gate5.c`、`verify11.c`、`temporal11.c`、`complete12.c`、`fbank.c`）用 `zig cc --target=arm-linux-musleabihf -mfpu=neon -c` 编译通过（替代 NDK 语法/类型检查；`usleep` 隐式声明为原代码既有告警）。未做 ARM 运行与实机回放。
- 未执行、也做不了：模型回放、`gate-r24b-lab` 构建产物对比、客厅上机、Rust Core/Gateway 重建。

## 七、等 Muse 的三方回放（R23b / R24 / R24b）回答的问题

1. `R24b-validation.md` 的逐组计数：R24b 相对 R23b 的新增命中、新增漏检、新增误报，特别是 `lower/audit12/mixed0.02/unseen/high` 五组的 7 条漏检里有几条属于第三节的可恢复交集。
2. `r24b.patch` 中 `verify11.c` 的 `review=7` 是加法还是替换（决定第四节列出的新漏检风险是否存在）。
3. `blind-202` 的 `route/max_gap_ms/prob/aux/complete`：验证第四节的五条条件是否成立；若成立，三方回放里 R24b 应把它转拒；若不成立，需要下一轮规则（或承认残差）。
4. 长间隔 0.85 与背景补检分开验证的结果：慢速、儿童高音、中间停顿三组在 R24b 下是否被新 0.85 门槛误拦（对应 `test_gate.py` 的 r24b.11–r24b.21 边界用例）。
5. 若 Muse 的 `r24b.patch` 已包含别的改动（build 输出名、`r24b.sh` 分段值、环境变量），与本分支合并前逐项核对。
