"""把 EEL 的分级记忆会话接到 QQ：跑一个 OneBot 上报接收器。

## 前置：本机还没有 OneBot 桥

QQ 客户端在跑（`D:\QQ\QQ.exe`），但没有任何桥（NapCat / LLOneBot / go-cqhttp）。
所以这个脚本现在**连不上真实 QQ**——它需要你先装一个桥。

装 NapCat（推荐，接管已登录的 QQNT）：

1. 下载 NapCat（<https://github.com/NapNeko/NapCatQQ>），按它的说明装进 QQNT；
2. 打开它的 WebUI，配置 **HTTP 服务端**（默认 3000）和 **HTTP 上报地址**；
3. 上报地址填本脚本打印的地址（默认 `http://127.0.0.1:8080/`）；
4. 记下 token，用 `--token` 传进来。

装好之后：

```bash
python scripts/run_qq_bot.py --base-url http://127.0.0.1:3000 --token <token>
```

## 它在做什么

```
QQ 消息 → NapCat → HTTP 上报 → 本脚本 → ChatSession.say()
                                              ↓ 分级记忆（L1 上下文 / L2 热引用 / L3 磁盘）
                                         回复 → NapCat → QQ
```

每个 (私聊/群, peer) 一个会话：**同一人/同一群上下文连续**，不同人互不污染。

## 两种后端（`--backend`）

| 后端 | 回复由谁产生 | 适合 |
|---|---|---|
| **`acp`（默认）** | 常驻 `dsh --profile acp`，多会话、无冷启动 | 真做事，且要连续对话 |
| `dsh` | `dsh --profile headless`，**每条消息起一个进程** | 一次性任务（慢，但互不影响） |
| `eel` | EEL 自己的 `ChatSession`（单次模型调用 + 分级记忆） | 纯聊天、省钱、快速验证记忆 |

`dsh` 后端每个 peer 有固定工作目录——DSH 采纳既有会话时**要求 cwd 一致**，
不一致会拒绝续接。所以别手动改那个目录。
"""

import argparse
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402
from eel.acpclient import AcpBackedChat, AcpServer, AcpSessions  # noqa: E402
from eel.chat import ChatSession  # noqa: E402
from eel.dshbridge import DshBackedChat, DshRunner, PeerSessions  # noqa: E402
from eel.evolve import Evolver  # noqa: E402
from eel.evolve_chat import EvolveBridge  # noqa: E402
from eel.chatmem import FileHot, MemoryConfig, make_hot  # noqa: E402
from eel.adversary import Adversary  # noqa: E402
from eel.amend import AmendGate  # noqa: E402
from eel.amend_chat import AmendBridge, RevertBridge  # noqa: E402
from eel.behavior import Behaviour  # noqa: E402
from eel.lorebook import Lorebook  # noqa: E402
from eel.explore import (  # noqa: E402
    Budget,
    Explorer,
    load_gaps,
    load_history,
    pick_topics,
    record_gap,
    save_history,
)
from eel.selfstory import StoryStore, update as story_update  # noqa: E402
from eel.sleep import SleepConfig, sleep  # noqa: E402
from eel import review as review_mod  # noqa: E402
from eel.memory import MemoryStore  # noqa: E402
from eel.gate import Gate, MIC_PROMPT  # noqa: E402
from eel.initiative import InitiativeConfig  # noqa: E402
from eel.initiative_loop import Ticker  # noqa: E402
from eel.persona import load as load_persona  # noqa: E402
from eel.vision import VisionConfig  # noqa: E402
from eel.onebot import Bot, OneBotClient, serve_http  # noqa: E402
from eel.song import SongReply, song_for_request  # noqa: E402
from eel.inbox_wal import InboxWAL  # noqa: E402
from eel.workspace import Workspace  # noqa: E402


def make_session_factory(data_dir: Path, call):
    cache: dict[tuple[str, int], ChatSession] = {}

    def factory(incoming):
        key = (incoming.scope, incoming.peer_id)
        if key not in cache:
            cold = Workspace(data_dir / "cold" / f"{key[0]}-{key[1]}")
            hot = FileHot(data_dir / "hot" / f"{key[0]}-{key[1]}.jsonl")
            cache[key] = ChatSession(f"{key[0]}-{key[1]}", cold, hot, call,
                                     MemoryConfig())
        return cache[key]

    return factory


def make_dsh_factory(data_dir: Path, runner: DshRunner, cold_for):
    """每个 peer 一个固定 cwd + 持久化的 DSH 会话 id。"""
    sessions = PeerSessions(data_dir / "peers", runner)
    cache: dict[str, DshBackedChat] = {}

    def factory(incoming):
        bucket = f"{incoming.scope}-{incoming.peer_id}"
        if bucket not in cache:
            cache[bucket] = DshBackedChat(bucket, sessions, cold_for(bucket))
        return cache[bucket]

    return factory


def echo(prompt: str) -> str:
    last = prompt.splitlines()[-1] if prompt.splitlines() else ""
    return f"（本地回声）{last[:60]}"


class _Tee:
    """同时写到控制台和日志文件。

    Start-Process 的 stdout 重定向在这台机器上时灵时不灵（实测 0 字节日志，
    进程却活着）。日志是排查的唯一依据，不能押在 shell 重定向上。
    """

    def __init__(self, *streams) -> None:
        self.streams = [st for st in streams if st is not None]

    def write(self, text: str) -> int:
        for stream in self.streams:
            try:
                stream.write(text)
            except Exception:
                pass
        return len(text)

    def flush(self) -> None:
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass


def _tee_log(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    handle = (data_dir / "bot.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = _Tee(sys.stdout, handle)
    sys.stderr = _Tee(sys.stderr, handle)


def main() -> int:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-token", default="",
                    help="OneBot API 令牌；缺省读 runs/qq-bot/api-token.txt")
    ap.add_argument("--base-url", default="http://127.0.0.1:3000",
                    help="NapCat 的 HTTP 服务端地址")
    ap.add_argument("--token", default="", help="NapCat 配置的 token")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080,
                    help="本脚本接收上报的端口")
    ap.add_argument("--data-dir", default=str(ROOT / "runs" / "qq-bot"))
    ap.add_argument("--backend", choices=("acp", "dsh", "eel"), default="acp",
                    help="acp=常驻 DSH（默认）；dsh=每条起一个进程；eel=只调模型")
    ap.add_argument("--permission-mode", default="workspace-write",
                    help="dsh 后端的权限预设（默认 workspace-write，不给全盘）")
    ap.add_argument("--agent-timeout", type=int, default=300,
                    help="单条消息的 DSH 运行超时（秒）")
    ap.add_argument("--acp-patch", default=str(ROOT / "specs" / "acp-image.patch.yml"),
                    help="覆盖 acp profile（让模型声明图片输入）")
    ap.add_argument("--initiative", choices=("off", "dry", "on"),
                    default="on",
                    help="主动开口：off 关 / dry 只生成不发送 / on 真发")
    ap.add_argument("--initiative-prob", type=float, default=0.03)
    ap.add_argument("--initiative-interval", type=int, default=60)
    ap.add_argument("--initiative-idle", type=int, default=180)
    ap.add_argument("--initiative-cooldown", type=int, default=900)
    ap.add_argument("--group-gate", choices=("off", "mention", "semantic"),
                    default="semantic",
                    help="群聊门控：off 全回 / mention 只回@ / semantic 先判断")
    ap.add_argument("--gate-name", default="鲸鱼娘",
                    help="门控里用的 bot 名字")
    ap.add_argument("--group-gate-min-confidence", type=float, default=0.7,
                    help="群聊语义门禁置信度阈值（默认 0.7；补回扫描也用）")
    ap.add_argument("--review", choices=("on", "off"), default="on",
                    help="间隔重复：学过的条目按 1/3/7/21/60 天回访")
    ap.add_argument("--explore", choices=("on", "off"), default="on",
                    help="自主探索：空闲时自己查缺口并写入记忆/设定")
    ap.add_argument("--explore-interval", type=int, default=900)
    ap.add_argument("--explore-idle", type=int, default=600)
    ap.add_argument("--explore-per-hour", type=int, default=3)
    ap.add_argument("--explore-timeout", type=float, default=300)
    ap.add_argument("--behavior", choices=("on", "off"), default="on",
                    help="行为层：精力/情绪/好奇心影响回复的收放")
    ap.add_argument("--keep-awake", choices=("on", "off"),
                    default="on",
                    help="阻止系统休眠（24/7 服务必需）")
    ap.add_argument("--memory", choices=("on", "off"), default="on",
                    help="记忆：每轮评估并落盘（L3 jsonl + L2 Redis 镜像）")
    ap.add_argument("--amend", choices=("on", "off"), default="on",
                    help="开放设定层：/amend 改宪法，/revert 回退（默认开）")
    ap.add_argument("--amend-cooldown", type=int, default=600,
                    help="两次修正之间的最小间隔（秒）")
    ap.add_argument("--evolve", choices=("on", "off"), default="on",
                    help="自进化：允许 /evolve 让 agent 改 EEL（副本+测试+落地）")
    ap.add_argument("--evolve-timeout", type=int, default=900,
                    help="一次进化任务的超时（秒）")
    ap.add_argument("--adversary", choices=("on", "off"), default="on",
                    help="对抗校验：回复先过裁判，不合格重写一次（默认开）")
    ap.add_argument("--persona",
                    default=str(ROOT / "specs" / "eel-persona.json"),
                    help="L0 设定文件（监管层持有，执行层只读）")
    ap.add_argument("--hot-sentinel", default="",
                    help="用 Redis Sentinel 发现主，如 127.0.0.1:26379,127.0.0.1:26380")
    ap.add_argument("--master-name", default="eel-master")
    ap.add_argument("--hot-backend", choices=("auto", "redis", "file"),
                    default="auto", help="L2 热记忆后端（默认自动选 Redis）")
    ap.add_argument("--send", choices=("never", "auto", "always"),
                    default="never",
                    help="桥是否主动发送：never=不发（默认；HTTP 响应里的 reply 会被 "
                         "NapCat quick-reply 自动发回，群聊带引用）；"
                         "auto=没发过才补发；always=总是发")
    ap.add_argument("--voice", choices=("on", "off"), default="on",
                    help="语音：入站转写（sherpa-onnx）+ 出站合成（Windows SAPI）")
    ap.add_argument("--voice-reply", choices=("on", "off"), default="on",
                    help="语音回复：纯语音自动；QQ 文字消息可让 Agent 用 "
                         "[[语音]] 主动选择（太长/失败回退文本）")
    ap.add_argument("--tts-engine", choices=("auto", "edge", "sapi"),
                    default="auto",
                    help="TTS：auto=Edge 神经语音，失败回退 SAPI；"
                         "edge=只用 Edge；sapi=只用 SAPI")
    ap.add_argument("--tts-voice", default="zh-CN-XiaoxiaoNeural",
                    help="Edge 中文音色（Xiaoxiao/Xiaoyi/Yunxi/Yunjian…）")
    ap.add_argument("--sapi-voice", default="Microsoft Huihui Desktop",
                    help="SAPI 回退音色")
    ap.add_argument("--rvc-url", default="http://127.0.0.1:5057",
                    help="RVC 变声 worker 地址；空=不用 RVC（保持源声）")
    ap.add_argument("--rvc-pitch", type=int, default=0,
                    help="RVC 变调半音数")
    ap.add_argument("--rvc-index-rate", type=float, default=0.3,
                    help="RVC index_rate（0-1）")
    ap.add_argument("--rvc-f0", choices=("rmvpe", "pm", "harvest", "dio"),
                    default="pm", help="RVC 音高提取算法")
    ap.add_argument("--rvc-protect", type=float, default=0.2,
                    help="RVC protect（0-0.5）")
    ap.add_argument("--mic", choices=("on", "off"), default="off",
                    help="本地麦克风语音对话（默认关；启动脚本会显式打开）")
    ap.add_argument("--mic-device", default="Insta360",
                    help="输入设备名子串（默认 Insta360）")
    ap.add_argument("--mic-wake", default="",
                    help="唤醒词；空=任何说话都触发；如 鲸鱼娘")
    ap.add_argument("--mic-gate", choices=("off", "semantic"),
                    default="semantic",
                    help="本地麦克风转写门禁：off 不过滤 / "
                         "semantic 先用宽松分类器判断是否该回")
    ap.add_argument("--dry-run", action="store_true",
                    help="只处理不发送（等同于 --send never）")
    ap.add_argument("--offline", action="store_true",
                    help="不调模型，用回声（测试接线用）")
    ap.add_argument("--allow-users", default="",
                    help="允许的 QQ 号，逗号分隔；* 表示全放行")
    ap.add_argument("--allow-groups", default="",
                    help="允许的群号，逗号分隔；* 表示全放行")
    ap.add_argument("--allow-file", default="",
                    help='白名单 JSON；缺省读 specs/qq-allowlist.json')
    ap.add_argument("--notify-denied", action="store_true",
                    help="被拒时回一句（默认静默）")
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    _tee_log(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    if args.offline:
        call = echo
        print("离线模式：回复用回声，不调模型")
        session_factory = make_session_factory(data_dir, call)
    elif args.backend == "acp":
        server = AcpServer(init_timeout=90, patch=args.acp_patch or None)
        print(f"ACP 图片能力：{'支持' if server.image_supported else '不支持'}"
              f"（patch={args.acp_patch or '无'}）")
        sessions = AcpSessions(server, data_dir / "acp")
        if args.hot_sentinel:
            # 主从切换后写死的地址会连到"降级成从库的旧主"（写报 READONLY），
            # 所以 L2 也按哨兵发现主。
            from eel.redis_failover import FailoverRedis

            pairs = []
            for item in args.hot_sentinel.split(","):
                host, _, port = item.strip().partition(":")
                pairs.append((host, int(port)))
            hot = FailoverRedis(pairs, args.master_name)
            print(f"L2 热记忆：redis-sentinel（{args.hot_sentinel}，"
                  f"主={hot.master_address()}）")
        else:
            hot = make_hot(data_dir / "hot.jsonl", backend=args.hot_backend)
        adversary = None
        if args.adversary == "on":
            from integrations.deepseek import make_caller

            critique_caller = make_caller()
            adversary = Adversary(call=critique_caller)
            print(f"对抗校验：开（裁判模型 {critique_caller.model}）")
        else:
            print("对抗校验：关")

        memory = None
        memory_call = None
        lore = None
        behaviour = None
        # 行为层与记忆解耦：关掉记忆也该有精力/情绪，否则 --memory off 时
        # ticker 拿到的 behaviour 是未定义变量（NameError）。
        if args.behavior == "on":
            behaviour = Behaviour(path=data_dir / "behavior.json")
            print(f"行为层：开（精力 {behaviour.state.energy:.2f}，"
                  f"心情 {behaviour.state.mood:.2f}）")
        if args.memory == "on":
            embedder = None
            try:
                from eel.embed import OnnxEmbedder

                embedder = OnnxEmbedder()
                print(f"向量：{embedder.dim} 维（本地 bge-small-zh）",
                      flush=True)
            except Exception as exc:
                print(f"向量不可用（退回关键词）：{exc}", flush=True)

            from eel.reward import RewardModel

            reward_model = RewardModel.load(data_dir / "reward_model.json")
            memory = MemoryStore(data_dir / "memory", hot=hot,
                                 db_path=data_dir / "memory.db",
                                 embedder=embedder)
            lore = Lorebook(data_dir / "lore" / "global.jsonl")
            story_store = StoryStore(data_dir / "self.json")
            if story_store.load().story:
                print(f"自画像：v{story_store.load().version} 已加载")
            from integrations.deepseek import make_caller

            memory_call = make_caller()
            print(f"记忆：开（L3 {memory.root} · L2 镜像 {hot.name}）")
        else:
            print("记忆：关")

        persona = None
        if args.persona:
            persona = load_persona(args.persona)
            print(f"L0 设定：v{persona.version} digest={persona.digest}"
                  f"（{len(persona.invariants)} 条不可违反）")
        print(f"L2 热记忆：{hot.name}（Redis 可用时自动用 Redis）")

        def cold_for(bucket: str):
            return Workspace(data_dir / "cold" / bucket)

        cache: dict[str, AcpBackedChat] = {}

        def acp_factory(incoming):
            bucket = f"{incoming.scope}-{incoming.peer_id}"
            if bucket not in cache:
                cache[bucket] = AcpBackedChat(bucket, sessions,
                                              cold_for(bucket),
                                              timeout=args.agent_timeout,
                                              hot=hot, persona=persona,
                                              adversary=adversary,
                                              memory=memory,
                                              memory_call=memory_call,
                                              lore=lore,
                                              behaviour=behaviour,
                                              policy_owner=2651208410,
                                              selfstory=story_store.load().render(),
                                              feedback_path=data_dir / "feedback.jsonl",
                                              reward=reward_model)
            return cache[bucket]

        evolve_bridge = None
        if args.evolve == "on":
            evolver = Evolver(ROOT, python=sys.executable)
            evolve_bridge = EvolveBridge(evolver, server,
                                         timeout=args.evolve_timeout)
            print(f"自进化：开（副本目录 {evolver.root}）")
            print("  禁区：" + "、".join(("specs/eel-persona*.json",
                                          "eel/persona.py", "eel/evolve.py")))
        else:
            print("自进化：关")

        # 修正案闸门：监管层也开放，但只增不减 + 双裁判 + 冷却 + 快照
        amend_bridge = revert_bridge = None
        if args.amend == "on":
            from integrations.deepseek import make_caller

            judge = make_caller()
            gate = AmendGate(ROOT,
                             python=sys.executable,
                             reviewers=2,
                             cooldown_s=args.amend_cooldown,
                             review_call=judge)
            amend_bridge = AmendBridge(gate, server, ROOT,
                                       timeout=args.evolve_timeout)
            revert_bridge = RevertBridge(gate)
            print(f"修正案：开（双裁判 + 冷却 {args.amend_cooldown}s + 快照）")
        else:
            print("修正案：关（设定层只读）")

        def guarded_factory(incoming):
            text = getattr(incoming, "text", "") or ""
            if revert_bridge is not None and revert_bridge.matches(text):
                return revert_bridge
            if amend_bridge is not None and amend_bridge.matches(text):
                return amend_bridge
            if evolve_bridge is not None and evolve_bridge.matches(text):
                return evolve_bridge
            return acp_factory(incoming)

        session_factory = guarded_factory
        print("后端：常驻 ACP（一个 DSH 进程，多会话，无冷启动）")
        print(f"  会话表：{data_dir / 'acp' / 'acp-sessions.json'}")
        print(f"  单条超时：{args.agent_timeout}s")
    elif args.backend == "dsh":
        runner = DshRunner(timeout=args.agent_timeout,
                           permission_mode=args.permission_mode,
                           approval_policy="never")

        def cold_for(bucket: str):
            return Workspace(data_dir / "cold" / bucket)

        session_factory = make_dsh_factory(data_dir, runner, cold_for)
        print(f"后端：DSH headless（每条消息一次完整 agent 运行）")
        print(f"  权限预设：{args.permission_mode}；超时 {args.agent_timeout}s")
        print(f"  工作目录：{data_dir / 'peers'}（每 peer 一个，勿手改）")
    else:
        from integrations.deepseek import make_caller

        caller = make_caller()
        call = caller
        print(f"后端：EEL ChatSession（单次模型调用），模型 {caller.model}")
        session_factory = make_session_factory(data_dir, call)

    allow = AllowList.resolve(
        users=args.allow_users, groups=args.allow_groups,
        file=args.allow_file,
        default_file=str(ROOT / "specs" / "qq-allowlist.json"))
    print(f"白名单：{allow.describe()}")
    if not allow.allow_all and not allow.users and not allow.groups:
        print("⚠ 白名单为空 = 谁都不回。要放行请加 --allow-users/--allow-groups，"
              "或显式写 *")

    api_token = args.api_token
    if not api_token:
        token_file = data_dir / "api-token.txt"
        if token_file.exists():
            api_token = token_file.read_text(encoding="utf-8").strip()
    client = OneBotClient(base_url=args.base_url, token=api_token)
    try:
        info = client.login_info()
        print(f"已连上桥：{info}")
    except RuntimeError as exc:
        print(f"⚠ 连不上桥：{exc}")
        print("  仍然启动上报接收器；装好 NapCat 后它就能工作。")

    gate = None
    if args.group_gate != "off":
        from integrations.deepseek import make_caller

        gate = Gate(mode=args.group_gate, call=make_caller(),
                    bot_name=args.gate_name,
                    min_confidence=args.group_gate_min_confidence,
                    history_path=data_dir / "gate-history.json")
        print(f"群聊门控：{args.group_gate}（@{args.gate_name} 直接回；"
              f"阈值 {args.group_gate_min_confidence:g}）")
        print(f"群聊上下文：载入 {len(gate.history)} 条"
              f"（{data_dir / 'gate-history.json'}）")
    else:
        print("群聊门控：关（群消息都回）")

    ticker = None
    if args.initiative != "off" and args.group_gate != "off":
        groups = [f"group-{g}" for g in allow.groups] if hasattr(
            allow, "groups") else []
        from eel.onebot import Incoming

        chat_cache: dict[str, Any] = {}

        def _fake_incoming(peer: str):
            """主动开口没有真实消息，但下游要的是 Incoming。

            之前用 type("Inc", ...) 造了个只有 scope/peer_id 的假对象，
            结果 say() 里读 .text 直接 AttributeError（实测：
            "生成失败：'Inc' object has no attribute 'text'"）。
            """
            return Incoming(scope="group", peer_id=int(peer.split("-", 1)[1]),
                            user_id=0, text="", message_id="")

        def chat_for(peer: str):
            if peer not in chat_cache:
                chat_cache[peer] = session_factory(_fake_incoming(peer))
            return chat_cache[peer]

        ticker = Ticker(
            config=InitiativeConfig(probability=args.initiative_prob,
                                    min_idle_s=args.initiative_idle,
                                    cooldown_s=args.initiative_cooldown),
            state_path=data_dir / "initiative.json",
            chat_for=chat_for,
            send=lambda peer, text: client.send(_fake_incoming(peer), text),
            context_for=lambda peer: gate.history if gate else [],
            memory_for=(lambda peer: [m.value for m in memory.active(peer)]
                        if memory else []),
            groups=groups, behaviour=behaviour,
            on_spoke=(lambda text: __import__("eel.selflog", fromlist=["record"]).record(
                memory, "initiated", text) if memory is not None else None),
            dry_run=args.initiative == "dry")
        print(f"主动开口：{args.initiative}（p={args.initiative_prob}，"
              f"空闲 {args.initiative_idle}s，冷却 {args.initiative_cooldown}s，"
              f"群 {groups}）")

    if ticker is not None:
        ticker.start()
        print(f"主动开口：已启动调度（每 {args.initiative_interval}s 检查一次）")

    explorer = None
    if args.explore == "on":
        import tempfile as _tempfile
        import threading as _threading

        def _explore_ask(prompt: str) -> str:
            """开一个独立会话去研究，不占用聊天会话。"""
            cwd = _tempfile.mkdtemp(prefix="explore-")
            sid = server.new_session(cwd)
            result = server.prompt(sid, prompt, timeout=args.explore_timeout)
            return result.text or ""

        review_db = None
        if args.review == "on":
            from eel import db as _db

            review_db = _db.connect(data_dir / "memory.db")
            review_mod.ensure_schema(review_db)

        def review_db_touch(conn, memory_id: str) -> None:
            from eel.decay import touch

            try:
                touch(conn, memory_id)
            except Exception:
                pass

        explorer = Explorer(
            ask=_explore_ask, memory=memory, lore=lore, scope="self",
            budget=Budget(max_per_hour=args.explore_per_hour),
            min_idle_s=args.explore_idle,
            idle_since=lambda: getattr(bot, "last_activity", 0.0),
            review_conn=(review_db if args.review == "on" else None),
            can_learn=(lambda: behaviour.can_study()
                       if behaviour is not None else True),
            on_learned=(lambda result: behaviour.on_study()
                        if behaviour is not None else None))

        def _explore_loop() -> None:
            import time as _time

            while True:
                _time.sleep(args.explore_interval)
                try:
                    # 先看是不是"睡过一觉"：睡醒要巩固（重写自画像）
                    if behaviour is not None:
                        slept = sleep(behaviour, SleepConfig())
                        if slept.slept:
                            print(f"[睡眠] {slept.reason} → 恢复并巩固",
                                  flush=True)
                            try:
                                memories = []
                                for path in sorted(
                                        (data_dir / "memory").glob("*.jsonl")):
                                    import json as _json

                                    for line in path.read_text(
                                            encoding="utf-8").splitlines():
                                        if line.strip():
                                            memories.append(
                                                _json.loads(line))
                                from eel.selfstory import build_material
                                from eel.lorebook import Lorebook as _Lore

                                lore_obj = _Lore(
                                    data_dir / "lore" / "global.jsonl")
                                story = story_update(
                                    story_store, memories,
                                    [e.to_dict() for e in lore_obj.all()],
                                    make_caller(), reason="睡醒巩固")
                                print(f"[睡眠] 自画像更新到 v{story.version}",
                                      flush=True)
                            except Exception as exc:
                                print(f"[睡眠] 巩固失败：{exc}", flush=True)

                    if embedder is not None and review_db is not None:
                        try:
                            from eel.embed import ensure_vectors

                            added = ensure_vectors(review_db, embedder)
                            if added:
                                print(f"[向量] 补齐 {added} 条", flush=True)
                        except Exception as exc:
                            print(f"[向量] 补漏失败：{exc}", flush=True)

                    if args.review == "on" and review_db is not None:
                        try:
                            picked = review_mod.pick_for_real(
                                review_db, limit=1)
                            for item in picked:
                                outcome = review_mod.retrieval_review(
                                    review_db, item.memory_id)
                                state = ("找得回" if outcome.get("found")
                                         else "找不回")
                                print(f"[复习] 检索 {outcome.get('key')} → "
                                      f"{state}", flush=True)
                            items = review_mod.due(review_db, limit=3)
                            for item in items:
                                review_mod.review(review_db, item.memory_id,
                                                  True)
                                review_db_touch(review_db, item.memory_id)
                            if items:
                                print(f"[复习] 回访 {len(items)} 条",
                                      flush=True)
                        except Exception as exc:
                            print(f"[复习] 异常：{exc}", flush=True)

                    if not explorer.idle_enough():
                        continue
                    gaps = load_gaps("runs/gaps.jsonl", limit=10)
                    gaps += story_store.load().known_gaps
                    memories = []
                    for path in sorted((data_dir / "memory").glob("*.jsonl")):
                        for line in path.read_text(
                                encoding="utf-8").splitlines():
                            if line.strip():
                                import json as _json

                                try:
                                    row = _json.loads(line)
                                except Exception:
                                    continue
                                # 被覆盖的记录不该再当缺口/上下文
                                if not row.get("superseded_by"):
                                    memories.append(row)
                    topics = pick_topics(gaps, memories, limit=1,
                                         exclude=load_history())
                    if not topics:
                        continue
                    topic = topics[0]
                    if topic.route == "memory":
                        # 记忆类缺口：问海马体，不上网（网页上没有答案）
                        scopes = [path.stem for path in
                                  sorted((data_dir / "memory").glob("*.jsonl"))]
                        hits = []
                        if memory is not None:
                            for scope_name in scopes:
                                try:
                                    hits += memory.search(scope_name,
                                                          topic.text, k=2)
                                except Exception:
                                    continue
                        if hits:
                            save_history(topic.text)
                            from eel.selflog import record as log_self
                            from eel.selfstory import reinforce

                            print(f"[探索] 记忆类缺口直接命中："
                                  f"{topic.text[:40]}", flush=True)
                            if memory is not None:
                                log_self(memory, "explored",
                                         f"{topic.text[:40]} → 从记忆找回")
                            story = story_store.load()
                            reinforce(story, learned=[],
                                      resolved=[topic.text],
                                      topic=topic.text)
                            story_store.save(story, reason="记忆类缺口已找回")
                        else:
                            save_history(topic.text)
                            print(f"[探索] 记忆类缺口没找到，跳过上网："
                                  f"{topic.text[:40]}", flush=True)
                        continue
                    result = explorer.explore(topic,
                                              raw_dir="runs/explore-raw")
                    save_history(topics[0].text)
                    if result.learned or result.gaps_left:
                        from eel.selflog import record as log_self
                        from eel.selfstory import reinforce

                        if memory is not None:
                            log_self(memory, "explored",
                                     f"{topics[0].text[:40]} → 学到 "
                                     f"{result.learned} 条")
                        story = story_store.load()
                        learned = [f["key"] for f in result.findings]
                        reinforce(story,
                                  learned=learned,
                                  resolved=[topics[0].text]
                                  if result.learned else [],
                                  topic=topics[0].text)
                        story_store.save(story, reason="探索后回流")
                except Exception as exc:
                    print(f"[探索] 循环异常：{exc}", flush=True)

        _threading.Thread(target=_explore_loop, daemon=True,
                          name="eel-explore").start()
        print(f"自主探索：开（每 {args.explore_interval}s 检查，"
              f"空闲 {args.explore_idle}s 才动，每小时最多 "
              f"{args.explore_per_hour} 次）")

    if getattr(args, "keep_awake", "off") == "on":
        from eel.keepawake import KeepAwake

        KeepAwake().start()

    speech = None
    if args.voice == "on":
        from eel.voice import Speech
        speech = Speech(tts_voice=args.tts_voice,
                        sapi_voice=args.sapi_voice,
                        tts_engine=args.tts_engine,
                        rvc_url=args.rvc_url,
                        rvc_pitch=args.rvc_pitch,
                        rvc_index_rate=args.rvc_index_rate,
                        rvc_f0_method=args.rvc_f0,
                        rvc_protect=args.rvc_protect)
        print("语音：开（入站转写"
              + (" + 语音回复（纯语音自动，文字消息 Agent 可用 [[语音]] 选择）"
                 if args.voice_reply == "on" else "；只转写不回语音")
              + f"；TTS {args.tts_engine} / {args.tts_voice}）", flush=True)
        if not speech.model_available:
            print(f"⚠ 找不到 ASR 模型：{speech.model_dir}"
                  "（可运行 python scripts/fetch_voice.py --model 下载）",
                  flush=True)
    else:
        print("语音：关", flush=True)

    wal = InboxWAL(data_dir / "inbox-wal.jsonl")
    bot = Bot(client, session_factory, allowlist=allow, gate=gate,
              gate_log=(data_dir / "group-decisions.jsonl"
                        if args.group_gate != "off" else None),
              ticker=ticker,
              speech=speech,
              voice_reply=(args.voice_reply == "on"),
              wal=wal,
              notify_denied=args.notify_denied,
              send_mode="never" if args.dry_run else args.send,
              media_dir=data_dir / "media",
              vision_config=VisionConfig.from_env())
    _vision = bot.vision_config
    print("视觉端点：" + (
        f"{_vision.model} @ {_vision.base_url}"
        if getattr(_vision, "ready", False) else "未配置（图片只给路径）"))
    print(f"发送策略：{bot.send_mode}"
          + ("（桥不发；NapCat quick-reply 会发 HTTP 响应里的 reply）" if bot.send_mode == "never" else ""))
    if args.dry_run:
        bot.client.send = lambda inc, text: {"dry": True, "would_send": text[:20]}
        print("⚠ dry-run：只处理不发送——用于确认第二条回复是谁发的")
    print(f"数据目录：{data_dir}")

    mic_listener = None
    mic_gate = None
    if args.mic == "on":
        if speech is None:
            print("麦克风：--voice off 时无法启用（需要本地 ASR/TTS）", flush=True)
        else:
            from eel.mic import MicListener
            from eel.qqtext import is_no_reply

            owner = 2651208410

            if args.mic_gate == "semantic" and not args.offline:
                try:
                    from integrations.deepseek import make_caller

                    mic_gate = Gate(
                        mode="semantic",
                        call=make_caller(timeout=8, retries=0),
                        bot_name=args.gate_name,
                        prompt=MIC_PROMPT,
                        context_lines=6,
                        history_path=data_dir / "mic-gate-history.json")
                    print(f"麦克风门禁：semantic（载入 "
                          f"{len(mic_gate.history)} 条，"
                          f"{data_dir / 'mic-gate-history.json'}）",
                          flush=True)
                except Exception as exc:
                    print(f"麦克风门禁不可用：{type(exc).__name__}: {exc}",
                          flush=True)
            else:
                print(f"麦克风门禁：{args.mic_gate}"
                      + ("（offline 跳过）" if args.offline else ""),
                      flush=True)

            def _mic_incoming(text: str):
                from eel.onebot import Incoming

                return Incoming(
                    scope="private", peer_id=owner, user_id=owner,
                    text=text, sender_name="主人", self_id=242649208,
                    voice_only=True, local_mic=True,
                    segments=[{"type": "text", "data": {
                        "text": f"[语音转写（自动，可能不准）] {text}"}}])

            def _mic_admit(text: str) -> bool:
                if mic_gate is None:
                    return True
                decision = mic_gate.decide(_mic_incoming(text))
                print(f"[麦克风] 门禁："
                      f"{'回' if decision.respond else '不回'}"
                      f"（{decision.trigger} {decision.reason}）"
                      f" conf={decision.confidence:.2f}", flush=True)
                # 转写无论回不回都记入上下文；不接时只留这一句，
                # 下一句门禁仍知道房间刚说过什么。
                mic_gate.remember(f"房间：{text}")
                return decision.respond

            def _mic_respond(text: str) -> str:
                incoming = _mic_incoming(text)
                chat = session_factory(incoming)
                out = chat.say(incoming)
                reply = out["reply"] if isinstance(out, dict) else str(out)
                if (mic_gate is not None and reply
                        and not is_no_reply(reply)):
                    mic_gate.remember(
                        f"{args.gate_name}：{str(reply)[:200]}")
                song = song_for_request(text)
                if song is not None:
                    return SongReply(text=str(reply or ""), song=song)
                return reply

            mic_listener = MicListener(
                speech=speech, respond=_mic_respond,
                device_hint=args.mic_device, wake=args.mic_wake,
                out_dir=data_dir / "media", log=print,
                admit=_mic_admit)
            mic_listener.start()
            print(f"麦克风：开（设备 {args.mic_device!r}，"
                  f"wake={args.mic_wake or '无'}）", flush=True)
    else:
        print("麦克风：关", flush=True)

    # NapCat→Agent 的容灾恢复：重启后先把上次没处理完的消息重放
    _pending = wal.pending()
    if _pending:
        print(f"[WAL] 重启恢复：{len(_pending)} 条未落盘消息", flush=True)
        for _item in _pending:
            _event = _item.get("event")
            if not isinstance(_event, dict):
                wal.ack(str(_item.get("id")))
                continue
            try:
                _res = bot.handle(_event, replay=True)
                print(f"[WAL] 重放 {_item.get('id')} → "
                      f"ok={_res.get('ok')} skipped={_res.get('skipped', '-')}",
                      flush=True)
            except Exception as _exc:
                bot.errors.append(f"WAL 重放失败：{_exc}")
                print(f"[WAL] 重放失败 {_item.get('id')}："
                      f"{type(_exc).__name__}: {_exc}", flush=True)
    else:
        print("[WAL] 无未落盘消息", flush=True)

    # 退出时把内存里的状态落盘：上下文写穿已经在 Gate 里，这里兜底
    import atexit
    import signal as _signal

    def _flush_state() -> None:
        try:
            if mic_listener is not None:
                mic_listener.stop()
            if gate is not None:
                gate.save()
            if behaviour is not None:
                behaviour._save()
        except Exception as exc:
            print(f"[退出] 落盘异常：{exc}", flush=True)
        # 让 DSH 把 ACP 会话刷到磁盘再退出（上下文不只是 gate.history）
        try:
            _server = getattr(sessions, "server", None)
            if _server is not None:
                _server.close()
                print("[退出] ACP 会话已关闭", flush=True)
        except Exception as exc:
            print(f"[退出] 关闭 ACP 会话异常：{exc}", flush=True)

    atexit.register(_flush_state)
    for _sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        _sig = getattr(_signal, _sig_name, None)
        if _sig is None:
            continue

        def _handler(signum, frame, _name=_sig_name):
            print(f"[退出] 收到 {_name}，上下文落盘…", flush=True)
            _flush_state()
            raise SystemExit(0)

        try:
            _signal.signal(_sig, _handler)
        except (ValueError, OSError):
            pass

    try:
        serve_http(bot, host=args.host, port=args.port)
    except KeyboardInterrupt:
        _flush_state()
        print(f"\n退出。统计：{bot.stats()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
