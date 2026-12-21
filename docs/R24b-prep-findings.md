# R24b 准备：规则分析、Muse 实测合流与 R25 建议

2026-12-22。基线为仓库 `main` 的 R23b（`c96b7ff`）。本分支 `feat/r24-prep-latency-and-tests` 按 Muse 转述的 R24b 改动重建了门控逻辑，并把 Muse 在本地跑出的三方回放（R23b / R24 / R24b）与 48 条对照验证硬数据合流到本文。**分支只在本地，未上机、未推送，`main` 仍停在 `c96b7ff`。**

> **证据边界**：`R24b-validation.md` 与 `R24b-followup.md` 由 Muse 在用户本地电脑生成（`D:\Codex\2026-12-20\lx04\outputs\R24-validation\`），不在本仓库、本环境也读不到原始文件；下面的实测数字来自 Muse 经聊天回报的转录。规则层面的结论（各 route 的判定式、可恢复区间、`blind-202` 为什么拦不住）来自本仓库 `verify11.c` / `gate5.c` / `watch13.inc` 源码，并已用 `test_gate.py` 的 121 项检查把实测数值代回判定式钉住。

## 一、Muse 实测结果（硬数据）

### 1.1 18 条隔离面板（正例 11 / 负例 7）

| 版本 | 正例命中 | 负例误报 | 备注 |
|---|---:|---:|---|
| R23b | 3/11 | 2/7 | 现网基线 |
| R24 | 5/11 | 1/7 | 找回 `audit12-91`、`high-205`，消除 `high-80` 误报 |
| R24b | **5/11** | **1/7** | 与 R24 **逐条无差异** |

- R24b 相对 R23b 净增 2 条真呼叫、少 1 条误报；但 R24b 与 R24 逐条相同，说明这批增量来自 R24 的改动，R24b 新增的 `route 7` 补检在这 18 条里没有产生可见差异。
- `blind-202`（「你好小陈」）在 R23b / R24 / R24b**三版都误报**。
- 6 条共同漏报（三版都漏）：`audit12-114`、`audit12-206`、`mixed0.02-61`、`mixed0.02-97`、`test-110`、`test-697`。

### 1.2 `r24b.patch` 的 `review=7` 确认为加法

Muse 核对了本地 `r24b.patch` 的 `verify11.c`：`review=7` 保留原 `review=3` 的两条放行条件，再**加法**加入 `aux>=0.90 && complete>=0.90`。与本分支 `verify11.c` 的实现一致（`test_gate.py` r24b.6/7 已钉住旧条件仍在），**无需改判定式**。

### 1.3 `blind-202` 实测字段（三版误报）

| 字段 | 值 | 含义 |
|---|---|---|
| route | **5** | wake19 支路（本分支路由表：route 5 = wake19 且 `strong19=0`；Muse 报告称之为 wake19 强通道） |
| max_gap_ms | **280** | < 500，不触发 `dispersed21`（0.85 门槛） |
| cnn（`prob`） | **0.0489** | CNN 头分数；route 5 的 cnn 下限只有 `1e-6` |
| aux | **0.9987** | 时序辅助分，远高于 0.90 |
| complete | **0.989** | 完整度，远高于 0.50 / 0.85 / 0.90 |
| DUP | 去重隐藏了一条无独立分数的 `DUP` | 去重在评分前执行；仅 ACCEPT 时更新 `g_last_forward_fed`（1000 ms 窗口） |

- 未经过 `review=7`（不是 route 3），也未触发 ≥500 ms 的 `dispersed21` 门槛。
- 实测 `route=5` 直接落入 `aux>=0.90 && complete>=0.50 && prob>=1e-6` → 放行。

### 1.4 6 条共同漏报的实测字段

| 样本 | 实测字段 | 备注 |
|---|---|---|
| `audit12-114` | `aux=0.9958, complete=0.436` | aux≥0.98 但 complete 卡在 0.436 |
| `audit12-206` | `aux=0.8873, complete=0.7018` | aux 距 route 7 补检下限 0.90 只差 0.0127 |
| `mixed0.02-61` | `aux=0.7606, complete=0.1858` | 低于 route 3 的 0.85 与 route 4/5 的 0.90 |
| `mixed0.02-97` | `aux=0.5079, complete≈0` | 完整度约 0，除 route 2 外任何路径都过不了 |
| `test-110` / `test-697` | 三版均**无候选、无 HIT** | 前端未触发，未进入门控 |

Muse 这一轮只回报了 `aux/complete`（`blind-202` 额外给了 route/gap/cnn）；`route/cross24/cnn/max_gap_ms` 未回报，见第五节 P3 的补齐清单。

### 1.5 48 条新对照面板（R23b vs R24b 逐条零差异）

| 对照组 | 结果 | 解读 |
|---|---|---|
| 末音节对照·小朱 | 0/3 | 不误报 |
| 末音节对照·小陈 | 1/3（仅 `blind-202`） | 残差就这一条 |
| 末音节对照·小助手 | 0/3 | 不误报 |
| 缺首字呼叫 | 0/3 | 不误报 |
| `snr0/-3` 强背景正例 | **仅 1/15 通过，且全程无 `route=7` 候选** | 召回大头卡在前端不出候选 |
| 慢速 | 9/9 通过 | 0.85 门槛无副作用 |
| 音高代理 | 3/3 通过 | 儿童/高音路（route 4/5）未被 0.85 伤到 |
| 700ms 停顿 | 0/3（`complete≈0.08`） | 旧门槛 0.30 也拒，不是 0.85 造成的新损失 |

- R23b 与 R24b 在 48 条上**逐条零差异**，无回归；全程连一条 `route=7` 候选都没出现过。
- 结论：R24b 可以安全收口（相对 R23b 不退化，18 条上 +2 TP / −1 FP 与 R24 相同），但**继续调 `verify11.c` 的复核门槛已经提不动召回**。

## 二、R23b 到 R24b 的改动（按 Muse 描述重建，review=7 已确认加法）

| 文件 | R24b 改动 | 本分支实现 |
|---|---|---|
| `source/wake13.inc` | wake13 等待期内，wake19 最近 6 帧 ≥3 帧 >5 且峰值 ≥6，记 `cross24=1` | `cross24` 作为候选 JSON 字段 `"cross24":1` 随行传给门控，避免与事件循环抢同一全局变量；在等待窗重置时清零 |
| `source/gate5.c` | 背景通道（`review=3`）且 `cross24` 时升为 `review=7` | 抽出 `kws_route_for()` / `kws_route_r24b()` 纯函数并加单测；只有 route 3 + cross24 才升 7 |
| `source/verify11.c` | `review=7` 增加补检路径：辅助分 ≥0.90 且完整度 ≥0.90；主通道 `max_gap_ms≥500` 时完整度门槛 0.30→0.85 | route 3/7 共用背景分支并 CALL `(aux>=.90f && complete>=.90f)`（**加法**，已与 `r24b.patch` 核对一致）；`dispersed21` 的 cutoff 由 `0.30f` 改为 `0.85f` |
| `source/build.ps1` | 输出名 `gate-r24b-lab` | 未改（保留 `-OutFile` 参数，避免破坏 R23b 的命令与哈希核对） |

## 三、各路由的判定式（R23b 基线 + R24b）

`temporal11.c` 的 `allow10(prob,aux)`：
`(prob≥0.30 && aux≥0.20) || (prob≥1e-5 && aux≥0.50) || (prob≥1e-6 && aux≥0.90)`。

`verify11.c`（本分支行号）：

| route | 来源 | 放行条件 |
|---|---|---|
| 0 | 主检测 live（有 `l2_passed`） | 先过 `prob<1e-4 && aux<0.98` 拒绝 → 再过 `allow10`/`prob≥1e-8 && aux≥0.995`/`wake13_review && aux>.9` 之一 → 完整度 ≥ `dispersed21 ? 0.85 : 0.05`（R23b 是 0.30；`allow10` 为假时 0.50） |
| 1 | wake13/wake19 辅助，非 consensus、无尾段重叠 | 同主路径的通用 else 分支（cutoff 0.05/0.50，`wake13_review=1` 时 `.85` 弱一致下限、`aux<.50` 拒绝） |
| 2 | 辅助 consensus | **绕过完整度**（`complete>=0 || wake13_review==2`），R23b 交接已列为观察项 |
| 3 | 辅助有尾段重叠（`rms≥.006` 且后 400 ms RMS ≥20% 整段 RMS） | `(aux≥.98 && complete≥.30) || (aux≥.85 && prob≥1e-4 && complete≥.50)` |
| 4 | wake19 `strong19=1`（peak≥7） | `aux≥.90 && complete≥.50`（**不看 cnn**） |
| 5 | wake19 `strong19=0` | `aux≥.90 && complete≥.50 && prob≥1e-6` |
| 7 | R24b：route 3 且 `cross24` | route 3 的条件 **OR** `aux≥.90 && complete≥.90`（加法实现） |

- `dispersed21` 只在主检测（`!is_run6`）且 `timing21(line,"\"max_gap_ms\"")>=500` 时为 1（`gate5.c:779`）。watch13/wake19 的行没有 `max_gap_ms`，`timing21` 返回 −1，因此不会进入 0.85 分支。
- **route 4/5 不经过 `dispersed21`/0.85，也不经过 route 7 补检**：这正是 `blind-202`（route=5、gap=280、complete=0.989）的盲区。

## 四、把实测数据代回判定式（合流对齐）

### 4.1 `blind-202`：实测与第四节预测条件逐条对照

此前按 R23b 判定式推出的「R24b 能拦住 `blind-202` 的充要条件」是：
`route=0 ∧ max_gap_ms≥500 ∧ 通过弱一致检查 ∧ 走 allow10 ∧ complete∈[0.30,0.85)`。

实测 `route=5、gap=280ms、cnn=0.0489、aux=0.9987、complete=0.989`，**五条全部不成立**：

| 条件 | 实测 | 是否满足 |
|---|---|---|
| route=0（主检测 live） | route=5（wake19 支路） | 否 |
| max_gap_ms≥500 | 280 ms | 否 |
| complete∈[0.30,0.85) | 0.989 ≥ 0.85 | 否（即使 dispersed=1 也会过 0.85） |
| 经过 review=7 | 未经过（不是 route 3） | 否（且 route 7 的 clause 1 `aux≥.98 && complete≥.30` 本来就会放行） |
| cnn 被拦住 | route 5 要求 `prob≥1e-6`，实测 0.0489 是下限的约 4.9×10⁴ 倍 | 否 |

→ 结论：R24b 的 `route 7` 补检与 0.85 长间隔门槛对 `blind-202` 都够不到；它是在 `route=5` 的 `aux≥.90 ∧ complete≥.50 ∧ prob≥1e-6` 下放行的。**route 4 甚至不看 cnn**，同样的分数形状走 route 4 也会放行（`test_gate.py` muse.blind202.route4_measured_fp 已钉住）。

去重的副作用：`gate5.c` 的 DUP 检查在评分前执行，只有 ACCEPT 才更新 `g_last_forward_fed`（1000 ms 窗口）。因此 `blind-202` 被放行后，同句另一个检测器的候选会被记成无独立分数的 `DUP`——如果想在 R25 里改用「双检测器一致」来拦截近音，别把所有责任都算在已评分的那一条上，需先把去重顺序或 DUP 日志补上。

### 4.2 6 条共同漏报：代回各路由

| 样本 | 实测 aux / complete | 当前判定式下为什么过不了 | 能否被 route 7 补回 |
|---|---|---|---|
| `audit12-114` | 0.9958 / 0.436 | 若在 route 3/7，clause 1 (`aux≥.98 && complete≥.30`) 会放行 → 说明它**不在背景 3/7**；route 4/5 要求 `complete≥.50` 被 0.436 卡住；route 0/1 在 `allow10` 为假（cnn<1e-6）时 cutoff 变 0.50，也被 0.436 卡住。R24b 的 0.85 只对 route 0 且 gap≥500 生效，但 R23b 的 0.30 会放过 0.436，与「三版都漏」矛盾，故不是该配置 | 否（route 7 补检要求 complete≥0.90；clause 1 又要求它在 route 3/7——若在早已通过） |
| `audit12-206` | 0.8873 / 0.7018 | aux 低于 route 4/5 的 0.90；route 3 clause 2 需要 `cnn≥1e-4`（aux≥.85 且 complete≥.50 已满足）；route 0 在 `cnn<1e-4` 时被弱一致（aux<0.98）拒；route 1 在 `cnn<1e-5` 时 `allow10` 为假被拒 | 否：route 7 新增门槛是 `aux≥0.90`，0.8873 差 **0.0127** |
| `mixed0.02-61` | 0.7606 / 0.1858 | aux 低于 route 3 clause 2 的 0.85，也低于 route 4/5 的 0.90；route 0/1 在 cnn<1e-4 时弱一致拒 | 否（aux<0.90，complete<0.90） |
| `mixed0.02-97` | 0.5079 / ≈0 | 完整度≈0，非 route 2 的最低 cutoff 0.05 也过不了；aux 低于所有 0.85/0.90 门槛 | 否 |
| `test-110` / `test-697` | 无候选、无 HIT | 前端根本没触发，门控/verify11 没有输入 | 否（不在 verify11 范围） |

→ 这 6 条里没有一条落在 route 7 的可恢复交集
`route=3(→7) ∧ cross24 ∧ 0.90≤aux<0.98 ∧ cnn<1e-4 ∧ complete≥0.90` 内；与 48 条对照「全程零 route=7 候选」一致。
→ 也说明：**继续放宽/收紧 `verify11.c` 二次判定门槛不是主战场**：`audit12-114` 卡在 0.50 完整度线下，`audit12-206` 卡在 aux 0.90 线下 0.0127，`mixed0.02-61/97` 是 aux 与 complete 双低，`test-110/697` 则压根没有候选。

### 4.3 48 条对照对 R24b 的收口意义

- 慢速 9/9、音高代理 3/3 全过 → 0.85 门槛没有伤到这两组；700ms 停顿 0/3 是 `complete≈0.08` 被旧 0.30 门槛同样拒绝，不是新回归。
- `snr0/-3` 15 条正例仅 1 条通过且零 `route=7` 候选 → 强背景下的召回瓶颈在**前端候选触发**，不在门控复核。
- 因此 R24b 可作为 R24 系列的收口版（不退化、有小幅净收益、有单测与延迟埋点），R25 转向系统级瓶颈。

## 五、R25 下一步技术建议

按预期收益排序。

### P0：前端候选触发 / 增益（主要漏报来源）

- **证据**：`snr0/-3` 15 条正例仅 1 条过、全程零 `route=7` 候选；`test-110/697` 三版零候选。门控和 `verify11.c` 没收到候选，改阈值无用。
- **代码事实**（本仓库）：
  - `watch13.inc` 的候选触发跑在原始环形缓冲上：wake13 需近 6 帧 `recent[j]>7` 至少 3 票且 `pcm_rms > .0015` 才保持 `hold`；wake19 需近 6 帧 `fast[j]>5` 至少 3 票且峰值 `mx>=6`（`logit19`）。这些阈值在门控之前，强背景/低 SNR 下 logit 可能整体偏低。
  - `gate5.c` 的公共线性增益只在 `rms<0.025` 时施加（`min(10, min(0.025/rms, 28000/peak))`），且在候选产生**之后**、复核之前；它帮不到前端触发。
  - `cross24` 只在 wake13 等待窗内发生；wake13 压根不触发时 `cross24` 永远是 0。
- **建议动作**：
  1. 先补观测：请在 Muse 回放日志里（或给 `watch13.inc`/`gate5.c` 加仅在 stderr 的调试字段）提取 `snr0/-3` 与 `test-110/697` 的 wake13/wake19 峰值 logit、票数、段 RMS；确认是「差一点」还是「差很远」。
  2. 在**不碰 `lag_ms`、不破坏 R23b 电视误唤醒结论**的前提下，评估限幅/AGC 前移或第一级触发阈值下调（含 `rms` 门槛、`votes` 次数、peak logit 门槛）；也可做低 SNR 专用二次扫描路径（复用 R22 的混合背景候选思路，只在主检测接近阈值时触发）。
  3. 任何前端改动都要用 48 条面板 + 现有电视/干扰负例回归，确认不重新打开 R23b 的电视误唤醒口子。

### P1：`route 4/5`（wake19 支路）近音词误报

- **证据**：`blind-202` 走 route 5，`aux=0.9987、complete=0.989、cnn=0.0489` 放行；route 5 的 cnn 下限只有 `1e-6`，route 4 完全不看 cnn。末音节对照里 12 条只有小陈的 `blind-202` 1 条误报（小朱 0/3、小助手 0/3、缺首字 0/3），残差很窄。
- **建议动作**（拿到数据再定数值，不要盲改）：
  1. **提高 route 4/5 的 cnn 下限**：先让 Muse 导出所有经由 wake19 路通过的正例（音高代理 3/3、慢速 9/9、正常唤醒里走 route 4/5 的）的 `cnn/aux/complete/cross24`，在「高于近音 0.0489、低于真实 wake19 正例」之间选阈值（例如先看 cnn 下限是否可抬到 0.10～0.20；若正例 cnn 更低就不能只靠它）。
  2. **要求 wake13 一致（`cross24`）才放行 wake19-only 候选**：需先确认音高代理 3/3（儿童/高音是 wake19 路的设计目的）是否也有 `cross24=1`；如果没有，这条会误伤儿童召回，只能作为高置信子条件使用。
  3. **去重顺序/观测**：`blind-202` 有一条被 DUP 隐藏的无分数候选；若要靠「双检测器一致」判近音，需要先让 DUP 记录被隐藏候选的 `route/score`，或把去重挪到评分后，避免掩盖证据。
  4. 保留后验兜底：在 route 4/5 上加入近音保护（如 cnn 与 aux 的联合条件，或针对「你好小陈/小朱/小助手/缺首字」的二次负例校验），并用 12 条末音节对照回归。

### P2：R23b → R24b 收口

- `review=7` 已确认加法且与 `r24b.patch` 一致，无需改判定式；`dispersed21` 的 0.85 已验证不伤慢速/音高对照组，700ms 停顿本来就拒。
- R24b 相对 R23b 在 18 条面板 +2 命中、−1 误报（与 R24 相同），48 条零差异；可按「不退化候选」收口，等 P0/P1 的 R25 改动再进客厅影子/延迟采样。
- R25 回归门槛建议：18 条面板 ≥ 5/11 命中、≤ 1/7 误报（目标把 `blind-202` 转为拒），48 条零回归（慢速 9/9、音高代理 3/3、`snr0/-3` 与 `test-110/697` 有提升），另加电视/干扰负例检查。

### P3：需要 Muse 补齐的数据

1. `snr0/-3` 与 `test-110/697` 的**前端**：wake13/wake19 的峰值 logit、票数、RMS（以及是否被 `rms`/帧数门槛挡住），确认「差一点」还是「差很远」。
2. `audit12-114/206`、`mixed0.02-61/97`：各自的 `route`、`cross24`、`cnn`、`max_gap_ms`（这轮只回报了 `aux/complete`）。
3. 音高代理 3/3、慢速 9/9 等 wake19 路正例的 `route/cnn/aux/complete/cross24`，用于标定 P1 的 cnn 下限。
4. `blind-202` 被 DUP 隐藏的那条候选的检测器来源与分数（必要时临时关去重或记录 DUP 详情复跑）。

## 六、其他代码层观察（与漏检/误报、时延有关的硬事实）

1. `temporal10` / `complete12` 都要求 `n==42`（编码器有效帧数），否则返回 −1，门控按 `score=?` 拒绝。`r23b.sh` 设 `VERIFIER_SEG_MS=1760`；`gate5.c` 默认值是 `2500`（第 92 行），若不经 `run.sh` 直接启动，段长变化导致帧数 ≠42 时会**全部 fail-closed**。上线/回放脚本必须保持 1760。
2. watch13/wake19 产生的辅助事件行（`watch13.inc`）**没有 `lag_ms` 字段**。网关解析为 `None`、Core 侧 `heard = ts`、`wake_end_cursor = cursor - 0`、`HM_LX04_CUE_DURING_CAPTURE` 的 `remaining_ms = 1500 - 0`。这会把门控复核（约 1 秒量级）与候选等待漏掉，既影响 `mid_segment_wake_trigger` 的 `pre_wake_ms` 判定，也影响 ack 过期判断——正是 R23b-plan 警告「不要把整段延迟写进共用 lag_ms」的原因。正确做法是另加字段（见 `R24b-latency-instrumentation.md`），不要改 `lag_ms`。
3. `fragmented21(line, g_seg_ms)` 在门控里对主路径把 `g_seg_ms` 当整词时长上限（`wake_dur_ms > g_seg_ms && max_gap_ms ≥ 1000` 拒）。`r23b.sh` 设 `VERIFIER_SEG_MS=1760`，所以现网口径是 `wake_dur_ms > 1760` 才配合长间隔判碎片；若不经脚本启动走默认 `2500`，整词上限会同步放宽到 2500（且如第 1 条所述，帧数不匹配会先 fail-closed）。
4. route 2（consensus）在 `verify11.c` 里 `prob=complete<0 ? -1 : (complete>=cutoff || wake13_review==2)`，完整度实际不起作用（`complete>=0` 即过）。R23b 交接文档已点名第 2 路有绕过完整度可能；本分支用一条特征化断言把现状钉住（`test_gate.py` r24b.34），后续若收紧该路，用例会直接提示更新。
5. `timing21` 对缺失/负数/超过 60000/引号/尾随字符均返回 −1；`dispersed21` 与 `fragmented21` 因此**fail-open**（解析失败按非 dispersed 处理，走 0.05 低门槛）。上游网关的 `parse_event_line` 用 `serde_json` 严格解析，正常情况下不会遇到这些坏值，但替换行/旧驱动时值得留意。
6. 去重只按 `g_last_forward_fed`（仅 ACCEPT 时更新，窗口 1000 ms）。被拒候选不记录，同一句可被重复送审；`[lat]` 日志新增了 800 ms 锚点窗口的 `repeat` 标志与 `kws_gate_summary.repeat_ratio`，直接回答 R23b-plan「同一句排队复核两次的占比」。DUP 检查在评分前，隐藏的候选没有独立分数（见 4.1）。
7. `cross24` 若按 Muse 描述用全局变量在 watch13 与事件循环间共享，watch13 在下一轮循环清零时事件循环可能尚未读走 → 漏标。本分支改为把 `cross24` 写进候选 JSON 行（`"cross24":1`），由门控 `kws_cross24(line)` 解析，无竞态；网关 `serde_json` 解析时忽略未知字段，向后兼容。

## 七、本分支已做的验证

- `python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc`：**121 项检查全部通过**（前一版 91 项 + 新增 30 项 Muse 实测回归：`blind-202` 的 route 5/4 放行、gap 280 不触发 dispersed、complete 0.989 即使 dispersed 也不拦、route 7 clause 1 也放行；`audit12-114` 的 route 4/5 complete<0.50、弱 cnn cutoff 0.50、dispersed 0.85、route 3/7 clause 1；`audit12-206` 的弱 aux 拒、route 3 cnn 1e-4 边界、route 7 aux 0.8873 差 0.90、route 4/5 aux<0.90；`mixed0.02-61/97` 的 aux/complete 边界）。环境无 gcc/clang，使用工作区 `/workspace/.tools/cc`（Zig 0.17.1 `zig cc`）。
- 全部 5 个 C 源文件（`gate5.c`、`verify11.c`、`temporal11.c`、`complete12.c`、`fbank.c`）用 `zig cc --target=arm-linux-musleabihf -mfpu=neon -c` 编译通过（替代 NDK 语法/类型检查；`usleep` 隐式声明为原代码既有告警）。
- 未执行、也做不了：模型回放、`gate-r24b-lab` 构建产物对比、客厅上机、Rust Core/Gateway 重建。

## 八、仍待补与下一步

1. `R24b-validation.md` 与 `R24b-followup.md` 的原始文件目前只在本地电脑（未入库）；本文数字来自 Muse 回报的转录，若需逐条审计请把两份文件纳入仓库或补附 CSV。
2. 第五节 P3 列出的补齐字段（前端 logits、`audit12-114/206` 等的 route/cnn/gap、wake19 正例分数、DUP 隐藏候选）。
3. R25 改动尚未实现：P0 前端触发/增益与 P1 route 4/5 近音防护都需在拿到 P3 数据后另开分支，按 18 条 + 48 条 + 电视负例回归验证；在本分支只固化了当前规则和实测回归基线。
4. 客厅音箱仍运行 R23b（`gate-r23b`），本分支未上机、未推送。
