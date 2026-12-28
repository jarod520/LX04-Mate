# R25：`[diag]` 只读诊断分数日志（`HM_DIAG_SCORES`）

2026-12-28。基线分支 `feat/r25-dual-anchor-and-latency`（`27318cd`）。**只改分支代码、测试与文档，未动 `main`（`c96b7ff`）、未触碰客厅现场设备。** 不改任何唤醒判定、阈值、守卫、路由或时序，只在每次门控决定完成后输出一行只读诊断。

## 1. 开关与行为

| 环境变量 | 默认 | 作用 |
|---|---:|---|
| `HM_DIAG_SCORES` | 未设置（关闭） | 只有精确值 `1` 才开启；未设置 / `0` / 其他值一律关闭。`gate5.c` 在 `main()` 启动阶段读一次（`gate_diag_init()`），之后不再读环境变量。 |

- **关闭时**：不输出任何 `[diag]` 行，判定热路径只多一次 `if (g_diag_on)` 布尔判断；不读时钟、不格式化、不计限流。
- **开启时**：每次门控决定（ACCEPT / REJECT / 验证器出错）完成后，向 stderr（与既有 `[lat]` / `review` 日志同一流）追加一行：

```
[diag] v=1 wall_ms=<epoch_ms> mono_ms=<monotonic_ms> route=<n> cross24=<0/1> decision=<accept/reject> reason=<string> aux=<0.000|null> complete=<0.000|null> cnn=<0.000|null> cnn_skipped=<0/1> peak_aux=<0.000|null> peak_aux_off_ms=<int|null> peak_complete=<0.000|null> peak_complete_off_ms=<int|null> guard2_thr_aux=<0.20> guard2_thr_complete=<0.20> tick_mask=<string|null> tick_missing=<int|null> window_complete=<0/1|null> review_ms=<int|null>
```

- 启动日志 `[R25] wake13_weak=… dual_anchor=… verify_threads=… diag_scores=0|1` 末尾新增 `diag_scores`，便于核对开关状态（关闭时也没有 `[diag]` 行）。
- 不输出任何音频数据、转写文本或用户个人信息；`reason` 只来自既有符号标签（如 `accept_c1`、`route2_low_aux`、`rej|c1:aux|c2:cnn`），空白/控制字符会被替换为 `_` 以保证单行。

## 2. 字段来源

| 字段 | 来源 | 缺失/跳过时 |
|---|---|---|
| `v` | 固定 `1`（`DIAG25_VERSION`） | — |
| `wall_ms` | `CLOCK_REALTIME`（`lat_wall_ms()`，决定时） | — |
| `mono_ms` | `CLOCK_MONOTONIC`（`lat_mono_ms()`，与限流同一读数） | — |
| `route` | `route_used`：实际复核路由（0 / 1 / 2 / 3 / 4 / 5 / 7 中实际值） | — |
| `cross24` | 事件行 `"cross24":1` | — |
| `decision` | `accept`（通过验证）或 `reject`（含验证器出错） | — |
| `reason` | `verify11_reason`；验证器出错时为 `score_error`，无标签时为 `-` | — |
| `aux` | `verify11.c` 本次决定复核的 `temporal10` 原始分（`verify_diag_aux`） | `<0` → `null` |
| `complete` | 本次复核的 `complete12` 原始分（`verify_diag_complete`） | 未计算或 `<0` → `null` |
| `cnn` | 本次复核的 `cnn_head_score` 原始分（`verify_diag_cnn`） | 跳过 (`cnn_skipped=1`) 或 `<0` → `null` |
| `cnn_skipped` | `verify_cnn_skipped` | — |
| `peak_aux` / `peak_aux_off_ms` | 当前代码在决定时**不跟踪**峰值缓冲分数 | 恒为 `null` |
| `peak_complete` / `peak_complete_off_ms` | 同上 | 恒为 `null` |
| `guard2_thr_aux` / `guard2_thr_complete` | 当前生效的 `route25_route2_config()`（`ROUTE2_GUARD=1` 时 `0.20 / 0.20`，未开守卫时 `0.00 / 0.00`，可被 `ROUTE2_MIN_AUX` / `ROUTE2_MIN_COMPLETE` 覆盖），`%.2f` | — |
| `tick_mask` / `tick_missing` / `window_complete` | 当前 `gate5.c` / `watch13.inc` / `route25.h` 在决定时**不跟踪** | 恒为 `null` |
| `review_ms` | `t_rev1 - t_rev0`（同 `[lat]` 的 `review_ms`，含两遍复核） | — |

说明：

- 分数为 `0..1`，统一 `%.3f`；**被跳过或不可用的分数打印 `null`，绝不打印 `0` / `0.000`**；真实计算出的 `0.0` 打印 `0.000`。
- `verify11.c` 在每次 `local_verify_cnn22_score()` 入口先把 `verify_diag_aux/complete/cnn` 重置为 `-1.0f`，只在真正算出该分数时写入；`cnn` 被惰性跳过时保持 `-1.0f`（既有判定里局部 `cnn` 仍是 `0.0f`，判定行为不变）。
- 双锚点 pass 1 存在时，`verify_diag_*` 反映最终决定那一遍（最后一次复核调用）的分数；若 pass 0 拒绝后未进入 pass 1（例如尾锚 RMS 低于下限），则仍是 pass 0 的分数。
- `guard2_thr_*` 打印的是**实际生效配置**而非写死常量：客厅 `gate-r25` 设 `ROUTE2_GUARD=1` 时为 `0.20 / 0.20`；若守卫关闭则是 `0.00 / 0.00`（避免日志出现与真实判定不一致的阈值）。
- **不虚构、不等待尾帧**：`peak_*`、`tick_mask`、`tick_missing`、`window_complete` 等字段当前门控结构在决定时没有这些数据，按约定输出 `null`，不增加任何阻塞等待。

## 3. 限流

`diag25_allow()`：单调时钟计数 + 固定 1 小时窗口，**上限 120 行/小时**，无堆分配。

- 窗口起始于该窗口第一条被允许输出的 `[diag]` 行；`count` 达 120 后拒绝输出，直到 `mono_ms - win_start_ms >= 3600000` 开启新窗口并重置计数。
- 被限流丢弃的行只累加内部 `suppressed` 计数，不额外打印提示行。

## 4. 代码落点

| 文件 | 变更 |
|---|---|
| `tools/kws/field-r23b/source/diag25.h`（新增） | 纯头文件：`diag25_env_enabled`、`diag25_allow`（限流）、`diag25_record_init`、`diag25_format`（单行格式化）。 |
| `tools/kws/field-r23b/source/verify11.c` | 导出只读变量 `verify_diag_aux/complete/cnn`，在入口与各分支赋值（`-1.0f` = 跳过/不可用）。判定分支与公式零改动。 |
| `tools/kws/field-r23b/source/gate5.c` | `#include "diag25.h"` / `route25.h`；`gate_diag_init()` 启动读一次环境变量；`gate_diag_note_decision()` 在既有 `[lat]` 行之后、决定完成后调用（仅在 `g_diag_on` 时）。决策块其余逻辑零改动。 |
| `tools/kws/field-r23b/test_gate.py` | 新增第 16 节 41 项检查（见下）。 |

## 5. 测试与验证

```sh
python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc
# → 419 checks passed（原 378 + 新增 41）

cd tools/kws/field-r23b/source
for f in gate5.c verify11.c temporal11.c complete12.c fbank.c; do
  /workspace/.tools/cc --target=arm-linux-musleabihf -mfpu=neon -O2 \
    -Wno-implicit-function-declaration -I. -c "$f" -o "/tmp/$f.o"
done
# → 5 个源全部 rc=0；同时整链链接 rc=0
```

第 16 节覆盖（41 项）：

- 16.1 环境开关：`NULL` / `""` / `"0"` / `"10"` / `"true"` 均为关闭，只有 `"1"` 开启。
- 16.2 单行格式逐字符比对：字段顺序与数量（22 个词）、跳过分数为 `null`、真实 `0.0` 为 `0.000`、负值哨兵为 `null`、`-0.5` 不打印数值、`reason` 空白清洗、默认 `reason=-`。
- 16.3 限流：首小时 120 行放行、第 121 行拒绝、窗口最后一毫秒拒绝、整点滚动后放行并重新计数 120、稀疏输出场景与 `suppressed` 计数。
- 16.4 开关关闭（未设置 / `"0"`）时 24 组模拟判定输出 **0 行** `[diag]`；`"1"` 时每次判定恰好 1 行且格式正确；`ROUTE2_GUARD=1` 下 `guard2_thr_aux=0.20 guard2_thr_complete=0.20`；`route2_low_both` / `route2_low_aux` / 跳过 `cnn` 的 `route4` 接受 / `route5` 真实 `0.000` / `route7` `accept_c3` 等行内容；`wall_ms` 为合理 epoch 毫秒、`mono_ms > 0`；关闭与开启的判定结果 24/24 完全一致。
- 16.5 真实发射路径限流：125 次决定只输出 120 行。
- 16.6 `ROUTE2_GUARD` 未设置时实际阈值为 `0.00 / 0.00` 且 route2 旧行为放行（`route2_consensus`）。

## 6. 客厅启用方式（本轮未部署）

仅在需要现场采集时于启动环境加 `HM_DIAG_SCORES=1`（可与现有 `WAKE13_WEAK=0 ROUTE2_GUARD=1 VERIFIER_THREADS=1` 并存）；撤掉该变量即回到零 `[diag]` 输出。未改 `main`，未触碰客厅设备。
