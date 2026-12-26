# 接入语音：入站转写 + 语音回复

> **12-19 更新**：TTS 已从 Windows SAPI 换成 edge-tts 神经语音（默认 `zh-CN-XiaoxiaoNeural`，失败回退 SAPI）。本文的 SAPI 描述是历史实现，音色部分见 [tts.md](tts.md)。


## 能力

| 方向 | 做法 |
|---|---|
| 进（语音消息） | NapCat `get_record` 把 silk 转成 wav → 本地 sherpa-onnx 中文 ASR → 转写文本进 Agent |
| 出（回复） | Agent 的回复 → Windows SAPI（zh-CN Huihui）合成 wav → OneBot `record` 段 → NapCat 转 silk 发送 |
| 触发 | 纯语音消息自动语音回复；QQ 文字消息默认 quick-reply，也可由 Agent 在回复最前面加 `[[语音]]` 主动选择语音；回复超过 160 字/合成失败则回退文本 |
| 开关 | `--voice on|off`（默认 on，总开关）、`--voice-reply on|off`（默认 on） |

## 组件

- `eel/voice.py`
  - `Speech.transcribe(wav)`：sherpa-onnx `OfflineRecognizer.from_fire_red_asr_ctc`
  - `Speech.synthesize(text, out_dir)`：调用 `scripts/sapi_tts.ps1`，UTF-8 文本文件传参（避免 PowerShell 5 中文乱码）
  - `tts_text()`：去 Markdown/链接/emoji，限制 160 字
  - **ORT DLL 坑**：Windows `system32` 自带旧版 `onnxruntime.dll`（1.17.1），
    sherpa 的 pyd 会先加载它，报 “requested API version 28 … only [1,17]”。
    代码在导入 sherpa 前把 Python 环境 `onnxruntime/capi`（1.32.0）放进 PATH +
    `os.add_dll_directory`，问题解决。
- `eel/onebot.py`
  - `OneBotClient.get_record(file, out_format="wav")` / `send_segments(...)`
  - `Bot._prepare_voice()`：取 `get_record` 的本地 wav（也支持 base64）→ 落 `media/voice-*.wav`
    → 转写 → 文本代替原始 CQ 进 message 文本并追加 `[语音转写（自动，可能不准）]`
  - `Incoming.voice_only`：只有语音（无正文/图片）时才 true
  - 语音回复：合成 → `send_segments(record)` → **HTTP 响应里不再带 `reply`**，
    所以 NapCat quick-reply 不会再发一条文本；同时把 `鲸鱼娘：[语音] …` 记进群上下文
- `eel/qqtext.py`：record 段渲染为 `[语音]`
- `eel/acpclient.py`：voice_only 时给 Agent 加提示——对方发语音，回复优先语音，口语短句；
  每轮还告诉 Agent 可用 `[[语音]]` 主动选择 QQ 文字消息的语音回复
- `scripts/run_qq_bot.py`：`--voice` / `--voice-reply` 参数，启动时打印
- `scripts/fetch_voice.py`：下载 sherpa-onnx wheel（Aliyun 镜像）与模型（ModelScope）
- `scripts/sapi_tts.ps1`：ASCII-only 的 SAPI 合成脚本（文本走 UTF-8 文件）

## 模型/运行时

```
sherpa-onnx 2.0.4 (pip wheel, cp312 win_amd64, --no-deps)
onnxruntime 1.32.0（环境已有；系统自带 1.17.1 需绕开）
模型：sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25（520MB，int8）
      models/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/
      ├─ model.int8.onnx
      ├─ tokens.txt
      └─ test_wavs/
TTS：Microsoft Huihui Desktop（SAPI，zh-CN）
```

模型与 wheel 都不进 git（`models/`、`runs/` 已忽略）；重装步骤见 `scripts/fetch_voice.py` 顶部。

其他方案试过：
- Windows 自带 `System.Speech` 听写（zh-CN MS-2052-80-DESK）：对 TTS 语音输出乱码，弃用
- Vosk：wheel/模型下载在本机网络下太慢，弃用
- FireRed 对模型自带真实人声测试 wav 识别良好；对 SAPI 语音基本可懂（个别同音错字）

## 验证

1. **TTS → ASR**：`你好，我是鲸鱼娘，今天群里在聊什么？` → 转写
   `你好我是金鱼娘今天群里在聊什么`（“鲸鱼/金鱼”同音错误，正常）
2. **OneBot 发语音**：`send_private_msg` 带 record 段（本地 wav）成功，QQ 记录出现
   `{"type":"record",...}`；`get_record` 成功把它转回 wav（24k→16k 自动重采样）
3. **模拟一条入站语音**（用发出去的 record 文件 id 构造事件，POST 到 8080）：
   ```
   [语音] 转写：在吗听到就回我
   [发送] 语音 #1 private 2651208410 len=10 mid=15001
   [处理] ok=True skipped=voice-reply reply=''
   ```
   HTTP 响应：`{"ok": true, "skipped": "voice-reply", "voice": true, "sent": ...}`，
   **没有 `reply` 字段**；QQ 私聊里只有一条 record 回复（无额外文本）
   把发出语音再转写回来：`在呢哪听到了有事说`（TTS 是“在呢，听到了，有事说”）
4. QQ 私聊历史确认：22:07/22:14 两条测试语音 + 22:15 一条语音回复（都是测试发的）
5. `tests/test_voice.py`（5 个）：
   - 语音消息被转写进 `incoming.text` 并回语音（不带 reply）
   - 长回复回退文本
   - `--voice-reply off` 时回文本
   - `tts_text` 清洗与长度
   - record 渲染
6. `1439 tests OK`

## 边界/未验证

- **真实用户语音**还没测过：模拟事件是构造的；`get_record` 对真实入站语音的 file id
  逻辑上一致，但需要你发一条语音确认
- “voice 回复不重复文本”只在响应形状层面验证（模拟事件不经过 NapCat quick-reply）；
  按 OneBot quick-reply 规则，没有 `reply` 字段就不会自动发
- ASR 没人名/领域词表，名字（鲸鱼娘）可能错；转写无标点
- 语音回复限 160 字（`tts_text` 后）；超长/合成失败回退 quick-reply 文本
- WAL 的“回复了但还没 ack 就崩”场景下，语音回复重放可能重复（文本回复有 auto 查重，
  语音没有）；这是窄窗口
- 真实机器重启后语音仍可用：模型/运行时都在本地磁盘；依赖 Windows 的 Huihui 语音
