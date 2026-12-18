# 音色升级：SAPI → edge-tts 神经语音

## 反馈

你现场用麦克风说「哇你这声音怎么这么人机啊」「外部组件你这个太拉胯了现在」。
原因是当时 TTS 用的是 Windows SAPI `Microsoft Huihui Desktop`（旧拼接式语音）。

## 现在的方案

| 项 | 值 |
|---|---|
| 默认引擎 | **edge-tts 7.4.2**（微软在线神经语音） |
| 默认音色 | `zh-CN-XiaoxiaoNeural` |
| 输出 | MP3（edge）；本地播放用 Windows MCI，QQ 语音用 NapCat record（NapCat 转 silk） |
| 回退 | 网络/服务/未安装时自动回退 Windows SAPI `Microsoft Huihui Desktop`（WAV） |
| 开关 | `--tts-engine auto|edge|sapi`（默认 auto）；`--tts-voice`；`--sapi-voice` |

可用中文音色（edge）：

```
zh-CN-XiaoxiaoNeural    标准女声，默认
zh-CN-XiaoyiNeural      年轻活泼女声（更像少女）
zh-CN-YunxiNeural       男声
zh-CN-YunjianNeural     男声
zh-CN-YunxiaNeural      少年
zh-CN-YunyangNeural     男声（播音腔）
zh-CN-liaoning-XiaobeiNeural   东北口音
zh-CN-shaanxi-XiaoniNeural     陕西口音
```

换音色（重启 bot 生效）：

```bash
python scripts/run_qq_bot.py ... --tts-voice zh-CN-XiaoyiNeural
```

也可以写进启动脚本/命令；当前启动脚本没写死，走默认。

## 实现

- `eel/voice.py`
  - `Speech.__init__(tts_voice=..., sapi_voice=..., tts_engine="auto")`
  - `synthesize()`：先试 `_synthesize_edge`（asyncio 调 edge-tts，15s 超时，
    `.part.mp3` 临时文件 + 原子替换，按音色/文本缓存），失败自动 `_synthesize_sapi`
  - `play_audio(path)`：wav 用 winsound，mp3 用 `winmm.mciSendStringW`
    （`open ... type mpegvideo alias ...` → `play ... wait` → `close`）
  - SAPI 回退仍用 `scripts/sapi_tts.ps1`
- `eel/mic.py`：播放走 `play_audio`；MCI 播放失败时显式回退 SAPI
- `scripts/run_qq_bot.py`：新参数 `--tts-engine/--tts-voice/--sapi-voice`；
  启动日志现在会打印 `TTS auto / zh-CN-XiaoxiaoNeural`
- 安装（本机已装；一次性）：

```bash
python -m pip install -i https://mirrors.aliyun.com/pypi/simple edge-tts
```

它会装 aiohttp/aiosignal/attrs/frozenlist/multidict/yarl/certifi/tabulate 等依赖。
`scripts/fetch_voice.py` 顶部也补了这条说明。

## 验证

1. `Speech.synthesize("你好，我是鲸鱼娘。")` → 返回 `tts-<hash>.mp3`（13824 字节）；
   显式 `engine="sapi"` → 返回 `.wav`，再用 FireRed ASR 转写回 `你好我是鲸鱼娘`
2. MCI 能打开/播放 edge MP3（`mci open ... rc=0`，`play ... wait` 正常返回）
3. NapCat 接受 MP3 作为 record 发送：`send_private_msg` 返回 ok，QQ 私聊历史出现
   record（file id `82475e6a-cbcb-4a9b-8a3b-d3fa543d035a`）
4. 重启后 bot 日志：
   ```
   语音：开（入站转写 + 纯语音回复；TTS auto / zh-CN-XiaoxiaoNeural）
   ```
   再用扬声器播放「在吗，听得到吗？听到就回我一句。」，麦克风听到并回复「听得到。」，
   没有出现 `[TTS] edge 合成失败`/`[麦克风] 播放失败` 回退日志
5. 新增 `tests/test_tts.py`（4 个）：auto 优先 edge、失败回退 SAPI、
   edge-only 不回退、sapi-only 跳过 edge
6. 全量测试通过

## 代价

- **在线依赖**：edge-tts 会把要朗读的文本发到微软的语音服务；断网/服务异常时
  自动回退 SAPI（音色又变回机器人声，日志会报 `[TTS] edge 合成失败，回退 SAPI`）
- 首次合成有网络延迟（通常 1-2s）；之后同文本走缓存
- 隐私上如果不想把回复文本发给第三方，可以用 `--tts-engine sapi`；
  后续也可以换本地中文神经 TTS（sherpa-onnx 的 VITS/Matcha 等）来兼顾音色与离线

## 备注

- 默认音色选 Xiaoxiao（自然、通用）；如果你更想要少女感，试
  `zh-CN-XiaoyiNeural`，我可以直接改默认
- QQ 语音回复和本地麦克风回复共用同一 `Speech`，所以两边都换成了神经音色
- 歌声合成（SVS）不是 Edge TTS 能做的；已另做调研并实测 SXSEditor + SoulX-Singer，见 [svs.md](svs.md)

## 后续升级：沃雅妮莎 RVC 声线（2026-12-19）

- 现在 `Speech.synthesize()` 在 edge/SAPI 源音频之后多了一步 **本地 RVC 变声**：
  Edge 的 Xiaoxiao 仍负责内容和语调，RVC 模型 `woyanisha08` 只负责把音色换成
  沃雅妮莎；输出为 WAV。
- 语音链路：`edge-tts → RVC worker(127.0.0.1:5057) → WAV`；worker 不可用时回退源声，
  日志会明确打印 `[TTS] RVC 转换失败，回退原声`。
- 新增启动/配置参数和独立运行时，详见 [rvc.md](rvc.md)；新增试听
  [tts-woyanisha.wav](tts-woyanisha.wav)。
- 参数采样后，当前默认：`f0=pm`（PM 固定音高）、`index_rate=0.3`、
  `protect=0.2`；rmvpe 版在用户试听中有电音，已换掉。
- Agent 现在会在每轮 prompt 里被告知自己的说话/唱歌能力；预置点歌入口见
  [agent-voice.md](agent-voice.md)。
- 全量测试已包含新的 RVC 客户端/Speech 回退用例。
