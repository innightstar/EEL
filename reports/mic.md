# 接入本地麦克风：Insta360 Link 2 Pro → Agent → 扬声器

## 设备

- Windows 已识别：
  - `麦克风 (Insta360 Link 2 Pro)`，AudioEndpoint OK
  - `Insta360 Link 2 Pro` 摄像头，Camera OK
- 系统默认输入当前就是 Insta360（MME 默认输入设备 1）
- 默认输出：`扬声器 (3- USB PnP Audio Device(EEPROM))`
- 采集：PyAudio 0.2.14，MME 16k 单声道（设备支持）
- 设备选择按名字子串 `Insta360`，优先选支持 16k 的 MME 设备

## 实现

- `eel/mic.py`
  - **VAD**：30ms 帧 RMS；启动先采 1s，取 20 分位作环境噪声
    （上限 0.02；实测 0.002），阈值 = max(0.008, noise×3)
  - 两帧超阈值进入语音，静音 800ms 结束，最短 300ms，最长 20s
  - **半双工/防回声**：一轮处理（ASR+Agent+TTS 播放）和播放后 1s 冷却期间，
    采集线程继续读流但丢弃，避免扬声器声音被再次识别；回复播放期间不能插话
  - 处理在独立线程，采集主循环不被 ASR/Agent 阻塞
  - `respond` 回调由 bot 提供；TTS 用现有 `Speech`，用 `winsound` 从默认输出播放
- `scripts/run_qq_bot.py`
  - 新参数：`--mic on|off`（默认 off）、`--mic-device Insta360`、`--mic-wake ""`
  - 开启时用 `session_factory` 构造主人的 **private-2651208410 会话**：
    `Incoming(local_mic=True, voice_only=True, user_id=2651208410, sender_name="主人")`
    → 共用主人记忆、人设、行为层、对抗校验；**不会发到 QQ**
  - 处理函数把 Agent 的 reply 返回给 `MicListener` 去 TTS
  - 退出时停止监听
- `eel/acpclient.py`：`local_mic` 提示——本地房间说话/不是 QQ 消息/回复从扬声器播，
  请用口语短句，别调用 QQ 发送接口
- `eel/voice.py`：新增 `transcribe_samples()`（免写 wav）、`synthesize(..., max_chars=)`；
  新增 `clean_transcript()` 去掉 FireRed 输出的 `<sil>/<unk>` 标记
- `scripts/start_bot.ps1` 默认 `--mic on`；`scripts/run_daemon.bot_command` 也加 `--mic on`
  （所以开机/哨兵重启都会带麦克风）
- `scripts/fetch_voice.py`：增加 PyAudio wheel 下载（`--pyaudio`）

## 实测

1. 静音采集：3s RMS≈0；6s 环境 20 分位≈0，启动日志：
   ```
   [麦克风] 输入：麦克风 (Insta360 Link 2 Pro)（MME）；输出：扬声器 (3- USB PnP Audio Device(EE…
   [麦克风] 环境噪声：0.0020（触发阈值 0.0080）
   ```
2. 扬声器播放测试音时，监听被触发，转写→Agent→TTS 全链路执行；
   期间实际听到的是房间里的另一段话（不是播放的测试音），转写为
   “个动务员可真大胆门票校多年不长价竟然在报网络后有下组掌”，
   Agent 回“这段转写有点糊，什么门票没涨价？你再说一遍。”并由 TTS 播报。
3. **你当场用麦克风试了几轮**，日志里能看到真实对话，例如：
   ```
   [麦克风] 听到：可以
   [麦克风] 回复：嗯，那就这样。
   [麦克风] 听到：哇你这声音怎么这么人机啊
   [麦克风] 回复：声音我不确定是谁合成的，也没法验证，反正我这边改不了…
   ```
   说明真实人声的采集、VAD、ASR、Agent、TTS 外放都通了（没有回声自触发循环）。
4. 修复了转写里带的 `<sil>`：现在会去掉；`tests/test_voice.py` 加了用例。
5. `tests/test_mic.py`：设备选择（Insta360/MME）与找不到设备；
   全量 **1442 tests OK**。

## 现在的状态与开关

- bot 当前运行：`--mic on`，`麦克风：开（设备 'Insta360'，wake=无）`，
  health ok，哨兵在跑
- 关麦克风：`python scripts/run_qq_bot.py ... --mic off`，或
  `scripts/start_bot.ps1 -Mic off`；自动重启路径（`run_daemon.bot_command`）目前写死 `--mic on`
- 唤醒词：默认**没有**——房间里任何超过阈值的话都会触发。
  要只响应「鲸鱼娘」：`--mic-wake 鲸鱼娘`（ASR 可能把“鲸鱼”听成“金鱼”，
  需要时可放宽/调整词）；也可以随时 `--mic off`

## 已知问题

- ~~TTS 音色机器~~：已升级为 **edge-tts 神经语音**（默认 `zh-CN-XiaoxiaoNeural`，
  失败回退 SAPI）；你现场说的“声音怎么这么人机”已处理，见 [tts.md](tts.md)
- 无唤醒词：任何房间语音都触发，建议加上 wake 或只在需要时开
- 半双工：播放回复时不能打断；扬声器外放会有回声，靠静音窗口挡掉
- 音频只在内存里做 VAD/ASR；原始录音不落盘；**转写和回复会进 bot.log，
  并可能被记忆抽取/会话记录保存**，隐私上没有“说完即忘”
- 设备拔掉/占用时监听线程每 5s 重试；找不到 Insta360 支持 16k 的设备会报错
- 语音会话与主人 QQ 私聊共用同一 session；麦克风说的话在 QQ 里看不到，
  但记忆/上下文可见

## 下一步建议

1. ~~先把 TTS 换掉~~（已做：edge-tts 神经语音，见 [tts.md](tts.md)）
2. 决定是否需要唤醒词；若要，做“鲸鱼/金鱼”变体或改唤醒短语
3. 可加一个热键/QQ 指令开关，避免每次改启动参数
