# R25：双锚点复核、延迟拆解与末音节模型方案

2026-12-22。基线 `feat/r24-prep-latency-and-tests`（`c001725`），分支 `feat/r25-dual-anchor-and-latency`。**未上机、未动 `main`（`c96b7ff`）、未触碰客厅现场 `192.168.0.192:5555`。**

> 证据边界同 R24b：Muse 的 `R25-validation.md` 在本地电脑（`D:\Codex\2026-12-20\lx04\outputs\R24-validation\`），不在仓库；本文引用的硬数字来自主代理转录的 Muse 回报。规则/状态机部分来自本仓库源码，并已用 `test_gate.py` 以合成帧和实测数值钉住。

## 0. 本轮 Muse 实测硬数据（输入）

| 项 | 结果 |
|---|---|
| `[lat]` panel 回放 13 行 | `review_ms` 中位 **1083 ms**；决策锚点年龄中位 **1640 ms**（`anchor_age_decision_ms`） |
| `panel3` 72 条（18 正 / 54 负） | 负例误唤醒 **1/54**（仅 `blind-202`「你好小陈」）；正例 **14/18**，漏的 4 条全是前端无候选 |
| `gate-weak` 弱票（峰值≥8 + 任一陪跑帧>5） | 尖峰候选救回 4/4、负例零新增；最终 ACCEPT 仅 `hold-216`，另 3 条被二次判定拒绝；回归丢 `audit12-91`（弱票提前触发把锚点前移，`aux` 掉到 0.877） |
| Muse 结论 | 弱票单独上不是净收益；必须**锚点保持强票位置**或**双锚点复核**；下一个瓶颈是 route 3 二次门 |

---

## 1. 双锚点 / 强锚点保留机制（已实现）

### 1.1 状态机与不变量（`source/anchor25.h`，纯函数）

`watch13.inc` 现在每 80 ms hop 调用一次 `anchor25_step()`，不再内联维护触发/锚点状态。
输入是最近 6 帧的 wake13 统计（`votes`=帧>7 数、`high`=帧>11 数、`ge5`=帧>5 数、`best`/`off`）和 wake19 统计（`nv`、`mx`/`of`）。

| 分支 | 条件 | 行为 |
|---|---|---|
| 强 wake13 票（基线） | `(!waiting \|\| fast_path) && votes>=3` | 锚点=`end-off*1280`，`waiting=5`，`weak_only=0`，`has_strong=1`，与 R23b/R24b **逐字段一致** |
| R25 弱/尖峰票 | `!waiting && weak && (best>=8 && ge5>=2)` | 锚点=`end-off*1280`，`waiting=5`，`weak_only=1`，`alt_anchor=anchor`（Spike anchor） |
| **强锚点保留/升级** | `waiting && !fast_path && weak_only && votes>=3` | 用强票自己的锚点 `end-off*1280` 替换，**重置 `waiting=5`**，`weak_only=0`，清空 alt；之后发射的候选与「只有强票（audit12-91 基线）」**同一锚点、同一发射 hop**，因此 `aux/complete/route` 不变 |
| wake19 票（基线） | `!waiting && nv>=3 && mx>=6` | 不变（`waiting=6`，`strong19 = fast_path && peak>=7`） |
| 共识 / cross24 | `waiting && !fast_path` 时 `high>=4` → `strong=1`；`nv>=3 && mx>=6` → `cross24=1` | 不变 |
| 双锚点尾锚更新 | `waiting && !fast_path && weak_only && v_now>5` | `alt_anchor = max(alt_anchor, end)`：look-ahead 窗口内最后一个 wake13 logit 仍 >5 的 hop 作为**尾锚** |
| 发射 | `--waiting==0` | `out_alt=1` 当且仅当 `weak_only` 且 `alt_anchor != anchor` |

- `WAKE13_WEAK=0` 时 `weak=0`，状态机与 R24b 完全等价（`test_gate.py` `a25.spike.disabled_when_weak0` 等用例钉住）。
- `watch13` 发射行：弱票候选带 `"alt_fed_samples":<samples>`（仅当 `out_alt=1`）；`fed_samples` 仍是原锚点（尖峰帧），网关对未知字段向后兼容（同 `cross24` 的先例）。
- 日志：`[wake13] candidate fed=… peak=… cross24=… weak=… alt=…`。
- 轮询睡眠从 10 ms 降到 2 ms，减少候选入队抖动（≤8 ms，不影响判定）。

### 1.2 双锚点复核（`gate5.c` + `gate25.h`）

- `kws_alt_fed()` 解析 `alt_fed_samples`；`kws_dual_span_ok(primary, alt)` 要求 `alt > primary` 且跨度 ≤ `KWS_DUAL_MAX_SAMPLES`（10 hop = 800 ms；实际尖峰锚最多落后触发 hop 5 hop，尾锚最多提前 4 hop，最大 9 hop）。
- 复核循环（`gate5.c` 中 `else if (got >= 32000)` 分支）：
  1. **pass 0**：按原逻辑在主锚点上抽段、加线性增益、算 `route`、调用 `verifier_score()`。所有现有日志/门槛/字段不变。
  2. 仅当 pass 0 **被拒**（`score>=0` 但 `< thr`）且 `DUAL_ANCHOR=1`、`alt` 合法时，**pass 1**：在尾锚上重新抽 1760 ms 段（+≤160 ms 缓冲上下文）、同样的 RMS 地板与弱候选增益，按同一路由规则（含 consensus/overlap/cross24/dispersed）重新判定。
  3. pass 1 ACCEPT：用 `kws_patch_anchor()`（`gate25.h`）把转发 JSON 行的 `fed_samples`/`fed_ms` 原地改成被接受的尾锚（支持位数变化时在事件缓冲内 memmove，容量不足时回落主锚并打日志）。`g_last_forward_fed`、`ev.fed_samples` 同步改到尾锚，`[R21e]`/DUP/延迟日志均以尾锚为准。
- 阈值/公式全部复用 `verify11.c`（`route25.h`）；双锚点不放宽任何门槛，只是用同一门槛检验第二个对齐位置。`DUAL_ANCHOR=0` 可做 A/B。
- `[lat]` 新增字段：`dual`（是否跑了 pass 1）、`reason`（二次判定原因）、`cnn_skipped`、`r_fbank_ms / r_ort_ms / r_cnn_ms / r_aux_ms / r_complete_ms`；`REJECT` 日志末尾带 `reason=`。

### 1.3 route 3 二次门为何拒绝另外 3 条尖峰正例（分析 + 实测入口）

`verify11.c` 的 route 3/7（背景通道有尾段重叠）放行条件是三条 **OR**：

1. `aux ≥ 0.98 && complete ≥ 0.30`（clause 1）
2. `aux ≥ 0.85 && cnn ≥ 1e-4 && complete ≥ 0.50`（clause 2）
3. `cross24=1(review=7) && aux ≥ 0.90 && complete ≥ 0.90`（clause 3，R24b 加法）

因此一条尖峰正例被 route 3 拒绝，只能是以下之一（或组合）：

| 可能原因 | 具体条件 | 与「弱票锚点」的关系 |
|---|---|---|
| A. `aux` 落在 [0.85, 0.98) 且 `cnn < 1e-4` | clause 1 差 aux，clause 2 差 cnn | 锚点偏早 → 对齐变差；`audit12-91` 前移后 `aux=0.877` 同型 |
| B. `aux` 落在 [0.85, 0.98) 且 `complete < 0.50` | clause 1 差 aux，clause 2 差 complete | 锚点偏早 → 尾段不完整（completeness 低） |
| C. `aux ≥ 0.98` 但 `complete < 0.30` | clause 1 差 complete；clause 2 也差 complete | 尖峰只覆盖词头/单音节，完整度极低 |
| D. `aux < 0.85` | clause 1/2 均差 aux | 波形/锚点离真实词尾更远 |
| （若 `cross24=1` 且 `aux≥0.90` 但 `complete<0.90`） | clause 3 差 complete | 同上，尾段不完整 |

- 这 3 条的原始 `aux/cnn/complete` 目前不在本环境（`R25-validation.md` 未入库），无法逐条定死是 A/B/C/D 哪一格；但从 `audit12-91` 的实测（锚点前移 1–2 hop → `aux` 0.90→0.877）看，**弱票锚点对齐偏移 → A/B 是最可能的原因**，而这两格正是尾锚复核（`alt_fed_samples`）能直接改判的区间。
- 为下一轮实测可直接确认：`verify11.c` 现在对每条 route 3/7 输出
  `[C25] route3 r7=<0|1> prob=<…> reason=<…>`，`reason` 是符号化失败标签：
  - 通过：`accept_c1` / `accept_c2` / `accept_c3` / `accept_c1+c3`
  - 拒绝：`rej|c1:aux+comp|c2:cnn|c3:comp` 这类，逐 clause 列出失败维度（`aux`、`cnn`、`comp`）
  - 同一 `reason` 也写入 `[lat]` 的 `"reason"` 字段与 `REJECT … reason=` 日志。
  若 3 条尖峰正例在 pass 0 的 `reason` 是 `c2:cnn` 或 `c2:comp`、而 pass 1（尾锚）出现 `accept_*`，则双锚点假设被证实；若两条都是 `c2:cnn` 且尾锚也拉不回，则确认瓶颈在判别模型层（第 3 节）。
- 另注意：route 判定里 `overlap`（`rms≥.006 && 末 400 ms RMS ≥ 20% 整段`）也取决于锚点对齐；锚点过早可能把本应 route 3 的片段判成 route 1（cutoff 0.05/0.50，反而更松），但被拒的 3 条既被明确称为「route3 二次门拒绝」，说明它们 `overlap=1` 确实进了 route 3 分支，受上述三 clause 约束。

### 1.4 单测与回归（`test_gate.py`，121 → **196 项全过**）

新增 75 项，全部用 `/workspace/.tools/cc` 编译运行：

- `a25.*`（30 项）：强票基线等价（锚点/4 hop 发射）、弱票触发门槛（`peak≥8 && ge5≥2`）、尾锚跟踪与 `out_alt`、强锚点保留升级后与基线（`weak=0`）同锚点同 hop、强等待期内弱票不重触发、`cross24` 在弱等待期累计、wake19 触发及强 wake13 覆盖。
- `g25.*`（20 项）：`alt_fed_samples` 解析边界、跨度过大/过早拒绝、JSON 行 `fed_samples`/`fed_ms` 位数增/减重写（含 `*plen`/`nl` 联动）、容量不足拒绝且不改原行。
- `r25.r3.*` / `r25.r45.*`（16 项）：route 3/7 三 clause 边界与 `reason` 标签（含 `blind-202` 型、早锚点型 `rej|c1:aux|c2:cnn`、route7 `c3` 补检）、route 4/5 边界。
- `r25.lazy.*`（5 项）：惰性 CNN/complete 路径与完整公式等价（route 4 不看 cnn、route 3 clause1、route 7 clause3、clause2 必须 cnn、route 5 前缀拒绝）。
- 原有 121 项（R23b/R24b/Muse 实测回归）全部保持通过。

编译检查：5 个 C 源（`gate5.c` / `verify11.c` / `temporal11.c` / `complete12.c` / `fbank.c`）用 `/workspace/.tools/cc --target=arm-linux-musleabihf -mfpu=neon -O2 -Wno-implicit-function-declaration -c` 全部通过（`usleep` 隐式声明是原代码既有告警）。

---

## 2. 延迟结构拆解（`review_ms=1083` / 锚点年龄 `1640`）与已落地优化

### 2.1 1640 ms 的构成（按代码路径）

`[lat]` 定义（R24b 埋点，未改语义）：
- `anchor_age_review_ms = (ring_write_samples@review_start − fed_samples)/16`
- `anchor_age_decision_ms = (ring_write_samples@decision − fed_samples)/16`
- 实测中位：`anchor_age_decision ≈ 1640`，`review_ms ≈ 1083` ⇒ **`anchor_age_review ≈ 557 ms`**。

`anchor_age_review`（wake13 辅助路径）的固定来源：

| 来源 | 代码位置 | 量级 |
|---|---|---:|
| 触发后固定等待窗 | `anchor25.h`：`waiting=5`，同 hop 递减 → 触发 hop 之后再等 4 个 80 ms hop | **320 ms** |
| 锚点回看 | `anchor = end − off*1280`，`off` 是最近 6 帧里最大 logit 的帧龄（0…5） | **0–400 ms** |
| hop 上下文与调度 | 每 hop 提取 `end−1320…end+40`（+2.5 ms）；`watch13` 线程轮询 sleep（原 10 ms → 现 2 ms）；线程若被 ORT/主循环抢占会累积滞后（`available>end+16000` 即 >1 s 才重置窗口） | 数 ms–数百 ms（波动源） |
| 门控事件循环 | poll 立即返回，无固定延迟；复核期间事件循环阻塞（见 2.3） | 队列延迟 |

> 说明：等待窗 320 ms 用于累积 `consensus`（`high>=4`）和 `cross24`（route 3→7 的加法条件），以及尾锚 look-ahead；直接砍等待 hop 会改变路由判定，需整板回放验证，本轮不默认改（列为实验旋钮，预计每减 1 hop ≈ −80 ms）。

`review_ms`（`gate5.c` 中 `t_rev0 → t_rev1`，包住 `verifier_score()`）内部（`verify11.c` 原实现，全部同步执行）：

| 阶段 | 代码 | 计算量（VERIFIER_SEG_MS=1760，28160 样本） |
|---|---|---:|
| fbank | `fbank_extract()`：176 帧 × (400 窗 + 512 点 radix-2 double FFT + 80 mel×256) | 约 0.8M 复数 FFT 蝶形 + 3.6M 点乘，**double** |
| ORT encoder | `g_cnn_ort->Run()`：`encoder_nonstream_int8.onnx`，输入 (1,176,80) → 输出 (1,42,128)，intra-op 2 线程（原硬编码） | 设备上主要候选瓶颈 |
| CNN head | `cnn_head_score()`：T=42 × 64 out × k=5 × 128 in（double，跨步 `w[d*5]` 访存）+ MLP 128→64→1 | ~1.7M MAC + 0.4M，**double** |
| aux | `temporal10()`：42×640×48 + 分类 96×4（`params11.h`） | ~1.3M MAC，float |
| complete | `complete12()`：同结构（`params12.h`，独立权重） | ~1.3M MAC，float |

注：`temporal10` 与 `complete12` 的 `center10/scale10/kernel10` 两套权重逐元素不同（已核对 `params11.h` vs `params12.h`），不能共享首层。

### 2.2 本轮已落地的低风险优化

1. **分阶段耗时埋点（零判定变化）**：`verify11.c` 的 `local_verify_cnn22_score()` 计时 5 段并写入 `verify_stage_ms[6]`，`gate5.c` 的 `[lat]` 每次复核追加
   `"r_fbank_ms"`, `"r_ort_ms"`, `"r_cnn_ms"`, `"r_aux_ms"`, `"r_complete_ms"`。
   下一轮 panel 回放一次就能把 1083 ms 分摊到具体代码段，避免盲改。
2. **惰性判定头（纯省算力，判定等价）**：按 `wake13_review` 只计算判定仍需要的模型：
   - route 4：不看 cnn → 跳过 `cnn_head_score()`；
   - route 2（consensus）：决策= `complete<0 ? -1 : 1`（既有已知绕过，保留并特征化）→ 跳过 cnn；
   - route 3/7：先算 `complete`；clause 1（`aux≥.98 && complete≥.30`）或 clause 3（`r7 && aux≥.90 && complete≥.90`）已立即可取 → 跳过 cnn；
   - route 5：先算 `complete`；若 `aux<.90 || complete<.50` 直接拒 → 跳过 cnn；
   - 其余（主路径 / route 1）照旧算 cnn。
   `cnn_skipped` 写入 `[lat]`；公式集中在 `route25.h` 并逐条与旧实现对照测试（`r25.lazy.*` + 原 121 项）。
   唯一非严格等价点是 OOM 时 `cnn_head_score` 返回 -1：旧代码会 `score_error` 拒绝，惰性路径在不需要 cnn 的分支不再因 cnn malloc 失败而改变结果（可接受，已在文档注明）。
3. **ORT 线程数环境变量**：`VERIFIER_THREADS`（默认 2，保持现状；可选 1–4）传入 `local_verify_cnn22_init()`，便于在实机测「2 线程 vs 3 线程」对 `r_ort_ms` 与主检测抢占的影响，无需重编。
4. **`watch13` 轮询粒度**：`usleep(10000)` → `usleep(2000)`（见 1.1）。
5. **候选发射/复核日志**：`[R25] dual-anchor pass=1 …`、`[C25] route3 …` 便于回放对时。

### 2.3 进一步可安全压低延迟的候选（未默认开启，按实测取舍）

| 方向 | 预期收益 | 代价/风险 | 建议 |
|---|---:|---|---|
| 把复核从事件循环线程挪到专用 worker 线程（队列串行保持次序） | 不减小单条 `review_ms`，但消除复核 1 s 内新候选/其它事件排队等待，防「同一句/强票候选被前一次复核拖老」 | 需要处理转发顺序、`wake13_review`/`dispersed21` 全局变量改参数化；改动面中等 | 若 stage 日志显示 `anchor_age_decision` 中 `review_ms` 占比持续 >60% 且 `repeat_ratio>0`，做这一步 |
| 裁剪 `waiting`（wake13 5→4，wake19 6→5） | 每条 −80 ms（锚点年龄） | 改变 consensus/cross24 观察窗，需整板回放确认零回归 | 用 env 旋钮做 A/B，确认后再默认 |
| ORT `SetSessionGraphOptimizationLevel` 由 `ORT_DISABLE_ALL` 改为 `ORT_ENABLE_BASIC/ALL`（env 控制） | 可能降低 `r_ort_ms`；冷启动变慢 | 冷启动需 < 网关就绪超时；需实机测 | 拿到 `r_ort_ms` 后测，保留 `ORT_DISABLE_ALL` 为默认 |
| `VERIFIER_THREADS=3/4` | 降低 `r_ort_ms`（若 ORT 非瓶颈则无感） | 与 live hm-kws/wake13 抢 4 核，可能抬高其它阶段 | 实机 A/B；看 `r_ort_ms` 与 `r_aux_ms` 总变化 |
| 完全相同 `fed_samples` 的重复复核加短时缓存（只缓存「同锚点已拒」） | 直接省掉 `repeat` 复核的 1083 ms 与 CPU 争抢 | 仅对逐样本相同锚点安全；同句不同锚点不能缓存 | 先看 panel 的 `repeat` 字段占比再定 |
| `cnn_head_score` 缓存友好化（float/转置权重/复现误差核对） | 小（若 `r_cnn_ms` 大再考虑） | 改数值精度可能改动边界分数 | 等 `r_cnn_ms` 数据 |
| 缩短复核段长 | 大，但 `temporal10/complete12` 硬要求 `n==42`（1760 ms），改长度= 重训/全量失效 | 不可安全做 | 不做 |

---

## 3. 末音节 / 模型层方案调研与落地路径

### 3.1 仓库内现有模型、权重、特征与训练代码盘点

| 组件 | 位置/形态 | 结构（由权重数组与推理代码核对） | 训练/导出代码 | 备注 |
|---|---|---|---|---|
| wake13 流式检测器 | `source/wake13.inc` + `wake13.h`（`w13win[400]`、`w13mel[10280]`、`w13k0..3/b0..3`、`w13head[704]`、`w13bias[1]`） | 自带 40-bin fbank（每 hop 4 帧×400 窗/320 步长）→ 88×40 历史 → 4 层 1D 卷积（40→48→64→64→64，k=5，stride 2/2/2/1）→ 线性 1 logit | **仓库无** | `step13()` 每 80 ms hop 计算；`logit13=v` |
| wake19 流式检测器 | 同 `wake13.inc`，权重 `wake19.h`（`w19k/b/head[2112]/bias[3]`） | 与 wake13 同结构，3 类头；`logit19 = logits[1] − logsumexp(logits[0],logits[2])` | **仓库无** | 与 wake13 共用同一份 `history13` 40-bin 特征；`active=0` 时跳过计算 |
| CNN 复核头 cnn22 | `source/verify11.c` `cnn_head_score()` + `cnn22_weights.h` | 对冻结 Zipformer 编码器输出（T=42,128）逐维标准化 → Conv1d(128→64,k=5,pad=2)+ReLU → max-pool+mean-pool(128) → MLP 128→64→1 sigmoid | 仅注释提到 `export_cnn22.py`（round-trip 2.43e-06），**脚本不在仓库** | 注释记录的训练集：547 条部署候选段 + jitter + 50 条纯静音 + 硬负例×8；未含「小陈/小朱/小助手」末音节对照 |
| 时序头 aux | `temporal11.c` + `params11.h` | 输入 42×128 标准化 → 5 帧×128 通道时序卷积（640→48）→ max+mean pool(96) → 4 类 softmax，取 class0 概率 | **仓库无** | `n!=42` 返回 −1（fail-closed） |
| 完整度头 complete | `complete12.c` + `params12.h` | 同 aux 结构，独立权重 | **仓库无** | 同上，`n!=42` 返回 −1 |
| 冻结 Zipformer 编码器 | 设备 `encoder_nonstream_int8.onnx`（`LOCAL_ONNX_PATH`；不在仓库） | 非流式 int8 Zipformer，输入 (1,T,80) fbank（lhotse 80-bin，`fbank.c` 精确复刻）→ (1,42,128) | **仓库无** | 证据文件 `docs/evidence/lx04-*` 记录了历史流式 chunk-16/chunk-8 模型哈希 |
| 特征提取 | `fbank.c`（80-bin lhotse，double FFT）与 `wake13.inc:frame13`（40-bin） | 两套独立 mel | — | 推理用 |
| 训练/离线脚本 | 仓库内**没有**上述任何模型/头的训练或导出脚本；`tools/audio-probe/*.py` 只做 VPM 参数/ONNX 图改写（`kws-pointwise-matmul.py`）和探针分析；`docs/移植与验收清单.md` 记录过以往 WenetSpeech 固定词头实验，但无代码入库 | | | 需要新建 |

结论：**仓库是纯推理侧**。三个已训练的复核头（cnn/aux/complete）全部面向「完整句子唤醒 vs 静音/硬负例」；没有针对末音节近音（智/陈/朱/助手）的专门判别特征，`blind-202` 实测 `cnn=0.0489`（非 0，但远高于 route 5 的 `1e-6` 下限）正说明它在编码器里有信号、需要专门的对照判别。

### 3.2 方案比较

| 方案 | 做法 | 优 | 劣 | 建议 |
|---|---|---|---|---|
| **A. 新增轻量末音节头（编码器 128 维）** | 冻结 Zipformer 编码器输出 (42×128) 不变，新增一个小头（如 1D-CNN/attention pool → 2 分类「正确末音节 vs 近音」），在复核链路里与 `route 4/5`（及可选 route 0/3）联合判定 | 复用已算好的 128 维特征，额外耗时 ~1–5 ms；改权重不动编码器和流式前端；直接针对 智/陈/朱/助手/缺首字 | 需要训练数据/脚本；近音样本少时易过拟合，必须按音色/电视素材留出 | **首选模型方案**（与既有 cnn22 头同格式可导出为 C 权重头） |
| **B. 重训/加训现有 cnn22 复核头** | 在现有训练集上加入近音负样本（小陈/小朱/小助手、缺首字、尾音截断）重训并导出 `cnn22_weights.h` | 直接抬升 `route 4/5` 的 `cnn`（`blind-202` 现 0.0489 有机会压到 1e-4 以下）；runtime 无新增结构 | 需要原训练流水线与旧 547 条段数据（不在仓库，需 Muse 本地归档）；会同时影响所有 route 的 cnn 分布，必须整板 + 电视负例回归 | **次选/并行**：与 A 共用数据，先换头、保留 C 接口即可 A/B |
| **C. 新增轻量末音节头（wake13 的 40 维流式特征）** | 在 `watch13.inc` 里复用 `history13[88][40]`，对最后 0.4–0.6 s 帧做 1D-CNN/MLP，在候选触发时给出末音节分 | 不依赖 ONNX，纯 C NEON，~1 ms；可在前端直接抬门槛/否决，省掉一整次 1 s 复核 | 40-bin 特征分辨率低；需在每次 hop 或候选时跑；对 spike 正例/弱触发召回风险需回放 | 作为 A 不可行时的降级，或用来前置过滤 `blind-202` |
| **D. 重训流式前端 wake13/wake19** | 改 `wake13.h/wake19.h` 权重 | 可同时修前端无候选 4 条 | 数据/标注量最大，最易伤 R23b 电视误唤醒结论；训练脚本完全缺失 | 不优先；留到 A/B 验证后 |
| **E. 纯规则/阈值（零训练）** | ① `route 4/5` 提高 cnn 下限、route 4 也要求 cnn；② 要求 wake13 一致（`cross24`）才放行 wake19-only | 立刻可做，5 行代码 | 需要先拿到 `wake19` 正例的 `cnn/aux/complete` 分布；可能误伤音高代理 3/3（儿童通道） | **立刻并行做数据收集**（Muse P1/P3 清单），有分布后先上最保守阈值 |

推荐顺序：**E（数据驱动）→ A（末音节头，编码器特征）→ B（顺带重训 cnn22）→ C/D 备用**。

### 3.3 可执行技术方案（R25b 模型层）

#### 数据清单（请 Muse 从本地 R24/R25 输出目录整理）

1. **回放面板逐条清单**（JSONL）：`id, group, label(0/1), wav_path, offset_samples, seg_len=28160, anchor_kind(spike/strong/tail), sop`。
   必须覆盖：
   - `panel3` 18 正例 / 54 负例（含 `blind-202`、`hold-216`、被 route 3 拒的 3 条尖峰正例）；
   - `audit12-91` 与 R24b 的 18 条隔离面板（11 正/7 负）；
   - 12 条末音节对照（小朱 3、小陈 3、小助手 3、缺首字 3）；
   - `snr0/-3` 15 条、`test-110/697`、`mixed0.02-61/97`、`audit12-114/206`；
   - 电视/干扰负例（至少现有的纯电视与长时电视回放候选段）。
2. **每条的 1760 ms 复核段 PCM**（或原始 wav + 样本偏移）：本仓库门控的切法是终点 `end_byte = fed_samples*2 + min(now_byte - end_byte, 5120)`（即锚点后最多再加已缓冲的 160 ms），起点 `end_byte - 1760ms*32000`，不足时前缀补零（见 `gate5.c` `start_byte/end_byte` 与 `gate25_extract_segment()`）；建议直接按日志 `fed_samples` 复算，并**同时导出 pass 0 主锚和 pass 1 尾锚两个切段**。
3. **每条的特征/分数 JSONL**（可直接从 `[lat]`/`[C11]`/`[C19]`/`[C23]`/`[C25]` 解析）：
   `route, cross24, dual, reason, cnn, aux, complete, max_gap_ms, rms, peak, votes, lead_ms, decision`。
4. **编码器特征缓存**（训练 A 用）：`enc` 形状 `(T_enc=42,128) float32`（小端二进制 `.f32` 或 `.npy`）——由冻结 ONNX 对上述 PCM 跑一次 `fbank.c` 同款 80-bin 特征得到。**务必用与设备相同的 fbank 参数/切段**（`fbank.c` 与 `VERIFIER_SEG_MS=1760`）。
5. **留出集划分**：按**音色/说话人 + 电视节目 + 真实口播场次**分组，严禁同一录音切片同时进出训练/测试；至少留出 2 种 TTS 音色与 2 份未参与训练的电视/口播录音。近音正/负比例建议 1:3～1:5，另混入 20–30% 纯电视/静音段防偏置。
6. **`blind-202` 被 DUP 隐藏的无分数候选**（Muse P3 遗留项）：临时关 DUP 或加 DUP 日志跑一次，确认其 `route/cnn/aux/complete` 是否也有同型信号（避免判别只看已评分的那条）。

#### 脚本清单（可直接新建在 `tools/kws/r25-model/`，均不依赖仓库内不存在的数据）

| 脚本 | 输入 | 输出/作用 |
|---|---|---|
| `extract_features.py` | 面板 JSONL + wav | 用 `onnxruntime` + 与 `fbank.c` 一致的 NumPy/lhotse Fbank 提取 `enc(T,128)`，写 `.npy` 缓存；校验与设备 `[C11]/[C25]` 的 cnn/aux/complete 复现误差（应 ≤1e-5） |
| `train_tail_head.py` | `enc` 缓存 + label + group | 训练 2 分类末音节头（可选结构：frame-wise 1D-CNN(128→64,k=5)→[max,mean]pool→MLP(128→32→1)，约 5 万参数量级；与 `cnn22` 导出格式兼容），带 group-wise 早停/阈值扫描；输出 PyTorch ckpt + 阈值 |
| `export_tail_head.py` | ckpt | 导出 C 头文件 `tail25_weights.h`（与 `cnn22_weights.h` 同风格 float32 数组），并做 PyTorch↔C 往返最大误差校验（目标 <1e-5） |
| `eval_rules.py` | 面板特征 JSONL | 离线扫 `route 4/5` cnn 下限、`cross24` 要求、末音节头阈值，按组（panel3/末音节对照/音高代理/慢速/电视负例）输出混淆矩阵与逐条变化 |
| （C 侧）`tail25.c/h` 或合并进 `verify11.c` | `enc` | 在编码器后、route 判定前算末音节分；仅作为**否决/加严**（如 `route 4/5` 要求 `tail>=T`，或 `route3 clause2` 需 `tail>=T` 替代过低 cnn），不改 `aux/complete` 语义；带 env 开关 `TAIL_HEAD=0/1` 便于 A/B |

#### 验收门槛（沿用 R24b/R25 口径）

- `panel3`：负例 ≤1/54 且 `blind-202` 转拒；正例 ≥14/18（目标 16+，含 3 条 spike 正例）。
- 18 条隔离面板 ≥5/11 且 ≤1/7（`blind-202` 转拒）；48 条对照零回归（慢速 9/9、音高代理 3/3、700 ms 停顿不动）。
- 12 条末音节对照：小陈 0/3（当前仅 `blind-202` 1/3），小朱/小助手/缺首字保持 0/3。
- 电视/干扰负例（现有纯电视长轨）零新增；`snr0/-3` 与 `test-110/697` 不回退。
- 延迟：`review_ms` 不增加（末音节头目标 <5 ms；优先在 `r_ort_ms` 已算完后复用一个 `enc` 缓冲，避免额外 fbank）。

---

## 4. 环境变量与日志速查（R25 新增/变更）

| 变量 | 默认 | 作用 |
|---|---:|---|
| `WAKE13_WEAK` | 1 | 开启 R25 尖峰/弱票（`peak≥8 && ge5≥2`）与强锚点保留/双锚点尾锚；0=逐字段回 R24b |
| `DUAL_ANCHOR` | 1 | 门控在 pass 0 拒绝后对 `alt_fed_samples` 尾锚做 pass 1 复核（跨度≤800 ms） |
| `VERIFIER_THREADS` | 2 | ORT intra-op 线程数（1–4），原硬编码 2 |
| （既有）`DISABLE_WAKE13` / `RUN6_OFF` / `VERIFIER_SEG_MS=1760` … | — | 不变 |

日志新增：
- `[wake13] candidate … weak=0|1 alt=<samples|0>`
- `[R25] dual-anchor pass=1 fed=… (primary=…) rms=… TV|quiet`
- `[C25] route3 r7=0|1 prob=… reason=accept_c1|accept_c2|accept_c3|accept_c1+c3|rej|c1:…|c2:…|c3:…`
- `[lat] {"stage":"kws_gate", … ,"dual":0|1,"reason":"…","cnn_skipped":0|1,"r_fbank_ms":…,"r_ort_ms":…,"r_cnn_ms":…,"r_aux_ms":…,"r_complete_ms":…}`
- `REJECT … reason=<同上>` / `ACCEPT … dual`

## 5. 当前验证状态与待办

已完成：
- `python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc` → **196 checks passed**（原 121 + 新 75）。
- 5 个 C 源 ARMv7 目标编译通过（zig cc，`-Wno-implicit-function-declaration` 仅掩盖原代码 `usleep` 告警）。
- 代码落在 `feat/r25-dual-anchor-and-latency` 并推送 `origin`；`main` 仍 `c96b7ff`。

未完成（需 Muse 本地 NDK/音频回放）：
1. NDK 重建 `gate-r25` 并在 `panel3` / 18 条 / 48 条 / 电视负例上跑 A/B：`WAKE13_WEAK=0 DUAL_ANCHOR=0`（R24b 基线）vs `1/1`（R25）。重点看：4 条 spike 正例是否 ≥1 条经 `dual` 转 ACCEPT、3 条 route 3 拒绝的 `reason` 标签是什么、`audit12-91` 是否完全回到基线、`blind-202` 是否仍只 1 条。
2. 用新 `[lat]` 的 `r_*_ms` 分享 `review_ms`，决定是否启用 `VERIFIER_THREADS=3`、worker 线程或裁等待 hop。
3. 按 3.3 整理数据与训练末音节头 / 重训 cnn22，回放验收后决定是否作为 R25b 默认头。
4. 本轮未做：任何实机/客厅验证、Rust 网关/Core 改动、把 `R25-validation.md` 原始文件入库。
