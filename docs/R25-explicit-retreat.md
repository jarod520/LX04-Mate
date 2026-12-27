# R25 播报中「退下」修复

2026-12-26。[现场故障与会话参数](R25-ordered-and-dialogue.md)。本改动不提高唤醒门控通过率。它处理会话已经打开但电视对白不断触发下一轮时，用户试图打断 Mate 却被回声判断拦下的问题。

## 行为边界

原 Legacy 分支只要满足自听标记、播报重叠、校准电平低或缺失，就可能拦掉真实「退下」。[补丁](../core/lx04-explicit-retreat.patch)只放宽一类重叠判断，要求全部满足以下条件。

- 设备标识 lx04-mate，Legacy 来源，精确命令「退下」，存在自听提示，仍有有效会话。
- 有正在播放且内容非空的普通语音回答，所有活动输出都满足这个要求。
- 回答及已知近期提示不含退出命令，无媒体播放或暂停的节目。

其余沿用原判，包括「停止播放」、其他设备、未确认内容、直接念到命令的低电平回声。该修复仍依赖前端识别到「退下」。如电视恰好说出相同命令，可能提前结束 Mate 对话。不能将它当作说话人身份判断。连续追问限制见上方链接。

## 构建与实机验证

使用已含 lx04-room-followup-candidate.patch 的现场 Core 对应 Rust 源码，单独复制构建目录后执行 git apply --check 和 git apply，再用独立 target-dir。原 ARM 产物经 NDK llvm-strip 处理后的 SHA256 与运行中 Core 完全相同。工具链为 rustc 1.100.1 Windows GNU、Android NDK r27c、API 27、armv7-linux-androideabi。链接器设置参考 core/build.ps1，不能对已经应用对话补丁的源码重复套用上游全套补丁。

~~~sh
cargo check --locked --offline --target armv7-linux-androideabi -p hm-core --features silero-vad
cargo test --no-run --lib --locked --offline --target armv7-linux-androideabi -p hm-core --features silero-vad
cargo build --release --locked --offline --target armv7-linux-androideabi -p hm-core --features silero-vad
~~~

测试构建使用已有历史开发副本中的 dialogue_fix_tests.rs，另从本地 Home Mate 仓库补回缺失的 docs/fixtures/northbound-status-v1.json 编译依赖。测试程序放在音箱的独立临时目录，TMPDIR 指向该目录。只选 test --list 中匹配 ^voice::.*(dialogue_fix_tests|retreat|followup|credit|disabled_follow_window) 的完整测试名，使用 --exact 和 --test-threads=1。29 项通过，0 失败，601 项未运行，测试目录已移除。新增测试覆盖答话中打断、回答包含退出词、未知文本、其他停止词和其他设备。独立测试使用内存数据库和模拟事件，不代表真人回声测试。

## 现场切换及恢复

[切换脚本](../core/exit25-switch.sh) 针对此前的 field-followup-a10d6446 启动器。先核对原始启动文件摘要、active 标识、无 OTA 和原生固定模式，确认对话空闲。将裁剪后的新二进制按 SHA256 命名为 exit25-摘要.gz 并以受限权限传到当前 release 目录。只传入可执行文件，不带家庭配置。脚本必须是 LF 行尾。在音箱 Mate 服务根目录执行下列命令，SWITCH 为脚本绝对路径，RELEASE 为原 active 标识，SHA 为新二进制解压后的 SHA256。

~~~sh
sh "$SWITCH" apply "$RELEASE" "$SHA"
# 如需回滚
sh "$SWITCH" rollback "$RELEASE" "$SHA"
~~~

每次切换只重启 Mate，先在设备私有目录保留本轮诊断日志。旧压缩包保留，原启动器另存 hm-core.before-exit25。应用后检查进程实际 SHA256、状态接口、唤醒进程、单线程及会话参数。失败即回滚并重新核对。回滚 Core 不会撤销已更改的会话设置。脚本已在设备模拟目录验证 OTA 保护、切换和还原，使用替身控制器，无真实语音输出。

## 实际切换记录

- ARM release 构建成功，构建标识 lx04-r25-exit-c7bf6e199662。裁剪后 SHA256 为 96c96f1b9c4890849c8b41aa6c9ae42456e6e26e352efed3304d9557c278672c。该摘要为本次构建产物记录，其他环境重建应重新计算。
- 在设备临时目录启动新 Core，使用空数据目录、独立回环端口，关闭发现。wake-guard-replay.mjs 使用 80000 个合成样本及一条注入关键词。版本、Silero 处理、关键词事件序列检查通过。此项验证不含真实前端唤醒或扬声器播放。
- 初次预检发现现场 gate 位于 kws/mate-r1 下，原检查路径不适用。脚本在停止前退出，已按实际目录修复并重测。随后切换成功，核对运行进程摘要、Core 版本、协议连接、Silero、6 秒 5 次追问及退下意图。KWS 报告 active，加载耗时 12311 ms，三个退出词已启用，R25 单线程、弱锚点和双锚点关闭，route2 两项下限均为 0.20。初始加载阶段有一次 wake13 窗口重置，运行到 800000 输入帧时音频 xruns 为 0。
- release 目录标识仍为 field-followup-a10d6446，应同时核对 Core build.id。Mate 原有随系统启动状态为 disabled，本次保持不变。旧启动器和原压缩包仍在，切换前日志已留在设备私有目录。没有替换 KWS 判断逻辑。原生小爱与 XiaoNexus 进程未重启，未执行真实门铃触发。
- 未凭程序单元测试确认真人退出。仍需在普通回答播放期间口播「退下」，并分别测试电视干扰下的退出、真人追问和无人说话时的连续误答。

## 切换后真人反馈与修正

实机有两次唤醒。用户确认讲故事时说一次「退下」成功停播。对应事件为 turn_barged_in、session_closed（via=transcript，reason=explicit_exit），本次通过转写退出，未触发新增的关键词回声例外。此前电视场景的恢复效果仍待单独验证。

第一次讲故事请求已转写，但被记录为 mic_ignored_unwoken。语音起点早于唤醒应答结束约 146 ms，段长 2960 ms，转写结果在应答结束后 6104 ms 到达。输入票据 37 块，开头 10 块与提示重叠，其后 23 块为非控制语音和 4 块静音。第二次首问成功。现场已将 follow_window_ms 从 6000 恢复为 9000，followup_credits 仍为 5。日志未包含所有内部会话状态，不能把超时当作已证明的唯一原因。后续用构造票据验证，不保存用户原始语音。

## 首问候选补丁，未部署

[lx04-ack-onset.patch](../core/lx04-ack-onset.patch) 应在退出补丁之后应用于独立源码副本。它允许已经获得合法上下文的首问在转写延迟跨越窗口边界时使用原会话。仅限 LX04、关键词打开的首问、仍在监听且未开始其他请求、原票据有效、与唤醒应答重叠且之后至少三个非控制语音块。不会重新开启已关会话。现场日志没有保留全部内部状态，尤其无法证实这次是否已经获得上下文。因此不声称已修复这次实测故障。

按相同方法构建 ARM 测试程序，额外选取 lx04_first_question_lease_survives_ack_overlap，共 30 项通过。构造用例包括 23 块后续语音、后续语音不足、非唤醒应答重叠、无上下文及其他设备。验证的是会话准入事件，没有测到实际服务回答。未切换第二次 Core。现场退出版本持续运行，回读 9000 ms、5 次，800 万输入帧 xruns 为 0。

下一步先记录非音频的会话准入原因，复核是否在开口时获得上下文，确认迟到结果不会引起电视对白误答。再做真人首问、连续追问、打断与电视下退出的对照，特别区分关键词退出和转写退出。需要独立验证新构建，不能把修复前的口播计入候选通过数。

### 12 月 27 日首问补偿边界，仍未切换

候选补丁增加一项时间约束。只有原会话在结果到达前 1000 ms 仍处于有效窗口内，才可能使用已冻结的上下文。禁用追问、零窗口、被阻止的会话和媒体结束保护期均不走此补偿。该限制只管新增补偿，不改变原有普通会话和已持有 session 资格的分支。日志事件 lx04_ack_lease 仅针对已到达此判断的 LX04 控制类非唤醒转写，记录输入编号、重叠、上下文是否存在、后续语音块数和原因。没有新增文本或音频字段。reserved 只说明可进入后续判断，不能证明最终回答。提前被取消或拒绝的输入不会产生此事件。

重新交叉编译并在设备独立目录执行上述测试和 lx04_first_question_lease_survives_ack_overlap，30 通过、0 失败、601 未运行。首问用例含 10 组构造输入，覆盖正常窗口、晚到 104 或 240 ms、晚到 1100 ms、2 或 3 块语音、上下文缺失、非提示音、其他设备、追问关闭、非关键词开窗。测试目录已移除。仍未以真人或长时间电视对白验证此补偿。下一版上线前要验证完整回合、停止后的迟到转写和前端真实上下文分配，尤其不能据此认定电视误追问已经解决。
