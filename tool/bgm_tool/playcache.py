# -*- coding: utf-8 -*-
"""再生用に切り出した WAV のキャッシュ。

**なぜ要るか。** 音源エディタは曲を丸ごと鳴らさず、30 秒の窓に切り出して繋いでいる
（`ui/waveform_editor.py` の `PLAY_WINDOW_SECONDS`）。1 窓の切り出しは実測 157ms。
1 回なら気にならないが、実際の使い方では**同じ窓を何度も切り直していた**:

* `F2` の A/B（素の音 ⇄ パックに入る音）… 押すたびに両方向とも切り直し
* 止めて聴き直す … 同じ場所をもう一度
* 「▶ 開始位置から」を繰り返す … 頭出しのたびに

以前は 2 つのファイル名を交互に使い回すだけだったので、**戻ってきたときには
もう上書きされていた**。名前を中身から決めれば、戻ってきたぶんはそのまま使える。

**名前は中身から決める。** 素材・位置・長さ・掛けるフィルタ・サンプルレートの
ハッシュ。だから「同じ音が要るなら同じファイル」で、上書きの心配がない
（鳴らしている最中のファイルを上書きできない、という制約もこれで消える）。

**合計サイズで切る。** 30 秒の窓は 44100Hz モノラル 16bit で約 2.6MB あり、
枚数で切ると上限の意味が読めない。掴まれていて消せないファイルは飛ばす
（鳴らしている最中の WAV は装置が握っているので、普通に起きる）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import List, Optional, Tuple

from . import paths, preferences

#: 1 バイトも消さずに残す下限。上限を極端に小さくされても、
#: いま鳴らしている窓と次の窓まで消してしまわないように。
MIN_KEEP = 2


def _key(source: Path, begin: float, length: float, filter_chain: str, rate: int) -> str:
    """中身から決まる名前。

    **素材の更新時刻とサイズも混ぜる。** 同じパスのまま中身が差し替わることが
    あり（取り込み直し・再生成）、パスだけを鍵にすると古い音を鳴らし続ける
    （波形のキャッシュと同じ話）。
    """
    try:
        stat = source.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = (0, 0)
    payload = json.dumps(
        [str(source), stamp[0], stamp[1], round(begin, 4), round(length, 4),
         filter_chain, int(rate)],
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def path_for(
    source: Path, begin: float, length: float, filter_chain: str, rate: int
) -> Path:
    """その音を置く場所。まだ無くてもパスは決まる。"""
    directory = paths.editor_temp_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / (_key(Path(source), begin, length, filter_chain, rate) + ".wav")


def find(
    source: Path, begin: float, length: float, filter_chain: str, rate: int
) -> Optional[Path]:
    """もう切り出してあるか。あれば触って（LRU の新しい側へ）返す。"""
    target = path_for(source, begin, length, filter_chain, rate)
    if not target.is_file():
        return None
    try:
        if target.stat().st_size <= 44:  # WAV ヘッダだけ＝書きかけ
            return None
        target.touch()
    except OSError:  # pragma: no cover
        return None
    return target


def limit_bytes() -> int:
    return max(1, int(preferences.get("playback_cache_mb"))) * 1024 * 1024


def total_size() -> int:
    total = 0
    try:
        for path in paths.editor_temp_dir().glob("*.wav"):
            try:
                total += path.stat().st_size
            except OSError:  # pragma: no cover
                continue
    except OSError:  # pragma: no cover
        pass
    return total


def prune(keep: Tuple[Path, ...] = ()) -> Tuple[int, int]:
    """上限を超えたぶんを古いものから捨てる。`(消した数, 空けたバイト)`。

    `keep` に渡したものは消さない（いま鳴らしている窓と、先読みした次の窓）。
    """
    directory = paths.editor_temp_dir()
    protected = {Path(path).name for path in keep}
    try:
        entries: List[Tuple[float, int, Path]] = []
        for path in directory.glob("*.wav"):
            try:
                stat = path.stat()
            except OSError:  # pragma: no cover
                continue
            entries.append((stat.st_mtime, stat.st_size, path))
    except OSError:  # pragma: no cover
        return (0, 0)

    total = sum(size for _mtime, size, _path in entries)
    limit = limit_bytes()
    if total <= limit:
        return (0, 0)

    # 古い順に落とす。
    entries.sort(key=lambda item: item[0])
    removed = 0
    freed = 0
    survivors = len(entries)
    for _mtime, size, path in entries:
        if total <= limit or survivors <= MIN_KEEP:
            break
        if path.name in protected:
            continue
        try:
            path.unlink()
        except OSError:
            # 鳴らしている最中のファイルは掴まれていて消せない。飛ばす。
            continue
        removed += 1
        freed += size
        total -= size
        survivors -= 1
    return (removed, freed)
