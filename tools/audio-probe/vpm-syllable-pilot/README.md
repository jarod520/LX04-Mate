# 原厂 VPM 特征与拼音 CTC 小样本试验

这是检测可行性的离线试验。ARMv7 开发机运行原厂 VPM 提取特征，电脑训练和检测。脚本按已给定的文件边界评估短句，每路独立解码后取并集。流式特征接口、长时间背景误触发和 ARMv7 推理耗时需要单测。

1. 准备 16 kHz、单声道、S16LE 的测试 PCM，放在此目录的 volc 子目录。生成语音应保持两种成人音色和一种儿童音色，每个输入独立合成。assemble-syllable-pilot.py 内按词条顺序列出带声调拼音。前两条为「小智小智」「你好高达」，随后是「小智小杰」「小智小子」「你好高大」「你好高德」「你好高塔」「小爱同学」「请打开客厅的灯」和「我们稍后继续收看今天的节目」。两种语速使用 ±7，分别存为 male_pilot0_-7.pcm 等，音色前缀为 male、female、child。背景 room_bgA.pcm 用于训练，room_bgB.pcm 留给儿童音色。可用两段不同的合成节目播报。
2. 运行 assemble-syllable-pilot.py 生成 pilot-input 和清单。隔离设备目录中放入现有 ARMv7 VPM 回放探针 probe、原厂 hrsc 的私有副本、features 空目录和 incoming 输入目录。私有配置打开 DUMP_AM_FEAT=1，设置 AM_FEAT_DIR=./features、DUMP_AM_SCORE=0。执行 run-syllable-pilot.sh，参数为该隔离目录。将 extracted 拉回此目录并命名为 pilot-features。
3. 在配有 NumPy 和 PyTorch 的主机运行 train_syllable_pilot.py。默认儿童音色整组留出。输出包括训练后的权重、各输入解码序列和两个关键词的触发。
4. 另准备儿童音色的「你好小智」「小智你好」和新的节目播报，分别以 ±4 语速合成，文件为 child_transfer0_-4.pcm 等。用 assemble-syllable-pilot.py --transfer 生成输入，在另一个隔离目录提取特征，拉回并命名为 transfer-features。运行 test-syllable-transfer.py，使用冻结的儿童留出检查点和新词表。

模型输出含带声调的拼音 token 与 CTC blank。小样本中没有训练覆盖的发音不属于这次换词验证范围。这里的复现步骤不安装正式版本。

声学诊断文件按每窗 5 行展开，连续窗口重叠 3 行。读取时逐文件验证，保留首窗的 5 行，之后每窗只追加最后 2 行。末窗重叠不一致时跳过末窗。train_syllable_pilot.py --layout raw 可复查最初按原始转储行抽样的基线。

score-syllable-pilot.py 汇总普通检测。rank-syllable-pilot.py 用既定短句做整句 CTC 分数排名，仅用于诊断。在独立语音和背景上检查该规则之前，排名命中不能作为实际触发计数。

## 新音色和特征对照

扩展输入仍为 16 kHz、单声道、S16LE。合成音色文件前缀为 atlas、jade、willow、cub。前两个用于训练，后两个完全留出。按 assemble-expanded-pilot.py 的顺序合成词条。前八条与首轮相同，后四条为「会议改到星期五」「请打开客厅的灯」「你好小智」「小智你好」。用 -10 和 3 两档语速，文件名例如 atlas_expanded0_-10.pcm。测试背景为两段新节目播报 program_vidA.pcm 与 program_vidB.pcm。

分别运行 assemble-expanded-pilot.py train 和 assemble-expanded-pilot.py blind。各自按前一节的方式提取原厂特征并拉回 expanded-train-features 和 expanded-blind-features。运行 train-expanded-pilot.py train 训练后，用 test 检测冻结权重。加 --baseline 可验证相同训练流程使用旧 60 条样本得到的结果。加 --frontend logmel 可用相同短句直接从第一麦的 PCM 计算 40 维 log-mel 作为对照。整句排名及模拟背景均用于诊断。
