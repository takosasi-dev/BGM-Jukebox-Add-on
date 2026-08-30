# -*- coding: utf-8 -*-
"""元ファイルの引っ越しに追いつく（一括の付け替え）。

**なぜ要るか。** 曲を追加すると元ファイルの絶対パスが DB に入る。素材を入れた
フォルダを移動・改名すると、50 曲ぶんが一斉に「元ファイルが見つかりません」に
なる。今まではその状態を**見つけることはできた**（生成前の点検で出る）が、
**直す手段が 1 曲ずつの選び直ししか無かった**。50 回選び直すのは現実的ではない。

**やり方は「探すフォルダを 1 つ選ばせて、ファイル名で突き合わせる」。**
古いパスと新しいパスの共通部分を推測して置換する方法も考えたが、
フォルダ名を変えた場合や階層を組み替えた場合に当たらない。名前での突き合わせなら
どう動かしていても見つかる。

**同じ名前が複数あったら、古いパスと後ろから見て一致する部分が長いほうを採る。**
`BGM/戦闘/theme.mp3` を探していて `新BGM/戦闘/theme.mp3` と
`新BGM/街/theme.mp3` が候補なら前者。これで当たらない場合もあるので、
どれを選んだかは必ず一覧に出して、適用の前に見せる。

**保管済み .ogg は触らない。** ここで直すのは「元ファイルがどこにあるか」だけ。
音そのものは `audio/` の保管ファイルにあり、そちらは無事なままなので、
付け替えに失敗しても音が失われることはない。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import audio
from .models import Addon, Song

#: 探しに行く拡張子。曲の追加で受け付けているものと同じ。
SOURCE_SUFFIXES = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".wma")

#: 走査するファイル数の上限。素材フォルダのつもりで C:\ を選ばれても帰ってこられるように。
MAX_SCAN_FILES = 200_000


@dataclass(frozen=True)
class Match:
    """1 曲ぶんの付け替え候補。"""

    song_id: int
    display_name: str
    old_path: str
    #: 見つかった新しい場所。見つからなければ None。
    new_path: Optional[Path] = None
    #: 記録してあるサイズと一致したか（一致すれば同じファイルとみなせる）。
    same_size: bool = False
    #: 同じ名前が複数あったか（選んだ根拠が弱いことを画面に出すため）。
    ambiguous: bool = False

    @property
    def found(self) -> bool:
        return self.new_path is not None


@dataclass
class RelinkReport:
    relinked: int = 0
    #: 長さが変わっていた曲（区間を詰め直した／詰め直せなかった）。
    changed: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)


def missing_songs(addon: Addon) -> List[Song]:
    """元ファイルが見つからない曲。並びは画面と同じ（カテゴリ順・曲順）。"""
    missing = []
    for category in addon.categories:
        for song in category.songs:
            path = (song.source_file_path or "").strip()
            if not path or not Path(path).is_file():
                missing.append(song)
    return missing


def scan_folder(folder: Path) -> Dict[str, List[Path]]:
    """フォルダの中の音声ファイルを「小文字の名前 → パスの一覧」で集める。"""
    found: Dict[str, List[Path]] = {}
    count = 0
    for path in folder.rglob("*"):
        if count >= MAX_SCAN_FILES:
            break
        try:
            if not path.is_file():
                continue
        except OSError:  # pragma: no cover - アクセスできない項目
            continue
        if path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        count += 1
        found.setdefault(path.name.lower(), []).append(path)
    return found


def _tail_score(old: Path, candidate: Path) -> int:
    """後ろから何段まで同じか。多いほど「同じ場所にあった」らしい。"""
    old_parts = [part.lower() for part in old.parts]
    new_parts = [part.lower() for part in candidate.parts]
    score = 0
    for left, right in zip(reversed(old_parts), reversed(new_parts)):
        if left != right:
            break
        score += 1
    return score


def plan(addon: Addon, folder: Path) -> List[Match]:
    """付け替えの案を作る。**まだ何も書き換えない。**

    見つからなかった曲も `found = False` の `Match` として返す。
    「何件が直せて何件が直せないか」を適用の前に見せるため。
    """
    index = scan_folder(Path(folder))
    matches: List[Match] = []
    for song in missing_songs(addon):
        old = Path(song.source_file_path or song.display_name)
        candidates = index.get(old.name.lower(), [])
        if not candidates:
            matches.append(
                Match(song.id, song.display_name, str(old), None, False, False)
            )
            continue
        # 後ろから一致する段が多い順。同点なら浅い場所（元の階層に近い）を採る。
        best = sorted(
            candidates, key=lambda p: (-_tail_score(old, p), len(p.parts))
        )[0]
        same_size = False
        if song.source_size is not None:
            try:
                same_size = best.stat().st_size == int(song.source_size)
            except OSError:  # pragma: no cover
                same_size = False
        matches.append(
            Match(
                song.id,
                song.display_name,
                str(old),
                best,
                same_size,
                len(candidates) > 1,
            )
        )
    return matches


def apply(db, matches, progress=None) -> RelinkReport:
    """案のうち見つかったものを DB に書く。

    **サイズが記録と同じなら長さを測り直さない。** 引っ越しただけなら中身は
    同じで、50 曲ぶん ffprobe を呼ぶだけ待たされることになる。サイズが違えば
    差し替えられている可能性があるので、そのときだけ測る。

    長さが縮んで区間がはみ出す場合は、区間のほうを詰める。放っておくと
    次に音源エディタで保存しようとしたときに弾かれて直せなくなる。
    """
    report = RelinkReport()
    for match in matches:
        if not match.found:
            continue
        if progress is not None:
            progress(match.display_name)
        song = db.get_song(match.song_id)
        duration = float(song.duration_seconds or 0.0)
        try:
            stat = match.new_path.stat()
        except OSError as err:
            report.failed.append(f"「{match.display_name}」: {err}")
            continue

        if not match.same_size or duration <= 0:
            try:
                duration = audio.probe_duration(match.new_path)
            except (audio.AudioError, OSError) as err:
                report.failed.append(f"「{match.display_name}」: 長さを測れません（{err}）")
                continue

        db.set_song_source(
            match.song_id,
            str(match.new_path),
            duration,
            source_mtime=stat.st_mtime,
            source_size=stat.st_size,
        )
        report.relinked += 1

        # 区間が新しい長さをはみ出していたら詰める。
        end = song.edit_end
        start = float(song.edit_start or 0.0)
        if (end is not None and end > duration + 0.05) or start >= duration:
            new_start = min(start, max(0.0, duration - 0.1))
            new_end = None if end is None else min(float(end), duration)
            try:
                db.set_song_edit(
                    match.song_id,
                    edit_start=new_start,
                    edit_end=new_end,
                    fade_in=float(song.fade_in or 0.0),
                    fade_out=float(song.fade_out or 0.0),
                    cuts=list(song.cuts or ()),
                )
                report.changed.append(
                    f"「{match.display_name}」: 長さが変わったので区間を詰めました"
                )
            except ValueError as err:
                report.changed.append(f"「{match.display_name}」: 区間を直せません（{err}）")
    return report
