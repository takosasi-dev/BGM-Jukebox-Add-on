# -*- coding: utf-8 -*-
"""プロジェクトの姿を控えて、前回との差分を出す（変更履歴）。

**バックアップとは別物。** `db.backup()` は SQLite のファイルまるごとの控えで、
「壊したときに戻す」ためのもの。こちらは**何が変わったかを読む**ためのもので、
曲ごとの値だけを JSON で持つ（DB の実体は持たない）。

**なぜ要るか。** 50 曲を数日かけて詰めていくと、
「昨日いじったのはどの曲だったか」「この曲の EQ はいつ変えたか」が
すぐ分からなくなる。バックアップから復元して見比べるのは重すぎるし、
戻してしまうと今の状態が失われる。

**控えるのは生成のたび**（そこが自然な区切り）と、明示的に押したとき。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import paths
from . import tags as tags_module
from .models import Addon

#: 残す世代の数。1 世代あたり 50 曲で数十 KB なので、多めに持っても軽い。
KEEP = 30

#: ファイル名の日時（マイクロ秒まで入れる。同じ秒に 2 つ取ると
#: 名前が衝突して上書きされる ― `db.backup` で実際に踏んだ）。
STAMP_FORMAT = "%Y%m%d-%H%M%S-%f"


def snapshots_dir() -> Path:
    return paths.data_dir() / "snapshots"


def _song_state(song) -> dict:
    """比べたい値だけを取り出す。**ここに無いものは差分に出ない。**"""
    return {
        "name": song.display_name,
        "source": str(song.source_file_path),
        "loop": bool(song.loop),
        "volume": round(float(song.volume), 4),
        "start": round(float(song.edit_start or 0.0), 3),
        "end": None if song.edit_end is None else round(float(song.edit_end), 3),
        "fade_in": round(float(song.fade_in or 0.0), 3),
        "fade_out": round(float(song.fade_out or 0.0), 3),
        "cuts": [[round(float(a), 3), round(float(b), 3)] for a, b in (song.cuts or ())],
        "eq": song.equalizer.to_json() if song.equalizer is not None else "",
        "fx": song.effects.to_json() if song.effects is not None else "",
        "tags": list(song.tags or ()),
    }


def capture(addon: Addon, label: str = "") -> dict:
    """今のプロジェクトの姿を辞書にする（保存はしない）。"""
    songs = {}
    for category in addon.categories:
        for song in category.songs:
            songs[str(song.id)] = {**_song_state(song), "category": category.name}
    return {
        "addon_id": addon.id,
        "addon_name": addon.name,
        "label": label,
        "taken_at": datetime.now().isoformat(timespec="seconds"),
        "audio": {
            "normalize_loudness": bool(addon.normalize_loudness),
            "mono": bool(addon.mono),
            "quality": addon.audio_quality,
            "trim_silence": bool(addon.trim_silence),
            "volume_step": addon.volume_step,
        },
        "songs": songs,
    }


def save(addon: Addon, label: str = "") -> Optional[Path]:
    """今の姿を控える。**失敗しても呼び出し側を止めない**（控えは主目的ではない）。"""
    payload = capture(addon, label)
    try:
        folder = snapshots_dir() / str(addon.id)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime(STAMP_FORMAT)
        path = folder / f"{stamp}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        return None
    prune(addon.id)
    return path


def listing(addon_id: int) -> List[Tuple[Path, dict]]:
    """控えの一覧（新しい順）。読めないものは黙って飛ばす。"""
    folder = snapshots_dir() / str(addon_id)
    if not folder.is_dir():
        return []
    entries = []
    for path in sorted(folder.glob("*.json"), reverse=True):
        try:
            entries.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return entries


def prune(addon_id: int, keep: int = KEEP) -> int:
    """古い控えを落とす。落とした数を返す。"""
    folder = snapshots_dir() / str(addon_id)
    if not folder.is_dir():
        return 0
    files = sorted(folder.glob("*.json"), reverse=True)
    removed = 0
    for path in files[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:  # pragma: no cover - 掴まれている場合
            continue
    return removed


#: 差分に出す項目の見出し。**値そのものではなく「何が変わったか」を日本語で出す。**
_FIELD_LABELS = {
    "name": "曲名",
    "source": "元ファイル",
    "loop": "ループ",
    "volume": "音量",
    "start": "開始位置",
    "end": "終了位置",
    "fade_in": "フェードイン",
    "fade_out": "フェードアウト",
    "cuts": "カット",
    "eq": "イコライザ",
    "fx": "エフェクト",
    "tags": "タグ",
    "category": "カテゴリ",
}


@dataclass
class SongChange:
    song_id: str
    name: str
    #: 変わった項目のラベル（「イコライザ」「開始位置」…）。
    fields: Tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        return " / ".join(self.fields)


@dataclass
class Diff:
    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    changed: List[SongChange] = field(default_factory=list)
    #: プロジェクト全体の設定の変化（ラベルの一覧）。
    project_fields: List[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.removed or self.changed or self.project_fields)

    @property
    def total(self) -> int:
        return len(self.added) + len(self.removed) + len(self.changed) + len(self.project_fields)


_AUDIO_LABELS = {
    "normalize_loudness": "音量をそろえる",
    "mono": "モノラルにする",
    "quality": "音質",
    "trim_silence": "前後の無音を切る",
    "volume_step": "音量の刻み",
}


def compare(before: dict, after: dict) -> Diff:
    """2 つの控えを比べる。**曲は id で突き合わせる**（名前は変わりうるため）。"""
    diff = Diff()
    old_songs = (before or {}).get("songs") or {}
    new_songs = (after or {}).get("songs") or {}

    for song_id, state in new_songs.items():
        if song_id not in old_songs:
            diff.added.append(state.get("name", song_id))
            continue
        previous = old_songs[song_id]
        fields = [
            _FIELD_LABELS.get(key, key)
            for key in _FIELD_LABELS
            if key in state and previous.get(key) != state.get(key)
        ]
        if fields:
            diff.changed.append(
                SongChange(song_id=song_id, name=state.get("name", song_id), fields=tuple(fields))
            )

    for song_id, state in old_songs.items():
        if song_id not in new_songs:
            diff.removed.append(state.get("name", song_id))

    old_audio = (before or {}).get("audio") or {}
    new_audio = (after or {}).get("audio") or {}
    for key, label in _AUDIO_LABELS.items():
        if old_audio.get(key) != new_audio.get(key):
            diff.project_fields.append(label)

    diff.added.sort()
    diff.removed.sort()
    diff.changed.sort(key=lambda change: change.name)
    return diff


def diff_against_latest(addon: Addon) -> Optional[Diff]:
    """今の姿と、一番新しい控えの差。控えが 1 つも無ければ None。"""
    entries = listing(addon.id)
    if not entries:
        return None
    return compare(entries[0][1], capture(addon))
