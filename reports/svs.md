# 让鲸鱼娘唱歌：SVS 调研与实测

## 结论

- **Edge TTS 唱不了**：它的自定义 SSML 被微软限制为「一个 voice + 一个 prosody」，
  同一段只能整体升降调；拆成多次请求再拼接也只能得到“有起伏的朗读”，不是歌。
- **真正的歌声合成（SVS）可以在这台机器上跑**：用开源 **SXSEditor**（MIT）
  + **SoulX-Singer ONNX** 模型（Apache-2.0），通过 **DirectML** 跑在
  AMD Radeon RX 9070 XT（15.9 GB）上；语言支持中文/英文/日语。
- 已合成一段 6 秒中文试听（“你好呀，我是鲸鱼娘”，8 个音符、32 步扩散）：
  [reports/svs-sing-chinese-32.wav](svs-sing-chinese-32.wav)（另存于
  `runs/svs/sing-chinese-32.wav`），并已用 QQ 语音发给主人（01:43）。
  这次是**中文输出、标准 SVS 管线的真实歌声**；ASR 回听能听出“你好我是”
  （8 步时只回听出“你我”）。
- 目前是**通用音色**：`--cli synth` 不传参考歌手，prompt 条件置零，
  还不是“鲸鱼娘”的音色。要变成她的声线，需要制作 `.sxssinger` 歌手参考，
  这一步尚未做；后续已用 RVC 把 SVS 输出换成沃雅妮莎，见文末。

## 试过的路线

| 路线 | 结果 | 说明 |
|---|---|---|
| Edge TTS 变调/SSML | 不可行 | 自定义 SSML 已禁用；同一输出只能整段一个 pitch |
| Sinsy 在线（支持中文） | 未进行 | `sinsy.jp` 本机直连超时；老 HMM/DNN 音色，作为后备 |
| **SXSEditor + SoulX-Singer ONNX** | **已跑通** | 有 headless CLI；AMD DirectML 可推理；中英日 |
| OpenUtau Chiaki + DiffSinger | 未尝试 | 有 CLI `render`，但需要单独声库；本次选了零样本的 SoulX-Singer |

## 实际环境与安装

- 应用：SXSEditor 3.0.2（Electron 45、Node 24）解压到
  `D:\EEL-SXSEditor\{app}\SXSEditor.exe`
  - 官方安装包是 Inno Setup、需要管理员；当前会话非管理员，用 innounp 2.71.4
    提取后直接跑。**必须放在本地磁盘**：放在 OneDrive 路径下 CLI 会静默退出，
    移到 `D:\EEL-SXSEditor` 后正常。
  - 安装包/解包工具/日志在 `D:\SXSSetup`。
- 模型：fp16 核心模型（17 个文件，约 1.45 GB）下载到
  `C:\Users\26512\AppData\Roaming\SXSEditor\onnx_models\fp16\`
  - `settings.json` 里设置 `"modelPrecision": "fp16"`。
  - 只下载了 9 个核心模型及其 `.onnx.data`；`preprocess/`、`basic_pitch_model/`
    还没下载，制作参考歌手/MIDI 抽取时需要补。
  - 使用的是 ModelScope `syxppp/SoulX-Singer-onnx-directml-fp16`；
    同源还有 fp32（3.89 GB）和 int8（1.54 GB）。
- 运行时：AMD RX 9070 XT 15.9 GB，DirectML；5 个模型 CPU、4 个 DML。
  - `init-pipeline` 用时约 7.7s。
  - 6 秒、32 步：69.4s；8 步：18.7s；1 秒、4 步：2.7s。
  - 8 步 RTF≈0.35（预览档，6 秒音频耗 17s），32 步 RTF≈0.087（约 11.6 倍耗时）。

## 实测命令

```powershell
$exe = 'D:\EEL-SXSEditor\{app}\SXSEditor.exe'
# 查看模型/环境
& $exe --cli info
& $exe --cli init-pipeline

# 最小验证（默认两个音素音符，1 秒）
& $exe --cli synth --out D:\SXSSetup\sing-test.wav --steps 4

# 中文歌词示例（一个音符一个字，pitch 为 MIDI，start/duration 为拍，bpm=90）
# 注：实际执行时用 Node 的 spawnSync 传 JSON（runs/sxs_sing32.js），
# 避免 PowerShell 对含双引号 JSON 的转义问题；下面的 --notes 是等价参数示意。
$notes = '[{"pitch":60,"start":0,"duration":1,"lyric":"你"},{"pitch":62,"start":1,"duration":1,"lyric":"好"},{"pitch":64,"start":2,"duration":1,"lyric":"呀"},{"pitch":64,"start":3,"duration":1,"lyric":"我"},{"pitch":62,"start":4,"duration":1,"lyric":"是"},{"pitch":60,"start":5,"duration":1,"lyric":"鲸"},{"pitch":62,"start":6,"duration":1,"lyric":"鱼"},{"pitch":64,"start":7,"duration":2,"lyric":"娘"}]'
& $exe --cli synth --out D:\SXSSetup\sing-chinese-32.wav --steps 32 --bpm 90 --notes $notes
```

`synth` 输出的是 24 kHz、32-bit float WAV（`eel.voice` 的 wav 读取器读不了这种格式）；
给 QQ/本地播放前要转成 16-bit PCM，本次试听文件就是转换后的 16-bit 版本。

## 还没有做 / 下一步

1. **鲸鱼娘声线**：用 SXSEditor 的“歌手创建器”从参考音频制作 `.sxssinger`，
   再用 `synth-project --singer` 或项目文件合成；CLI 目前没有“从参考音频创建歌手”
   的命令，只能通过 GUI 或导入已有 `.sxssinger`。
   - 参考音频需要干净的人声、无伴奏；Singer Creator 有 30 秒上限。
   - 可以先用现有 Edge TTS（Xiaoxiao）生成一段人声作参考，试验 SoulX-Singer
     能否从“说话声”迁移到“歌声”；或者找一个已有歌手文件。
   - 涉及克隆真实人的声音时需要注意授权/同意；用我们自己 TTS 声线或已授权声库更稳。
2. **接入 EEL**：把“歌词→音符→SXSEditor CLI→WAV”封装成脚本/技能，
   接到 QQ 语音和本地麦克风回复；需要处理长耗时（32 步 6 秒要 69 秒）、排队、
   失败回退，以及“唱”和“说”的音色是否要一致。
3. **性能/质量**：预览用 8 步，正式用 32 步；fp32 可能更自然但模型更大、更慢；
   也可试 int8。当前只测了 fp16。
4. 补下载 `preprocess/`、`basic_pitch_model/` 用于歌手创建、MIDI 抽取与音高预处理。

## 许可

- SXSEditor：MIT。
- SoulX-Singer ONNX：ModelScope README 标注 Apache-2.0。
- 部署前仍需确认参考声音的授权与使用范围。

## 后续：已换成沃雅妮莎 RVC 声线（2026-12-19）

- 把通用音色的 `svs-sing-chinese-32.wav` 送过本地 RVC worker（woyanisha08），
  生成 [svs-woyanisha.wav](svs-woyanisha.wav)，已用 QQ 语音发给主人。
- RVC 侧是通用后处理：只要给 worker 一个 WAV 就能变声；日常说话也走同一 worker，
  见 [rvc.md](rvc.md)。参数采样后默认用 `pm` 音高（`index_rate=0.3`、
  `protect=0.2`），用户确认唱歌 PM 版没有电音。
- **在线点歌**：现已接入预置曲目《小星星》的在线入口（点歌 → 预置 SVS+RVC
  歌曲 → 麦克风/QQ 播放），见 [agent-voice.md](agent-voice.md)。
  **仍未做**：任意歌词/旋律的实时 SVS 生成；歌曲是离线预生成的片段。
