# R25：route2_consensus（route=2）守卫开关

2026-12-22。基线分支 `feat/r25-dual-anchor-and-latency`（`267a208`）。**只改分支代码与测试，未动 `main`（保持 `c96b7ff`）、未触碰客厅现场 `192.168.0.192:5555`。**

## 1. 现场触发（2026-12-22）

| 时间 | 来源 | 关键字段 | 结果 |
|---|---|---|---|
| 08:46:56 | 客厅电视背景音 | `peak=14.96`、`route=2`、`rms=0.0134`、`aux=0.0017`、`complete=0.044`、`cnn=skip` | **误唤醒** ACCEPT `reason=route2_consensus` |
| 08:47:26 | 真人唤醒 | `aux=0.987`、`complete=0.996` | 正常 ACCEPT |

两条的 `aux`/`complete` 相差两个数量级：误唤醒的 aux 只有 0.17%、完整度 4.4%，却仍然被放行。

## 2. 根因

`verify11.c` 的 `else if (r == 2)` 分支（本次修改前 422–434 行）：

- route 2（`route2_consensus`）来自 `gate5.c` 的 `kws_route_for()`（`extra && consensus`，`gate5.c:387-391`），是 wake13 辅助通道在等待窗内 `high>=4` 共识后的复核路径；
- 该分支只调用 `complete12()` 拿 `-1` 错误哨兵，随后直接
  `prob = (complete < 0.0f) ? -1.0f : 1.0f;`
  即 **`complete >= 0` 就无条件放行**，完全不看 `aux` 与 `complete` 的大小，也不看 CNN（`cnn=skip`）。

所以一条叠加了电视背景音、`aux=0.0017 / complete=0.044` 的假候选，只要没踩到 `complete<0` 的模型错误，就会以 `route2_consensus` 通过复核。`test_gate.py` 的 `r24b.34` 此前把这个行为当作已知观测钉住。

## 3. 修复（`route25.h` + `verify11.c`）

### 3.1 纯逻辑函数（`tools/kws/field-r23b/source/route25.h`）

```c
typedef struct { float min_aux; float min_complete; } Route25Route2Guard;

static void  route25_route2_config(Route25Route2Guard *cfg); /* 读环境变量 */
static float route25_route2_guard(float aux, float complete,
                                  float min_aux, float min_complete);
static void  route25_route2_reason(float aux, float complete,
                                   float min_aux, float min_complete,
                                   char *out, size_t n);
```

判定（与旧行为兼容）：

1. `complete < 0.0f` → 返回 `-1.0f`（保留原 `complete_neg` 错误哨兵）；
2. `aux < min_aux || complete < min_complete` → 返回 `0.0f`（拒绝）；
3. 否则返回 `1.0f`（放行）。

`min_aux` 与 `min_complete` 默认都是 `0.0f`：`aux >= 0 && complete >= 0` 时永不拒绝，**默认环境下与 R24b 旧行为逐值一致**（`r24b.34` / `r24b.35` 及现有 309 项测试全部保持通过）。

### 3.2 环境变量开关

| 变量 | 默认 | 说明 |
|---|---|---|
| `ROUTE2_GUARD` | 未设置 / `0` | `1` 时启用预设安全候选 **`min_aux=0.20`、`min_complete=0.20`**。其他值不启用。 |
| `ROUTE2_MIN_AUX` | `0.0` | `aux` 下限（`[0,1]` 浮点）。拒绝 `aux < min_aux`。显式设置时覆盖预设值。 |
| `ROUTE2_MIN_COMPLETE` | `0.0` | `complete` 下限（`[0,1]` 浮点）。拒绝 `complete < min_complete`。显式设置时覆盖预设值。 |

- 两个显式变量可单独设置（只守 aux 或只守 complete），也可与 `ROUTE2_GUARD=1` 组合，**逐字段覆盖**预设值（例如 `ROUTE2_GUARD=1 ROUTE2_MIN_AUX=0.80` → `0.80 / 0.20`；`ROUTE2_MIN_AUX=0` 可把预设里的 aux 门槛关掉）。
- 非法值（非数字、尾随垃圾、负数、`>1`、空串）被忽略，保持预设/默认值。
- 每次进入 route 2 分支时读取一次 `getenv`（route 2 本身要跑 ONNX 复核，开销可忽略），无状态、方便 A/B 回放逐次切换。

### 3.3 接入 `verify11.c` 的 `else if (r == 2)`

- 仍先算 `complete12()` 并保留 `complete < 0 → -1` 哨兵；
- 调用 `route25_route2_config()` + `route25_route2_guard()` 得到 `prob`；
- `g_verify_reason` 标签：
  - 放行：`route2_consensus`（与旧版一致）
  - aux 低：`route2_low_aux`
  - complete 低：`route2_low_complete`
  - 两者都低：`route2_low_both`
  - 模型错误哨兵：`complete_neg`
- 该 `reason` 会照旧经 `verify11_reason` 写入 `[lat]` 的 `"reason"` 字段和 `REJECT ... reason=` 日志。
- 新增一行 stderr 日志（字段齐全，便于 Muse 回放直接 grep）：

```
[C25] route2 aux=<aux> complete=<complete> min_aux=<min_aux> min_comp=<min_complete> prob=<prob> reason=<reason>
```

### 3.4 推荐 A/B 档位

三档都能拒绝 08:46:56 电视误唤醒（`0.0017 / 0.044`），也都放行 08:47:26 真人唤醒（`0.987 / 0.996`）；差别只在会拦掉多少「aux/complete 偏低但确实是真人」的 route 2 正例，需要 Muse 的 route 2 回放样本定档：

| 档位 | `ROUTE2_MIN_AUX` | `ROUTE2_MIN_COMPLETE` | 开启方式 | 定位 |
|---|---:|---:|---|---|
| 安全候选（预设） | `0.20` | `0.20` | `ROUTE2_GUARD=1` | 最小改动，只挡 `aux`/`complete` 明显极低的假候选 |
| 中档 | `0.50` | `0.30` | 显式两变量 | 与 route 4/5 的 `aux>=0.90, comp>=0.50` 相比仍宽松 |
| 严格档 | `0.80` | `0.50` | 显式两变量 | 尽量贴近其它 route 的 aux 门槛，召回风险最高 |

A/B 扫描示例（`gate-r23b` 进程环境）：

```sh
# 安全候选
ROUTE2_GUARD=1 ./gate-r23b ...
# 中档
ROUTE2_MIN_AUX=0.50 ROUTE2_MIN_COMPLETE=0.30 ./gate-r23b ...
# 严格档
ROUTE2_MIN_AUX=0.80 ROUTE2_MIN_COMPLETE=0.50 ./gate-r23b ...
# 默认（旧行为，不改变任何结果）
./gate-r23b ...
```

## 4. 测试与编译

- `tools/kws/field-r23b/test_gate.py`：原有 309 项全部保留并通过，新增 **69 项** `route2.*` 用例，合计 **378 项全过**（`python3 tools/kws/field-r23b/test_gate.py /workspace/.tools/cc`）。
  - 覆盖：默认关闭放行（`aux=0.0017 / complete=0.044` 旧行为不变）、仅 aux 低拒、仅 complete 低拒、双低拒、08:46:56 实测值拒、08:47:26 真人值放、三档边界（含恰好等于门槛放行、差 0.001 拒绝）、`complete=-1` 错误哨兵、`ROUTE2_GUARD=1` 预设与逐字段覆盖、单变量开关、非法环境值忽略、reason 标签（`route2_low_aux` / `route2_low_complete` / `route2_low_both` / `route2_consensus` / `complete_neg`）。
- Zig ARM 交叉编译检查（5 个 C 源，`/workspace/.tools/cc --target=arm-linux-musleabihf -mfpu=neon -O2 -Wno-implicit-function-declaration -I. -c`）：`gate5.c`、`verify11.c`、`temporal11.c`、`complete12.c`、`fbank.c` **全部通过，无告警/错误**。

## 5. 与 `main` 的关系

本改动只存在于分支 `feat/r25-dual-anchor-and-latency`，**与 `main`（`c96b7ff`，客厅当前 R23b 现场版）无关**；默认环境变量下行为与改前完全一致。上机/换现场版本前需先用 Muse 本地回放确定档位并完成回归。
