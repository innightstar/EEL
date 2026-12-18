"""预置唱歌能力：识别点歌请求，返回已合成的沃雅妮莎歌曲。

歌曲是离线用 SXSEditor（SoulX-Singer）+ RVC 预生成的 WAV，
放在 `assets/songs/`；运行时不现场跑几十秒的 SVS。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SONG_DIR = ROOT / "assets" / "songs"
SONGS: dict[str, Path] = {
    "小星星": SONG_DIR / "xiaoxingxing.wav",
}
DEFAULT_SONG = "小星星"
SONG_NAMES = "、".join(SONGS)

_REQUEST_RE = re.compile(
    r"(?:唱\s*(?:一?首|个|段|句|几句|两句)"
    r"|来\s*(?:一?首|个|段)"
    r"|点歌"
    r"|给我唱"
    r"|想听.{0,10}歌"
    r"|唱.{0,2}歌.{0,6}(?:给我听|来听|听一下|听听)"
    r"|(?:放|播)\s*(?:一?首|个)?歌"
    r"|首歌.{0,5}(?:来听|听听|听一下|听一听))"
)
_ABILITY_RE = re.compile(
    r"(?:你会|会不会|能不能|能|会|可以).{0,4}唱"
    r"|唱得.{0,4}(?:怎么样|如何|好不好)"
    r"|你唱"
)


@dataclass(frozen=True)
class SongReply:
    text: str
    song: Path


def request_name(text: str) -> str | None:
    """识别明确点歌/唱歌请求；只是问「你会唱歌吗」返回 None。"""
    t = str(text or "").strip()
    if not t:
        return None
    if not re.search(r"(?:唱|点歌|首歌|放歌|听歌|来\s*一?首)", t):
        return None
    is_request = bool(_REQUEST_RE.search(t))
    if _ABILITY_RE.search(t) and not is_request:
        return None
    for name in SONGS:
        if name in t and ("唱" in t or "来" in t or "点" in t):
            return name
    if is_request:
        return DEFAULT_SONG
    return None


def song_for_request(text: str) -> Path | None:
    name = request_name(text)
    if not name:
        return None
    path = SONGS.get(name)
    return path if path is not None and path.is_file() else None
