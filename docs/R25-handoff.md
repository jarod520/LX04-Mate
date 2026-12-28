# LX04 Mate R25 开发交接与后续重点

> [12 月 28 日客厅现场、开发验证、部署回滚与下一步](R25-tv-and-display.md)　已启用原厂动画、底部问答字幕、时钟页处理和首问保护。唤醒仍用 gate-r25。新增两次 route3/7 的 c1 误唤醒，整词与尾音规则只做离线分析。

> [12 月 27 日双评分与过夜记录](R25-paired-review.md)　首问已增加 1 秒补偿上限及诊断，双评分完成离线验证。两者均未切换到线上。

> [当前 Core 版本、测试和回滚](R25-explicit-retreat.md)　2026-12-26 已切换 lx04-r25-exit-c7bf6e199662，仍是 gate-r25。不能只用 release 目录名判断 Core 版本。

> [最新真人测试、误追问排查、会话限制与回滚](R25-ordered-and-dialogue.md)　当前追问窗口已回到 9 秒、最多 5 次。6 秒试验发生首问丢失，不能照旧复用。

> [新增验证与下一步](R25-margin-shadow.md)　route4 现场误唤醒已复现。流式尾音分数晚到，同步背景头尚未上线。另见[固定长度复核器实测与复现](R25-fixed-encoder.md)。以下为此前交接快照。

更新于 2026-12-26（北京时间）。当前开发分支 `feat/r25-dual-anchor-and-latency`（`5a32d46`），`main` 保持 R23b `c96b7ff` 未动。**本文是独立交接文档：已合流的关键结论、分支状态与后续优先级都在这里，读完即可继续开发；原始回放报告与家庭录音不入库（见文末证据边界）。**

> **证据边界与公开范围**
> 本仓库为公开仓库，只包含源码、嵌入参数、构建与测试脚本、文档与设备适配补丁；**不包含家庭录音、原始事件流、设备账号或令牌**。本文中的实测数字来自本地 PC 的离线回放与客厅 LX04 真机日志（`192.168.0.192:5555`，本地原始报告/音频不入库）。阅读时请区分：
> - **真机 / 长跑实测**：客厅 LX04 现场日志或 20h 影子长跑；
> - **离线回放**：本地 PC 上对隔离面板/真实 PCM 的重放；
> - **未验证 / 待补样本**：明确标注。

---

## 0. 接手 5 分钟清单

1. `git checkout feat/r25-dual-anchor-and-latency && git rev-parse HEAD` → 应为 `5a32d46025384575cf35e417e53ff88cdcb0a59c`；`git status` 干净；`main` 应为 `c96b7ff`，**不要推送/改动 `main`**。
2. 读本文第 1–5 节；需要细节再按第 6 节文档索引跳转。
3. 跑一次判定单测：`python3 tools/kws/field-r23b/test_gate.py <cc>` → **378 checks passed**（本仓库环境用 `/workspace/.tools/cc`）。
4. `P0` 正在等用户用手机录 ~55–60 声真人「你好小智」正例（见第 5 节）。拿到前不要动 Core，也不要再调现有 `aux`/`complete`/`cnn` 阈值硬压 `route4`。
5. 所有代码改动先落在 `feat/r25-dual-anchor-and-latency` 分支，保留环境变量开关与回滚；涉及 Core 的改动必须先过第 5 节 P1 的前置门槛。

---

## 1. 项目目标与验收口径

- **唯一目标（2026-12-22 确认）**：减少误唤醒（尤其电视背景音下），提高安静环境与电视背景音下的真人唤醒识别率，并保证追答（连续对话 / 免唤醒追问）正常，尽量逼近原厂小爱的识别体验。不需要个人声音模板。
- **验收口径（沿用的现行门槛）**
  - **影子长跑门槛**（R25 候选进入客厅）：真实电视累计 ≥ 20h、误唤醒 ≤ 0.25/h 且影子 diff 新增 = 0；含真人安静 / 电视 / 追答验收与回滚路径。
  - **`tail25` 定量门槛**（放宽 Core 段边界前）：难负例拦截率 **≥ 66.7%**（不劣于现状）或 **≥ 85.8%**（≤ 1 次/20h），同时 **真人正例误杀 ≤ 5%**。
  - **成果口径**：误唤醒看「门层 ACCEPT」与「实际出声」两层；真唤醒看「门层放行」「Core 未吞」「完整走通（亮灯→ack→聆听→回答）」逐层归因。
  - 安静对话与延迟的详细计法见 [LX04-安静对话延迟验收.md](LX04-安静对话延迟验收.md)；历史现场验收见 [开发目标与交接.md](开发目标与交接.md)。

---

## 2. 当前分支与线上状态（截至 2026-12-26）

| 项目 | 状态 |
|---|---|
| `main` | `c96b7ff`（**R23b**，保持未动；客厅回滚基线 `field-followup-a10d6446` / `gate-r23b`） |
| `feat/r24-prep-latency-and-tests` | `c001725`（R24b：`[lat]` 延迟埋点、长间隔门槛、测试 121 项） |
| `feat/r25-dual-anchor-and-latency`（当前开发分支） | `5a32d46`（`fe04365` 双锚点 → `267a208` PCM tee → `5a32d46` `route2` 守卫） |
| 客厅 LX04 运行版本 | 自 **2026-12-23 19:57 CST** 起运行 **`gate-r25`**：撤弱锚点（`WAKE13_WEAK=0`）+ `route2` 守卫 `0.20/0.20`（`ROUTE2_GUARD=1`）+ `VERIFIER_THREADS=1`（ORT `DISABLE_ALL` 不变）；**Core 未动**，回滚保留 |
| 客厅连接 | `192.168.0.192:5555`（root ADB；管理器 `/data/adb/lx04-mate/matectl`） |
| Issue #1 | 已于 **2026-12-24 14:04 CST** 关闭；其中 2026-12-05 的旧计划已过时，不再作为执行依据 |

分支提交内容（均在 `feat/r25-dual-anchor-and-latency`）：

| 提交 | 内容 | 测试 |
|---|---|---|
| `c001725` | R24b 准备：重建 cross24 补检与长间隔门槛，`[lat]` 分阶段埋点 | 121 项 |
| `fe04365` | R25 双锚点复核与强锚点保留（新增 `anchor25.h`、`route25.h`、`gate25.h`；`watch13.inc` 的 `WAKE13_WEAK`；`gate5.c` 的 `DUAL_ANCHOR` 尾锚 pass 1；`[lat]` 加 `dual`/`reason`/`cnn_skipped` 与 5 段计时；`VERIFIER_THREADS`；惰性判定头）→ [R25-dual-anchor-and-latency.md](R25-dual-anchor-and-latency.md) | 196 项 |
| `267a208` | R25 `GATEWAY_PCM_TEE=1` 只读非阻塞 PCM 分流（`pcmtee.h`，32×4096 SPSC 环，`file`/`fifo`/`unix`/`dir`），用于真实电视采集 → Shadow B → [R25-pcm-tee.md](R25-pcm-tee.md) | 309 项 |
| `5a32d46` | R25 `route2` 守卫开关（`route25.h`：`ROUTE2_GUARD=1` 预设 `0.20/0.20`，可逐字段 `ROUTE2_MIN_AUX`/`ROUTE2_MIN_COMPLETE` 覆盖）→ [R25-route2-guard.md](R25-route2-guard.md) | 378 项全过 |

> 客厅 `gate-r25` 的环境变量映射依据源码开关：`WAKE13_WEAK=0`（撤弱锚点/尖峰票）、`ROUTE2_GUARD=1`（预设 `min_aux=0.20, min_complete=0.20`）、`VERIFIER_THREADS=1`；ORT 图优化在 `verify11.c` 固定 `ORT_DISABLE_ALL`。`WAKE13_WEAK=0` 时不会产生尾锚候选，`DUAL_ANCHOR` 保持默认即可。

---

## 3. 已完成关键实测结论（不夸大）

### 3.1 20h 客厅真电视影子长跑（2026-12-22 08:26 起 → 2026-12-23 16:37 CST 收口）

- **采集与口径**：现场全程跑 `gate-r23b`（未动），用 `267a208` 的 `GATEWAY_PCM_TEE=1` 只读 tee 把客厅电视时段的真实 PCM 拉回本地 PC，切 600 秒段（10 分钟 cron 拉段，`segloop` 保留），用 Shadow B（`fe04365 (1/1)` + `VERIFIER_THREADS=1` + ORT `DISABLE_ALL` + `nice10`，后加 `ROUTE2_MIN_AUX=0.10 ROUTE2_MIN_COMPLETE=0.10`）重放，与现场日志逐段对照。客厅现场与 `main` 全程未动。
- **最终结果：20.102h / 20h**
  - 门层误唤醒 **8 条**；其中**出声 3 条**：`08:46`、`23:36`、`23:44`。
  - 影子新增 **1 条**：`23:39:40`（见下），弱锚点首次造成真实影子伤害。
  - `route2` 守卫：`0.10` 档拦 **3/5**；`0.20` 档拦 **5/5**（`route2` 真正例 `n=0`）。
  - 延迟核查：判定一致、零新增误报，CPU/延迟相对 Shadow B 无回归；**绝对数字受测试期 PC 高负载影响，尚未在安静时段硬过**。
  - 口径例外：静音 4200s 单列不计；`105719` 缺退出行是 0.5s 回收窗口竞态，维持计入；`141754` 日志 0 字节（现场 `ACCEPT=0`），证据不足、不计入。12-23 09:01 链路断连约 1 小时期间被设备 prune 的 7 段已核查：无误唤醒漏计，只损失时长。

**关键逐条样本（`tail25` 难负例来源）**

| 时刻 | 现场 / 影子 | 关键分数 | 结论 |
|---|---|---|---|
| 08:46:56（出声） | `route2`，`route2_consensus` 直通 | `peak 14.96`、`aux 0.0017`、`complete 0.044`、`cnn skip` | `route2` 无条件放行漏洞 → `0.10/0.10` 可干净拦下。（08:47:26 本人喊「退下」`route=0`、`aux 0.987`/`complete 0.996`，不算误唤醒） |
| 12:51:55（被 Core 挡） | 现场 `route1`；Shadow B `route2` | 现场 `aux 0.9836`/`complete 0.9825`；影子 `0.9852/0.9803` | 确认非真人 → `tail25` 第 2 条难负例 |
| 18:27、19:18（被 Core 挡） | 分数偏低 / `aux 0.996` | 与 `21:06` 真喊同机制 | 并入 `tail25` 难负例 |
| 23:36（出声约 17s） | 双 ACCEPT：`route2` `0.288/0.292` + 5s 后 `route0` `0.997` | 语音段提前 6 秒关闭导致 `mid_segment` 未触发 | `0.20/0.20` 能拦 `route2`（`complete 0.1054`），但同窗 live `route0 0.997` 不受守卫介入；`tail25` 要覆盖全部 route |
| 23:44（出声约 10s） | `route4` 单 ACCEPT | `aux 0.988` / `complete 0.996` | 语音段提前约 31.9 秒关闭；与 23:36 非同一节目重复；影子 B 拒绝了它 |
| 23:39:40（影子新增，不出声） | 影子 `route3`、`weak=1` | `aux 0.995` / `complete 0.517` | 现场同窗候选被拒（`aux 0.908`、`weak=0`）。弱锚点首次造成真实影子新增，分数高到任何阈值都拦不住 → **撤弱锚点依据** |
| 12-23 00:46、00:57:44（被 Core 挡） | 新 `route2` 误唤醒 | `00:57`：`aux 0.061 / complete 0.045`、`route2_low_both` | 影子守卫两条都拦下，拦截升到 3/5 |

**`gate-r25` 部署后（2026-12-23 19:57 CST 起）**

- **12-24 00:00:49 真误报并出声**：`route4`、`weak=0`、`aux 0.986 / complete 0.995`，窗口内无 `route2` —— `0.20` 守卫只管 `route2`，拦不住；回滚 `gate-r23b` 同样放过；与 `19:18`/`23:44` 同型，是 `tail25` 第 **9** 条难负例（切片与整段已保全）。
- **12-24 00:42** 新 `route2` 候选被 `0.20` 守卫干净拦下：`aux 0.003 / complete 0.010`，无出声，影子复核一致。
- `route2` 真正例仍为 `n=0`。

### 3.2 离线面板验证：`fe04365 (1/1)`、`threads=1`、ORT

- **`fe04365` 同二进制 A/B**（三面板：主 panel / panel2 / panel3）：
  - `0/0`（弱锚点关、双锚点关）：`5/11`、`16/33`、`14/18`，与 R24b 基线逐条一致（惰性判定头零变化）。
  - **`1/1`：`6/11`、`17/33`、`14/18`，负例各 1，零丢失零新增**（多救回 `test-697`、`hold-216`），与 R26 `gate-dual-r3` 逐条相同 → 双锚点已覆盖 `r3` 条件，不必再叠那行。
  - 三条尖峰：`test-697` pass 0 `rej|c1:aux|c2:cnn` 后尾锚 ACCEPT；`hold-120` `aux≈0`（模型层）；`reserved-324` 尾锚 `aux 0.228→0.706` 仍差一截。
- **耗时结构**：五段耗时中位里 **`r_ort` 922/963 ms，占 review 约 84%**，其余四段 ≤132 ms。
- **线程数**：`threads=2` 时 `r_ort` 中位 1056 ms；3 线程 CPU +26%、4 线程 +59%（现场 4 核已满）。**`threads=1`**：单核 CPU 20.6%/22.5% vs `threads=2` 28.8%（**低 22–28%**），`r_ort` 首组 914 ms（−7.5%，受负载波动），**三组判定零变化** → 进影子候选。
- **ORT 图优化**：`ORT_ENABLE_ALL` 无收益、冷启动 ~5 s→~15 s，保持 `DISABLE_ALL`。
- 前序轮次摘要（详见 [R24b-prep-findings.md](R24b-prep-findings.md)、[R25-dual-anchor-and-latency.md](R25-dual-anchor-and-latency.md)）：
  - R24b 三方回放（18 条隔离面板）：R23b 命中 `3/11`、误报 `2/7`；R24 / R24b 均 `5/11`、`1/7`，逐条无差异；48 条对照零差异。
  - R25 `[lat]` panel 13 行：`review_ms` 中位 **1083 ms**，决策锚点年龄中位 **1640 ms**；`panel3` 72 条（18 正 / 54 负）：负例 `1/54`（仅 `blind-202`），正例 `14/18`（漏的 4 条全是前端无候选）。

### 3.3 六连实测（2026-12-22 21:03–21:08，电视开着连喊 6 次「你好小智」，体感 1/6）

| 时刻 | 现场 `gate-r23b` | Shadow B | 结果 |
|---|---|---|---|
| 21:03 | 无候选 | ACCEPT `aux 0.9999` | 现场漏，影子救回 |
| 21:04:28 | ACCEPT `aux 0.935 / complete 0.972` | 无候选 | 命中，完整走通（约 1.45s 亮灯→ack→聆听） |
| 21:05:10 | 候选被拒 `aux 0.067` | 同拒 | 漏；整词被电视人声污染 |
| 21:06:10 | ACCEPT `aux 0.999 / complete 1.000` | 同 ACCEPT | **无下游（Core 吞）**，体感漏 |
| 21:07:34 | ACCEPT `aux 0.997` | 同 ACCEPT | **无下游（Core 吞）**，体感漏 |
| 21:08 | 无候选 | 无候选 | 漏（现场误撞一个「退下」HIT） |

- 门层其实放行 **3/6**（`21:04`/`21:06`/`21:07`），进入下游的只有 `21:04`。双锚点在这六连上**零贡献**；`21:03`/`21:04` 的反向翻转是流式时序抖动，**单次回放 diff 不能读作版本优劣**。
- 当天 8 条现场 ACCEPT 有 5 条无下游（含 `12:51`），全部是 Core 的 `mid_segment_wake_trigger` 丢弃，不是状态机卡住或 stale。
- **Core `mid_segment_wake_trigger`**：电视开着时 Core 语音段几乎常开；唤醒词落在已打开段中间就被直接丢弃，不亮灯、不 ack、**不看 gate 置信**——`21:06`/`21:07` 的 `aux 0.999` 照丢，`21:04` 能过只因语音段提前 0.3 秒关闭。它也是双刃剑：`12:51`、`18:27`、`19:18` 三条误唤醒正靠它才没出声，不能盲目放宽。

### 3.4 `tail25` 评测与样本边界（2026-12-24 14:51）

- **目前没有现成的 `tail25` 模型**；现有特征拦不住 `route4`：
  - 阈值硬拦 `3/3` 需 `aux < 0.9962`，会误杀真人正例 `2/4`；
  - `cnn` 对 `route4` 全 skip（拦 `0/3`）。
- **真人正例只有 4 条**；要证明误杀 ≤5% 需 **59 条**，**实差 55 条**。
- 29 条真唤醒正例中 **34% 的 `cnn < 0.01`**（最小 3.3e-06；本人 08:47 的 0.0083 也在近零簇），`cnn ≥ 0.01` 会误杀 10/29 且挡不住 `blind-202` → **`cnn` 不能作独立阈值**，只可当 tail 头弱输入。
- **难负例清单（截至 2026-12-24 00:00 共 9 条）**：`blind-202`、`12:51:55`、`18:27`、`19:18`、`23:36`、`23:44`、12-23 凌晨 `00:46`/`00:57:44`、12-24 `00:00:49`（`route4`、`weak=0`、`aux 0.986 / complete 0.995`，部署 `gate-r25` 后出声）。
- `blind-202` 相关：单特征最优也会误杀正例 3–6/37，双特征裕量仅 2.4e-6，属过拟合；该样本实为同一条 TTS 音频重复 3 次（`n=1`）。
- **合成样本库存与边界**：本地合成库 72 条火山合成 MP3（24「你好小智」+ 24「你好小纸」+ 24「你好小猪」；6 音色 2 男 2 女 2 童，各 2 正常 / 1 快速 / 1 低声）。混音 Shadow B 召回：**安静 24/24、+3 dB 16/24（67%）、0 dB 10/24（42%）**；近音负例 **0/144** 被门层拦下（因此它们不是门层 ACCEPT 级难负例）。**24 条合成正 ≠ 59 条真人正**——合成样本不能替代真人正例折算误杀率。
- **延迟复测**：相对无回归（中位约 **2.5 s** vs Shadow B **2.63 s**），PC 负载仍高，**绝对值未硬过**；`00:42` 后新 `route2` 真/误都是 0。

### 3.5 已确认有效的改动（保留在分支）

- **双锚点复核**（`fe04365`）：pass 0 被拒且存在 `alt_fed_samples` 尾锚（跨度 ≤800 ms）时做 pass 1 复核；阈值公式全部复用，不放宽任何门槛。`DUAL_ANCHOR=0` 可 A/B。`WAKE13_WEAK=0` 时逐字段回 R24b。
- **惰性判定头**：按 route 只算必需模型（route 4 不看 cnn；route 3/7 clause1/clause3 立即可取时跳过 cnn；route 5 前缀拒绝跳过 cnn），与旧公式等价，`cnn_skipped` 写 `[lat]`。
- **分阶段 `[lat]` 日志**：`dual`、`reason`、`cnn_skipped`、`r_fbank_ms / r_ort_ms / r_cnn_ms / r_aux_ms / r_complete_ms`。
- **`route2` 守卫**（`5a32d46`）：`min_aux/min_complete` 默认 0.0（旧行为不变），`ROUTE2_GUARD=1` 为 `0.20/0.20`；reason 标签 `route2_consensus` / `route2_low_aux` / `route2_low_complete` / `route2_low_both` / `complete_neg`；新增 `[C25] route2 …` 日志。
- **PCM tee**（`267a208`，`GATEWAY_PCM_TEE=1`）：只读非阻塞，不影响现场唤醒时序；默认关闭零开销。用法见 [R25-pcm-tee.md](R25-pcm-tee.md)。

---

## 4. 明确不要重复的坑 / 死路

1. **不要再调 `aux` / `complete` / `cnn` 现有阈值硬压 `route4`** —— 硬拦 3/3 需 `aux < 0.9962`，会误杀真人正例 2/4；`cnn` 对 `route4` 全 skip；34% 真唤醒正例 `cnn < 0.01`，`cnn ≥ 0.01` 会误杀 10/29 且拦不住 `blind-202`。
2. **不要启用弱锚点（`WAKE13_WEAK=1`）** —— `23:39:40` 已证伪（`route3`、`aux 0.995 / complete 0.517`、`weak=1`，分数阈值拦不住），六连零贡献。
3. **不要拿合成样本顶替真人正例验收误杀率** —— 24 条合成正 ≠ 59 条真人正；真人正例实差 55 条。
4. **不要把 `feat/r25-dual-anchor-and-latency` 直接强推 `main`** —— `main` 保持 R23b `c96b7ff` 不动；合并前需完成 P0–P2 验证并整理 PR。
5. **动 Core `mid_segment_wake_trigger` 前先补完真人样本与 `tail25` 评测** —— 放宽前须达成 `tail25` 拦截率 ≥66.7%（不劣于现状）或 ≥85.8%（≤1 次/20h）、真人误杀 ≤5%；它目前还在挡 `12:51`、`18:27`、`19:18` 的误唤醒，不能盲目放宽。
6. **其他已排除项**
   - `VERIFIER_THREADS=3/4`：CPU 分别 +26% / +59%（4 核已满）；现场保持 `1`，代码默认 `2`。
   - ORT 图优化 `ORT_ENABLE_ALL`：无收益、冷启动 ~5 s→~15 s，保持 `DISABLE_ALL`。
   - `route2` 守卫**只管 `route2`**：拦不住 `route4`（`23:44`、`00:00:49`）与同窗 `route0`（`23:36`）；`tail25` 必须覆盖全部 route。
   - 不要用单次回放 diff 判断版本优劣（流式时序抖动：`21:03`/`21:04` 反向翻转）。
   - `cnn` 不能作独立阈值（见上）。
   - 训练/评估模型必须按音色 + 电视节目 + 真实口播场次分组留出，严禁同一录音切片同时进出训练/测试；至少留出 2 种 TTS 音色与 2 份未参与训练的电视/口播录音。

---

## 5. 后续开发重点（按优先级 P0 → P3）

### P0 · 真人正例补采与 `tail25` 训练评测（当前第一优先）

- **等待中的输入**：用户用手机在客厅正常底噪（**关电视、无旁人说话**）录约 2 分钟、**55–60 声「你好小智」**。
- **收到后按顺序做**：
  1. **切分标注**：16 kHz 单声道 S16LE/WAV；逐条记录起止、标签、分组（说话人 / 场次 / 环境），按组留出。
  2. **回放复核**：用 `gate-r25` / Shadow B 回放这批真人正例，确认门层召回、`route2` 真正例（目前 `n=0`）与现有 `aux`/`complete`/`cnn` 分布。
  3. **设计 / 训练 / 离线评测 `tail25`**：在冻结 Zipformer 编码器输出 `(42,128)` 上做轻量末音节头（与 `cnn22` 同格式可导出为 C 权重头，复用已算好的 `enc`，目标额外耗时 <5 ms），与 `route 4/5`（及可选 `0/3`）联合判定；带环境变量开关（如 `TAIL_HEAD=0/1`）便于 A/B。备选：重训 `cnn22` 头加入近音负样本（需归档旧训练集）。
  4. **通过条件**：拦截 `route4` 等全 route 难负例，同时真人正例误杀 **≤5%**；难负例拦截率 **≥66.7%**（不劣于现状）或 **≥85.8%**（≤1 次/20h）。
  5. **离线验收面板**（沿用 R24b/R25 口径）：`panel3` 负例 ≤1/54 且 `blind-202` 转拒、正例 ≥14/18（目标 16+）；18 条隔离面板 ≥5/11 且 ≤1/7；48 条对照零回归（慢速 9/9、音高代理 3/3、700 ms 停顿 0/3 不动）；12 条末音节对照小陈 0/3（当前仅 `blind-202` 1/3）且小朱/小助手/缺首字保持 0/3；电视/干扰负例零新增；`snr0/-3` 与 `test-110/697` 不回退；`review_ms` 不增加。
  6. **训练/导出脚本**：仓库内目前**没有**任何模型/头的训练或导出脚本（仓库是纯推理侧）。可按 [R25-dual-anchor-and-latency.md](R25-dual-anchor-and-latency.md) §3.3 新建 `tools/kws/r25-model/`：`extract_features.py`、`train_tail_head.py`、`export_tail_head.py`、`eval_rules.py`，以及 C 侧重推理入口（`tail25.c/h` 或并入 `verify11.c`）。
- **注意**：合成样本只能用于训练增广或回归，不能折算为真人正例数量来验收误杀率。

### P1 · Core `mid_segment_wake_trigger` 段边界与吞唤醒排查

- **现象**：六连中 `21:06`/`21:07` 门层已放行（`aux 0.999` / `0.997`）却被 Core 吞掉；`23:36`/`23:44` 语音段提前 6 s / 31.9 s 关闭导致 `mid_segment` 未触发；`21:04` 能过只因语音段提前 0.3 s 关闭。当天 8 条现场 ACCEPT 有 5 条无下游，全部是 `mid_segment_wake_trigger` 丢弃。
- **目标**：排查并最小化修复段边界 / 连续唤醒逻辑（Core 上游补丁在 `core/lx04-*.patch`；R25 分支未动 Core），保留回滚与单测。
- **前置门槛**：必须先完成 P0 的真人样本与 `tail25` 评测并达到第 1 节的定量门槛，因为 `mid_segment_wake_trigger` 当前也挡下了 `12:51`、`18:27`、`19:18` 三条误唤醒。
- **可用回归入口**：`tools/field/wake-guard-replay.ps1`（`.mjs`）做段中唤醒回归（1,213 ms 前置语音触发拦截、较短语音段输入同一口令可接受）；`tools/field/observe-wake.ps1` 关联 `mid_segment` 拒绝与唤醒事件；`core/` 下补丁与 `core/build.ps1` 构建。

### P2 · 客厅真机回归验证

- **`gate-r25` 电视背景音真喊冒烟**：开着电视喊「你好小智」，确认门层放行 → Core 未吞 → 亮灯/ack → 聆听/回答完整走通；可用 `tools/field/kws-compare.ps1` / `observe-wake.ps1` 按客厅 10 次口播流程记录命中和误唤醒，同时核对无口播时无误唤醒。
- **安静时段端到端延迟绝对值复测**：相对 Shadow B 已无回归（中位约 2.5 s vs 2.63 s），但绝对值受 PC 负载影响未硬过；按 [LX04-安静对话延迟验收.md](LX04-安静对话延迟验收.md) 记录唤醒→提示→首声、首问与两次追答窗口 / 完整转写 / 播放完成。
- **现场观察**：冒烟后继续观察 24–48h 的 `gateway.log` / `core.log` 与真实误唤醒；新误唤醒样本一律保全切片并并入 `tail25` 难负例集。
- **回滚**：保留并可随时执行 `matectl stop` → `matectl activate <旧版本>` → `matectl start`（详见 `README.md` 与 [R23b-handoff.md](R23b-handoff.md)）。

### P3 · 后续模型 / 性能评估与合入安排

- **性能**：基于 `r_ort` 占 review 约 84% 的瓶颈评估轻量化 / 推理加速：复核挪到专用 worker 线程、裁剪 waiting hop（约 −80 ms/hop，需整板回放）、同锚点已拒短时缓存、`cnn_head_score` 缓存友好化（float/转置，需复现误差核对）等，见 [R25-dual-anchor-and-latency.md](R25-dual-anchor-and-latency.md) §2.3。已排除的 3/4 线程与 ORT ALL 不要再试。
- **模型**：待 P0/P1 收口后再决定是否重研 / 替换模型：A 编码器 128 维末音节头（首选）、B 重训 `cnn22`（并行备选）、C wake13 40 维流式头（降级）、D 重训前端 `wake13`/`wake19`（不优先）。
- **合入 `main`**：待 P0–P2 回归完成、延迟绝对值硬过后，再把 `feat/r25-dual-anchor-and-latency` 整理 PR 合入；此前 `main` 保持 `c96b7ff`。

---

## 6. 本地构建 / 测试入口与关键文件索引

### 6.1 源码与测试入口

```
tools/kws/field-r23b/
├── source/
│   ├── gate5.c              # 门控主流程：音频泵、候选复核循环、双锚点 pass1、PCM tee 接入、[lat]
│   ├── verify11.c           # 二级复核与路由分发（route 2/3/4/5/7），调用 route25.h
│   ├── watch13.inc          # wake13/wake19 流式检测，调用 anchor25_step()
│   ├── anchor25.h           # 双锚点 / 强锚点保留状态机（纯函数）
│   ├── gate25.h             # alt_fed_samples 解析、跨度校验、JSON fed_samples 重写
│   ├── route25.h            # 复核判定公式、惰性判定与 route2 守卫
│   ├── pcmtee.h             # GATEWAY_PCM_TEE 只读非阻塞 PCM 分流
│   ├── temporal11.c         # aux 时序头
│   ├── complete12.c         # complete 完整度头
│   ├── fbank.c / fbank.h    # 80-bin lhotse fbank（与编码器输入一致）
│   ├── wake13.h / wake19.h / cnn22_weights.h / params11.h / params12.h
│   ├── build.ps1            # ARMv7 Android API 27（NDK r27c）构建
│   └── (设备/本地) encoder_nonstream_int8.onnx   # 冻结 Zipformer 编码器，不入库
├── test_gate.py             # 378 项判定单测（从 C 源切片编译执行）
├── r23b.sh                  # 设备侧门控启动脚本（环境变量入口）
├── Mate.ps1                 # 现场安装 / 状态 / 回滚脚本
└── ONNX-Runtime-LICENSE
```

### 6.2 构建 / 测试命令

```sh
# 判定单测（本仓库环境实际执行：378 checks passed）
python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc
# 或本机 C 编译器
python3 tools/kws/field-r23b/test_gate.py cc

# ARM 交叉编译检查（5 个 C 源；R25 分支验证与本交接复核均实际执行，rc=0）
cd tools/kws/field-r23b/source
for f in gate5.c verify11.c temporal11.c complete12.c fbank.c; do
  /workspace/.tools/cc --target=arm-linux-musleabihf -mfpu=neon -O2 -Wno-implicit-function-declaration -I. -c "$f" -o "/tmp/$f.o"
done
```

```powershell
# 本地 PC（Windows PowerShell 7）用 NDK r27c 重建 ARMv7 门控
& "./tools/kws/field-r23b/source/build.ps1" `
    -Compiler '<NDK>/toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd' `
    -OutFile "$PWD/tools/kws/field-r23b/gate-r25"
# 现场切换 / 状态 / 回滚（详见 R23b-handoff.md）
& "./tools/kws/field-r23b/Mate.ps1" status -Serial '192.168.0.192:5555'
```

### 6.3 环境变量速查（R25 分支）

| 变量 | 默认 | 作用 |
|---|---:|---|
| `WAKE13_WEAK` | 1 | 1=开启 R25 弱/尖峰票（`peak≥8 && ge5≥2`）与双锚点尾锚；**0=逐字段回 R24b（客厅 `gate-r25` 设 0，撤弱锚点）** |
| `DUAL_ANCHOR` | 1 | pass 0 拒绝后对 `alt_fed_samples` 尾锚做 pass 1 复核（跨度 ≤800 ms） |
| `VERIFIER_THREADS` | 2 | ORT intra-op 线程数 1–4（**客厅 `gate-r25` 设 1**） |
| `ROUTE2_GUARD` | 0 | 1 → `route2` 守卫预设 `min_aux=0.20, min_complete=0.20`（**客厅 `gate-r25` 设 1**） |
| `ROUTE2_MIN_AUX` / `ROUTE2_MIN_COMPLETE` | 0.0 | 显式覆盖 `route2` 门槛（`[0,1]`，非法值忽略） |
| `GATEWAY_PCM_TEE` | 0 | 1=开启只读非阻塞 PCM tee；配套 `TEE_PATH`、`TEE_MODE`、`TEE_SEGMENT_SECS` 等见 [R25-pcm-tee.md](R25-pcm-tee.md) |
| （既有）`VERIFIER_SEG_MS=1760`、`RMS_THRESHOLD`、`VERIFIER_THRESHOLD_QUIET/TV`、`RUN6_OFF` 等 | — | 见 `r23b.sh` 与旧文档，未改 |

### 6.4 新增日志字段

- `[wake13] candidate … weak=0|1 alt=<samples|0>`
- `[R25] dual-anchor pass=1 fed=… (primary=…) rms=… TV|quiet`
- `[C25] route3 r7=0|1 prob=… reason=accept_c1|accept_c2|accept_c3|accept_c1+c3|rej|c1:…|c2:…|c3:…`
- `[C25] route2 aux=… complete=… min_aux=… min_comp=… prob=… reason=…`
- `[lat] {"stage":"kws_gate", … ,"dual":0|1,"reason":"…","cnn_skipped":0|1,"r_fbank_ms":…,"r_ort_ms":…,"r_cnn_ms":…,"r_aux_ms":…,"r_complete_ms":…}`
- `REJECT … reason=<同上>` / `ACCEPT … dual`

### 6.5 文档索引

- [R23b-handoff.md](R23b-handoff.md) — `main` 基线 R23b 现场版交接、构建 / 切换 / 恢复
- [R23b-validation.md](R23b-validation.md) · [R23b-plan.md](R23b-plan.md)
- [R24b-prep-findings.md](R24b-prep-findings.md) · [R24b-latency-instrumentation.md](R24b-latency-instrumentation.md)
- [R25-dual-anchor-and-latency.md](R25-dual-anchor-and-latency.md) — 双锚点复核、延迟拆解、末音节模型方案与数据清单
- [R25-pcm-tee.md](R25-pcm-tee.md) — `GATEWAY_PCM_TEE` 采集与 Shadow B 管线
- [R25-route2-guard.md](R25-route2-guard.md) — `route2` 守卫开关与 A/B 档位
- [开发目标与交接.md](开发目标与交接.md) — 历史验收记录与时间线（顶部有最新进度入口）
- [移植与验收清单.md](移植与验收清单.md) — Core 构建与实机测量
- [LX04-安静对话延迟验收.md](LX04-安静对话延迟验收.md) — 安静对话 / 追答 / 延迟验收
- [LX04-背景人声试验索引.md](LX04-背景人声试验索引.md) — 历史背景人声实验索引
- 现场工具：`tools/field/run.ps1`、`observe-wake.ps1`、`observe-dialog.ps1`、`kws-compare.ps1`、`wake-guard-replay.ps1`；安装/OTA 见 `README.md` 与 `deploy/`。

---

## 7. 证据边界补充

- 原始面板回放报告、逐条特征 JSONL、客厅原始 PCM/切片、`encoder_nonstream_int8.onnx` 均不在仓库（本地 PC 验证输出目录如 `D:\Codex\2026-12-20\lx04\outputs\R24-validation\`，不随仓库分发）。
- 本文所有「已实测 / 离线」数字均来自对应轮次的现场日志或回放报告；没有原文件可审计的部分只能按文档转录引用，不应外推。
- 公开提交只允许文档、源码与测试；不要提交个人录音、设备日志原文件、账号或令牌。

## 追加实验记录

[末音节分类头、分组验证与下一步计划](R25-tail25-offline.md)（离线，未改现场）。

[复用流式编码结果的实机耗时和连续回放验证](R25-stream-replay.md)（独立库测试，未接入日常服务）。
