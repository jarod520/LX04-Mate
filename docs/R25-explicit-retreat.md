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
