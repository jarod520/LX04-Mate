# LX04 Mate 客厅交接与开发验证 · 2026-12-28

## 当前现场

12 月 27 日 22:16 启用原厂文字页。12 月 28 日 09:04 切换为底部对话字幕。Core 为 `lx04-r25-screen-4bf719cf4c`，release 标识仍为 `field-followup-a10d6446`。启用首问保护和屏幕。语音入口仍为 `gate-r25`，固定「你好小智」，弱锚点关闭，单线程，route2 守卫保持 0.20/0.20。自动启动沿用原来的 disabled。不要把下面的实验评分视作已启用的门控。

- 唤醒提示（如“我在”或“你说”）结束后有 9 秒的首问窗口。每轮回答播完重新计 9 秒，首问后最多 5 次普通追问。主动退出、关闭窗口或用尽次数会结束本次会话。转写耗时仍可能消耗窗口，建议听到提示后就说。
- 仅对有效关键词打开的首问处理边界情况。若开口与唤醒提示重叠、提示后至少 3 个普通语音块、仍有同一代未消费的会话上下文，最多补偿 1 秒的转写晚到。已关闭、换轮、追问、无上下文、非提示重叠等都不能据此放行。与原票据相关的判断改用会话来源和 last_wake 代次，提示本身已消耗 window_opener。
- 上一版 10:52:54 先播放提示，首问未进入问答，转写约在提示结束后 9.147 秒到达。10:53:24 再次唤醒，随后有问答。现场没有全部内部状态。按 10 个提示重叠块、37 个普通语音块、9 个静音块构造的准入测试通过，不能由此断言历史首问一定能救回。

## 原厂显示与时钟页

参考 XiaoNexus 的 WakeupAnimalView 和 BaikeTextActivity。XiaoNexus 的等待流程依赖已经显示的小爱卡片。直接结束共享的 WakeupView 会影响原厂播放器。Mate 在独立进程中使用本机系统 APK 的 LottieDrawable、原厂半屏资源和 BaikeTextView，既不新起小爱会话，也不改小米 APK、XiaoNexus、系统锁或自动息屏设置。仓库不含小米资源。屏幕控件依赖当前固件，路径和 SHA256 需同时匹配。不匹配时回落到简易显示。

- [Core 补丁](../core/lx04-display.patch) 仅在 Android、设备 lx04-mate、HM_LX04_SCREEN=1 时启用。向本地 Unix 数据报套接字非阻塞发送状态。只在 device:asr 通过准入且成功领取本轮请求后发送问题，不展示未进入问答的转写。voice 播放在 accepted 或 streaming 时带上有请求的回答、缓存 ack、filler 或缓存 notice。按实际播放内容处理，没有播放填充音时不杜撰“我想想”。22:02 试装发现 device_confirmed 紧接结束事件，短答案一闪即过，现已提前。
- [显示程序](../tools/screen/MateScreen.java) 不申请触控或焦点，窗口标记 FLAG_SECURE。只在活跃时查询本机 PiPup 的 /state。发现弹窗立即让位，并抑制 8 秒。查询失败、状态过期、空闲时隐藏。轮询有短暂反应时间。[底部字幕](../tools/screen/Captions.java) 分开显示提问和回答。长答按流式提交分段刷新，两行显示，每 4.3 秒推进一行。短答最多多留 1.8 秒，下一次收音或退出时清除。文字与声音可能有偏差。长段快速播完可能来不及读完整，单包最多取最后 32768 个 UTF-8 字节。部分非对话系统提示和模型主动结束会话的特殊提示没有字幕。程序不写问答日志，/dev/lx04-mate-screen/health 仅保留当前显示模式、状态与计数。程序退出不阻断语音。
- [原厂控件](../tools/screen/InstalledUi.java) 使用固件实际的 16–66、170–196、86–162 帧段。原厂控件 setText 会请求 Launcher 内的儿童模式管理器，独立进程没有该上下文。只给当前进程新建的 View 提供排版数据，不访问儿童模式服务。亮屏下在新一轮由空闲转入聆听的初始 1.5 秒内尝试[退出时钟页](../tools/screen/ClockPage.java)一次。需要 PiPup 明确空闲、无系统锁、无任务固定、前台正好是 LockScreenActivity、默认桌面正好是小米 Launcher。调用标准 HOME 操作恢复现有桌面。仅当本轮确实移开过时钟时，约 14.5 秒后检查时钟是否自动返回，仍在同一会话才再次恢复桌面。观察到其他页面、空闲、门铃时停止维护，不发 BACK。不会解开系统安全锁，也不强制点亮已关屏幕。

## 构建、部署与回滚

在与[退出版本](R25-explicit-retreat.md)相同、已含 room-followup 的独立源码副本上依次检查并应用 lx04-explicit-retreat.patch、[lx04-ack-onset.patch](../core/lx04-ack-onset.patch)、lx04-display.patch。若前两个补丁已应用过，先核对内容。旧首问补丁需在干净副本中换成当前补丁。使用原有本地工具链、依赖和受权源码，保留 Cargo.lock。仓库不打包原始工程、私有运行时或家庭数据。

~~~sh
export HM_CORE_BUILD=lx04-r25-screen-4bf719cf4c
cargo test --no-run --lib --locked --offline --target armv7-linux-androideabi -p hm-core --features silero-vad
cargo build --release --locked --offline --target armv7-linux-androideabi -p hm-core --features silero-vad
llvm-strip -o dialog26.bin target/armv7-linux-androideabi/release/hm-core
sha256sum dialog26.bin
gzip -n -c dialog26.bin > dialog26.gz
~~~

用 JDK 17、android-35/android.jar 和 D8 构建显示程序。最低 API 27。使用新的输出目录。

~~~powershell
./tools/screen/build.ps1 -Jdk $Jdk -AndroidJar $AndroidJar -D8Jar $D8Jar -Out $Out
~~~

本次设备上的裁剪后二进制 SHA256 为 `5e1b11a3510085d7a2962aaa71268192b6e98aeb63967c99c2feb73e71fcf98c`，viewer.zip 为 `7942ae5083083b294663567e68f9cffebe72ff2ed829d65901ca1555c8ea4877`。重建应按新摘要部署。先核实当前 active、上版启动器摘要、无 OTA、无原生固定模式、空间够用、对话与门铃空闲。只适用于已验证的 exit25 现场。保留原启动器、exit25 压缩包与设备私有日志。脚本用 LF，文件权限 600，目录仅 root 可用。

将 [switch.sh](../tools/screen/switch.sh) 放入 Mate 根目录命名 switch26c.sh。将 [viewer.sh](../tools/screen/viewer.sh)、viewer.zip、压缩后的 Core 放入当前 release，依次命名 viewer26.sh、screen26.zip、screen26-$SHA.gz。校验两端摘要后，在设备的 Mate 根目录执行。首次使用 apply。upgrade 仅用于当晚两次屏幕试装的已知启动器。已在当前版本时无需重复执行。

~~~sh
RELEASE=field-followup-a10d6446
SHA=5e1b11a3510085d7a2962aaa71268192b6e98aeb63967c99c2feb73e71fcf98c
sh switch26c.sh apply "$RELEASE" "$SHA"
sh matectl status
cat /dev/lx04-mate-screen/health
~~~

检查本机 /api/v0/status 的 build.id 和 /api/v0/mode 的 kws.state，等 running 再试。health 中 installed 表示系统控件已加载，fallback 表示使用备用界面。需要临时停显示可在 release 目录执行 `sh viewer26.sh stop`，恢复用 `sh viewer26.sh start`。仅在需回退时用以下命令恢复 exit25 与原启动器，回读 build.id 应为 lx04-r25-exit-c7bf6e199662。若期间又换过版本，先核对 active、启动器、SHA 和备份，不覆盖更新。

~~~sh
sh switch26c.sh rollback "$RELEASE" "$SHA"
~~~

## 设备验收记录

- ARM 重点测试 36 项通过，覆盖退出、回声、首问边界、会话额度、屏幕内容及播放阶段。模拟启动器测试覆盖 apply、upgrade、OTA 拒绝、rollback 与原文件逐字节对比。未做现场重启整机验证。
- Java 策略测试覆盖门铃、状态过期、重复事件和时钟请求。把 RenderCheck.java、Captions.java 与 InstalledUi.java 单独打包，用测试进程执行 `app_process /system/bin mate.screen.RenderCheck`，CLASSPATH 指向测试 zip。它在本机离屏画布上画合成文字，不截取用户屏幕。聆听、应答、思考、回答、追问和长句各取相隔 440 ms 的两帧，底部变化像素依次为 35811、35811、13796、20600、20600、20600。顶部 155 行保持原样。单独用 NDK 编译 demo.c 后逐次传入 1、4、1、7、5、6、3、1、0 验证真实窗口出现及隐藏，模拟测试不计入真实唤醒。
- 时钟功能单测中，聆听后前台从 LockScreenActivity 切到小米 Launcher，退出后 Mate 窗口已移除。PiPup 服务已恢复，本机 /state 正常。小爱和 XiaoNexus 原进程保留。本轮未真实触发门铃，也未重测首帧。
- 22:17 的实机问答中，用户看到原厂动画与全屏文字，设备记录一声唤醒、3 轮回答与主动退出。前两轮对应测试题和追问，第三轮意图未标注。约 15 秒后时钟页再次出现。随后加上会话内恢复逻辑，连续静音观察中 22:20:37 时钟页短暂返回、22:20:39 已回桌面，退出后 22:21:02 时钟再次自动显示。不能保证时钟完全无闪回。
- 12 月 27 日 22:16 至 12 月 28 日 09:03，切换前语音核心与不变的 gate-r25 共 54 次复核，51 拒绝、3 次 route0 接受，均位于 22:17–22:20 的主动测试时段。之后未新增放行。621280000 输入帧时 xruns=0，KWS restarts=0。缺少电视播放标记，不能据此推算电视每小时误报率。
- 新版屏幕先在设备上静音按顺序核对 listening、ack、listening、hearing、q-thinking、q-filler、q-caption、短暂保持、idle。health 的 q- 前缀仅表明已经绘制问题，不记录文字。原有 gate 的 C 测试程序在 PC 缺少 POSIX 头文件，改用 NDK 编译同一测试体，仅将测试临时路径换成设备隔离目录，实际 ARM 上 378 项通过。
- 12 月 28 日 09:04 切换后的实际 /proc 进程摘要、版本、监听状态及屏幕模式均与新包一致。09:06:08 使用电脑默认扬声器合成唤醒时，主路定位成功，route0 的 CNN 为 0.892920、aux 仅 0.044211，allow10 拒绝，未出声。09:06:59 更换合成语音样本后，route0 的 CNN 为 0.967372、aux 为 0.986362，实际唤醒。继续在电脑外放算术首问、追问和退出，设备两轮均有问题转写、填充音、语音提交、设备播放确认和结束，最后 explicit_exit。两次电脑外放仅第二次唤醒，不混入真人口播。
- 此次唤醒提示实际为“你说”，两轮填充音均为“我想想”。屏幕进程的绘制记录出现 ack、listening、hearing、q-filler、q-caption，追问后再次有 q-filler、q-caption，最后 ack、idle，随后时钟页恢复。此证据能核对状态和绘制调用，不能替代最终底部字幕的真人可读性确认。全屏版已有用户肉眼确认。

## 识别、误唤醒与证据

|12 月 27 日事件|路由与复核分|用户和现场证据|
|---|---|---|
|15:58:34|route4，aux 0.904850，complete 0.904453|用户确认无人呼叫。Core 按 mid_segment_wake_trigger 拦截。其后 30 秒未见第二次唤醒或问答。|
|18:28:50|route3，cross24=0，aux 0.982554615，complete 0.97510332|accept_c1，用户确认实际出声误唤醒。|
|21:37:05|route7，cross24=1，aux 0.985604167，complete 0.69129318|accept_c1，用户确认实际出声误唤醒。|

后两条已核对同一运行期 gateway 的路由、决策时间、复核分和原因。用户对出声的标注单独记录。后两次没有音频切片，不能还原尾音。不要把用户用于退出的话算成新的误唤醒。电视播放时长未知，不计算每小时误报数。

[route25.h](../tools/kws/field-r23b/source/route25.h) 中 3 和 7 共享 c1，aux 至少 0.98 且 complete 至少 0.30。cross24 为真时另外开放 c3，但第二条没有达到 c3 的 0.90/0.90。两次 cnn 都跳过，不能把跳过记成零，也不能假定关闭 c1 后 c2 就一定不成立。仅改 route2、只保护 route4 或关掉 cross24 都解决不了这两条。

### 离线开发数据

1. [时间对齐](../tools/kws/r25-model/reconcile_wakes.py) 先核对同一启动期与完整覆盖。12 月 26 日 17:42:45 起十分钟既有回放与现场分别六次放行，按采样偏移 251013440 ms、容许 500 ms 一一对应，差值 0、320、0、0、320、0 ms。换用当晚 22:46 重启后的日志会判定不可核对。原有成人安静 3/3、电视 2/3，额外一次唤醒用于退出。另一段较弱候选缺精确口播标记，不能认定为补回漏检。
2. [同背景成对训练](../tools/kws/r25-model/paired_background.py) 用合成目标、近音和公共语音，不将家庭录音用于拟合。每组添加同一噪声，配对时保持增益相同，42×128 复核特征分三段池化，按组留出。432 组配对训练，216 组配对检查。以 0 为界，目标 212/216、纯背景 4/216、近音 100/108 通过。三条已有的 route4 电视误唤醒仍会通过，不能单独部署。
3. [整词与尾音](../tools/kws/r25-model/chain26.py) 每 320 ms 从连续编码取 48 帧，整词与七种近音、去掉“你”和去掉“你好”比较。实验补检要求整词分至少 20、七个近音的最小分差至少 2、缺前缀分差均至少 8。定位点 −240/−80/+80 ms 三个位置须有完整数据，至少两个位置同时满足 aux、complete 均不低于 0.90 且成对头不低于 0。开发面板以每 5 秒内任一命中计，三组目标由 5/11、16/33、14/18 变为 5/11、17/33、15/18。近音通过仍为 3/76，包括重复样本。面板用于选型，35/62 到 37/62 不代表家庭真人提升。
4. 仅针对原先已接受的 route4 以及 route3/7 的 c1，另做事后风险标记。要求 fed−320 至 fed+520 ms 全部预期分块齐全，整词峰值小于 10 且对“小陈”的最大分差小于 4。缺拍、时序异常、非有限数一律为未知。历史三条 route4 在回放结束后可标出 3/3，**到门控日志产生时三条都没有完整数据**。18:28、21:37 为未知。该规则不在设备上做任何拦截。

在 tools/kws/r25-model 运行以下命令。输入由已有[分块回放](../tools/kws/r25-model/stream/README.md)生成，日志与模型保留在本地。测试核对原有决策的可见证据，不能推断改判后的去重时序。

~~~sh
python -m unittest discover -s . -p "test_*.py"
python chain26.py "$HISTORICAL_LOG" 623360
python chain26.py "$SIX_LOG" 1155200
~~~

本次 19 项通过。第一份输入核对 6 次，3 条 route0 绕过及 3 条 route4 由未知变为事后标记。第二份 6 条全为 route0，原逻辑保留。不同回放可能含相同事件，不合计为独立样本。

### 固定规则后的追加检查

在本地合成高音及语速变化集上另取 288 个五秒样本，逐音色和语速连续编码，未用它们重新选择边界。三种合成声音、两档语速，组内按 0 起始混音编号 11、6、8、5 各取 12 条，标签 0–2 为目标。虽与前面板分开，声源仍可能重复。以下只统计补检条件本身，不含线上原判及去重。不能视为独立真人测试或新增命中数。

|背景|目标满足补检条件|近音满足补检条件|
|---|---|---|
|无额外对白|18/18|0/54|
|+6 dB|9/18|0/54|
|0 dB|2/18|0/54|
|−3 dB|2/18|1/54|

一条近音进入补检且同电平下召回很低。本轮不新增放行路径。

## 下一步

1. 优先在设备上验证只保留分数、路由与到达时间的诊断，覆盖 route3、7、4 和主路对照。单独记录门控放行、Core 拦截、实际出声与错误追问。无原始切片的误唤醒保留日志标签，不能补造尾音。
2. 在独立输入上检验因果可用的尾音打分。评估拒绝某次候选后，后续候选重新进入去重窗口的影响。门控主路需保持真人召回。先做全流对照，不能直接拿事后分数上线。
3. 分开记录家庭成人和儿童在安静及电视背景下的真人成功数、总次数、退出结果。相同距离音量与原厂做交错对照，记录实际电视播放时数及自然误报。继续检查超长字幕、门铃同时弹窗和不同固件回退。这些项目通过前不把本版称为已达到原厂水平。
