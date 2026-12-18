# 沃雅妮莎声线：本地 RVC 变声

## 结论

- 日常说话和已经生成的唱歌试听，现在都走同一个本地 RVC 模型：**原神-沃雅妮莎（woyanisha08）**。
- 日常 TTS 链路变成：**edge-tts（Xiaoxiao）→ RVC worker（仅变声，不改内容/语调）→ WAV**。
  已用麦克风实说「听得到」走通一遍：门禁通过 → Agent → TTS → RVC（worker 日志 03:48:10），
  没有回退原声。
- 唱歌试听已从 SoulX-Singer 通用音色转成沃雅妮莎：
  [reports/svs-woyanisha.wav](svs-woyanisha.wav)；日常说话试听：
  [reports/tts-woyanisha.wav](tts-woyanisha.wav)。两段都已用 QQ 语音发给主人。
- SVS 侧已把已有试听换成目标声线；在线点歌后来已接入预置曲目《小星星》，
  并补上了 Agent 的声音/唱歌能力认知，见 [agent-voice.md](agent-voice.md)。
  仍未做任意歌词/旋律的实时 SVS 生成。

## 模型来源

主人提供的压缩包 `D:\BaiduNetdiskDownload\沃雅妮莎音色.zip`（71.06 MB）：

| 文件 | 说明 |
|---|---|
| `woyanisha08.pth` | RVC v2，40 kHz，f0=1，109 说话人槽（导出时取 1）；52.67 MB |
| `woyanisha08_added_IVF156_Flat_nprobe_1_woyanisha08_v2.index` | 检索 index；18.39 MB |

解压到 `D:\EEL-RVC\woyanisha08\`；没有上传到仓库，模型文件仍留在本机。

## 运行时

独立 Python 3.12 venv，放在 `D:\EEL-RVC\venv`，避免和主线 sherpa-onnx 的
numpy / onnxruntime 版本互相污染。

| 包 | 版本 |
|---|---|
| torch | 2.5.1+cpu |
| onnxruntime | 1.32.0 |
| numpy | 1.26.4 |
| faiss-cpu | 1.10.0 |
| tts-with-rvc-onnx | 0.1.10 |
| rvc | 0.3.5（只用于把 .pth 导出成 ONNX） |

关键依赖用腾讯 PyPI 镜像安装；大文件 torch 用直接下载轮子，比走 pip 镜像快。

### 基础模型

| 文件 | 来源 | 大小 |
|---|---|---|
| `vec-768-layer-12.onnx` | `NaruseMioShirakana/MoeSS-SUBModel`（HF 镜像） | 360.2 MB |
| `rmvpe.onnx` | `lj1995/VoiceConversionWebUI`（HF 镜像） | 344.9 MB |

放在 `D:\EEL-RVC\models\`；`HF_ENDPOINT=https://hf-mirror.com` 可用。

### .pth → ONNX

RVC 0.3.5 自带的 `rvc.modules.onnx.export.export_onnx` 直接导出的 attention
序列维度是死的：只有 T=200 能跑，300/600 都会在
`/enc_p/encoder/attn_layers.0/Reshape_10` 报 `input_shape_size == requested_shape_size`。
这对应 RVC-Project 上游的 ONNX attention shape 修复（commit
`deca566ab29af2a95d01949cacacf0416391453e`，
[修复来源](https://gitea.seku.su/fumiama/Retrieval-based-Voice-Conversion-WebUI/commit/deca566ab29af2a95d01949cacacf0416391453e)）。

实际处理：

1. 下载该 commit 的 `infer/lib/infer_pack/attentions_onnx.py`，把导入路径改为
   `rvc.lib.infer_pack`，放进 venv 的 `rvc/lib/infer_pack/`；
2. 把 `models_onnx.py` 的 attention 导入换成这份 `attentions_onnx`；
3. 把导出 opset 从 13 改为 17；
4. 重新导出 `woyanisha08_fixed.onnx`（105.79 MB）。

验证：`T=200/300/600/1200` 四档输入都能出正确长度的音频。

## worker 与集成

- `scripts/rvc_server.py`：常驻 HTTP worker，加载
  `woyanisha08_fixed.onnx`、index、ContentVec、音高提取资源（默认 PM；
  RMVPE 仍可选），默认 `device=cpu`；
  提供 `GET /health` 和 `POST /convert`（传源路径、输出路径，worker 写 WAV）；
  所有转换串行。
- `scripts/start_rvc.ps1`：幂等启动，最多等 60 秒健康；日志
  `runs/rvc/start.log`、`runs/rvc/worker.log`。
- `scripts/boot_eel.ps1`：启动顺序中新增 2.5 步，在哨兵/bot 之前拉起 RVC。
- `eel/rvc.py`：主 bot 的 HTTP 客户端；JSON 错误会带 HTTP 状态和 worker 错误详情。
- `eel/voice.py`：
  - `Speech` 新增 `rvc_url`、`rvc_pitch`、`rvc_index_rate`、`rvc_f0_method`、
    `rvc_protect`；
  - `synthesize()` 先说（Edge 或 SAPI），再由 `_maybe_rvc()` 把源音频交给 worker；
  - RVC 产物按 **model_id + 参数 + 源文件名** 缓存；worker 不可用或转换失败时
    明确打印 `[TTS] RVC 转换失败，回退原声` 并返回源音频，不阻断回复。
- `scripts/run_qq_bot.py`：新增
  `--rvc-url`（默认 `http://127.0.0.1:5057`）、`--rvc-pitch`（0）、
  `--rvc-index-rate`（0.3）、`--rvc-f0`（pm）、`--rvc-protect`（0.2）。
  `--rvc-url ""` 可关掉变声。
- 启动日志：
  ```
  [TTS] RVC 声线：开（http://127.0.0.1:5057；f0=pm，index=0.3，protect=0.2）
  ```
- 实机速度：4 秒左右源音频转换约 4 秒；6 秒 SVS 样音首次转换约 6.5 秒
  （worker 初始化约 1.2 秒）。CPU 推理，没装 DirectML 版 onnxruntime。

## 实测

1. 直接 `Speech(..., rvc_url=...)` 合成「在吗，听得到吗？听到就回我一句。」：
   RVC 后回听 ASR 为「在吗听得到吗听到就回我一句」，内容一致。
2. 唱歌原音 `svs-sing-chinese-32.wav`（SVS 通用音色）→ RVC →
   `svs-woyanisha.wav`；另存 `reports/`。
3. bot 重启后启动日志出现 RVC 开；扬声器播测试语音，麦克风抓到「听得到」，
   门禁通过 → Agent 回复「听得到。」→ worker 日志出现对应转换，无回退。
4. 新增 `tests/test_rvc.py` 6 个：健康检查、转换成功、HTTP 错误详情、
   Speech 使用并缓存 RVC、失败回退源音频、默认参数锁为 PM。
5. 全量测试 **1458 tests OK**（PM 默认参数后）。

## 参数采样：用户选定 PM 固定音高（2026-12-19 04:00）

用户反馈 rmvpe 默认版“声音不太拟合，中间有电音”。于是用直接调用 RVC
引擎的方式做了一轮参数采样（同一句说话 + 同一段 SVS 唱歌，各自带原声对照），
两条带报读标签的合并采样已发 QQ：

| 采样标签 | index_rate | protect | pitch | f0 |
|---|---|---|---|---|
| 当前 | 0.6 | 0.33 | 0 | rmvpe |
| 少索引、多保护 | 0.2 | 0.15 | 0 | rmvpe |
| 高索引、更像 | 0.9 | 0.3 | 0 | rmvpe |
| 降/升 2 个半音 | 0.3 | 0.2 | -2 / +2 | rmvpe |
| **PM 固定音高** | **0.3** | **0.2** | **0** | **pm** |
| 晓伊源声（仅说话） | 0.6 | 0.33 | 0 | rmvpe |

用户选择：说话和唱歌都用 **PM 固定音高** 那版，没有电音。注意这一版同时
降低了 index_rate（0.6→0.3）和 protect（0.33→0.2），因此最终默认是
**f0=pm、index_rate=0.3、protect=0.2、pitch=0** 这一整组，而不是只改 f0。
rmvpe 仍通过 `--rvc-f0 rmvpe` 可选；如果之后更在意音色贴近度，可保持 pm
单独把 index_rate 试回 0.6/0.9。

- 波形检查：原样音无削波、静音段无底噪；因此电音更像是 RVC 音高提取/检索
  带来的伪影。换成 PM 这一组后用户在试听里确认消失。
- 选中的两个 PM 版本已替换到 `reports/tts-woyanisha.wav`、
  `reports/svs-woyanisha.wav`；原始采样和参数表在 `D:\EEL-RVC\sampling`。
- 说话 PM 版回听 ASR 仍是「在吗听得到吗听到就回我一句」；唱歌原音 SVS 本身
  也有合成感，RVC 只能换音色，不能把 SVS 的合成痕迹完全变成真人。

## 已知限制

- 主线仍保留 edge-tts 源声。RVC worker 不可用、模型加载失败、或转换失败时，
  自动回退原声；这不是静默故障，日志会打印原因。
- RVC 只改音色，不改内容或语调；专有名词/生僻字的发音可能被模型改差
  （测试句里“鲸鱼娘”“沃雅妮莎”ASR 回听有误，但普通短句正常）。
- CPU 转换有数秒延迟，会叠加在 Agent 回复之后；后续可换 DirectML 版
  onnxruntime 提速。
- worker 目前由开机脚本启动，不在三个哨兵的守护范围内；如果它中途崩溃，
  bot 会回退 Edge 声，需要重新运行 `scripts/start_rvc.ps1` 或重启机器人。
- 模型来自社区分享的授权/分发不明确的 RVC 模型；仅本机个人使用，建议不要外传。
  若之后要公开分发机器人语音，先确认模型授权。
