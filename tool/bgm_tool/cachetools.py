# -*- coding: utf-8 -*-
"""キャッシュの中身を数える・空にする。

**「消していいもの」と「消してはいけないもの」を型で分けてある。** 設定画面から
ボタン 1 つで消せるようにする以上、押した人が中身を知らない前提で作る必要がある。

* `rebuildable = True`  … 消しても作り直されるだけ（波形の絵・再生用の切り出し）
* `rebuildable = False` … 消すと**作り直しに時間がかかる**（加工済み .ogg）か、
  **元を失っていたら取り返せない**（保管ファイル）。ここからは消させない

保管ファイル（`audio/`）は数えるだけで消せないようにしてある。元ファイルを失った
ときの最後の砦で、キャッシュを空にするつもりで音源そのものを失うのは割に合わない
（消したいときはメイン画面の「使っていない音声を整理」が一覧を見せて確認を取る）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

from . import paths


@dataclass(frozen=True)
class CacheEntry:
    """キャッシュ 1 か所ぶん。"""

    key: str
    label: str
    path: Path
    files: int
    size: int
    #: 消しても作り直されるか。False のものはここから消させない。
    rebuildable: bool
    hint: str


def _measure(directory: Path) -> Tuple[int, int]:
    """ファイル数と合計サイズ。無ければ (0, 0)。"""
    files = 0
    size = 0
    try:
        for path in directory.rglob("*"):
            try:
                if path.is_file():
                    files += 1
                    size += path.stat().st_size
            except OSError:  # pragma: no cover - 途中で消えた場合
                continue
    except OSError:  # pragma: no cover - フォルダが無い
        pass
    return files, size


def _projects_subdir(name: str) -> Tuple[int, int]:
    """全プロジェクトの `audio/` または `build/` を合計する。"""
    files = 0
    size = 0
    root = paths.projects_dir()
    try:
        children = list(root.iterdir())
    except OSError:
        return (0, 0)
    for project in children:
        if not project.is_dir():
            continue
        count, total = _measure(project / name)
        files += count
        size += total
    return files, size


def survey() -> List[CacheEntry]:
    """今ある使い捨てデータの一覧。並びは「消しやすい順」。"""
    entries: List[CacheEntry] = []

    files, size = _measure(paths.wavecache_dir())
    entries.append(
        CacheEntry(
            "wavecache", "波形の画像", paths.wavecache_dir(), files, size, True,
            "エディタで描いた波形の絵。消しても次に開いたときに描き直します。",
        )
    )

    files, size = _measure(paths.editor_temp_dir())
    entries.append(
        CacheEntry(
            "editor", "再生用の切り出し", paths.editor_temp_dir(), files, size, True,
            "試し聴きのために切り出した WAV。消しても鳴らすときに作り直します。",
        )
    )

    files, size = _measure(paths.preview_dir())
    entries.append(
        CacheEntry(
            "preview", "試聴用の音声", paths.preview_dir(), files, size, True,
            "一覧の「試聴」で作った .ogg。消しても作り直します。",
        )
    )

    files, size = _projects_subdir("build")
    entries.append(
        CacheEntry(
            "build", "加工済みの音声", paths.projects_dir(), files, size, True,
            "パックへ入れるのと同じ .ogg。消すと**次の生成で全曲を作り直す**ので、"
            "容量に困っていなければ残しておくほうが速いです。",
        )
    )

    files, size = _projects_subdir("audio")
    entries.append(
        CacheEntry(
            "audio", "保管している音声", paths.projects_dir(), files, size, False,
            "取り込んだ音そのもの。**元ファイルを失ったときの最後の砦**なので、"
            "ここからは消せません（メイン画面の「使っていない音声を整理」から）。",
        )
    )
    return entries


def clear(key: str) -> Tuple[int, int]:
    """1 か所を空にする。`(消したファイル数, 空けたバイト数)` を返す。

    **フォルダそのものは消さない。** 次に使うときに作り直せばよいだけだが、
    消す範囲を広げるほど事故の幅が広がる（`sweep` が `projects/` より上へ
    遡らないのと同じ考え方）。

    掴まれていて消せないファイルは飛ばす。再生中の WAV は装置が握っているので
    普通に起きる。
    """
    entries = {entry.key: entry for entry in survey()}
    entry = entries.get(key)
    if entry is None:
        raise KeyError(f"知らないキャッシュです: {key}")
    if not entry.rebuildable:
        raise ValueError(f"「{entry.label}」はここからは消せません。")

    if key in ("build",):
        targets = _project_dirs("build")
    else:
        targets = [entry.path]

    removed = 0
    freed = 0
    for directory in targets:
        try:
            paths_in = list(directory.rglob("*"))
        except OSError:
            continue
        for path in sorted(paths_in, key=lambda p: len(p.parts), reverse=True):
            try:
                if not path.is_file():
                    continue
                size = path.stat().st_size
                path.unlink()
            except OSError:
                continue
            removed += 1
            freed += size
    return (removed, freed)


def _project_dirs(name: str) -> List[Path]:
    root = paths.projects_dir()
    try:
        return [project / name for project in root.iterdir() if project.is_dir()]
    except OSError:
        return []
