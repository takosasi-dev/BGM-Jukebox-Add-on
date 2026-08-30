# -*- coding: utf-8 -*-
"""ループの繋ぎ目を自動で探す。

手で置いたループ終了位置の近くを総当たりで調べ、**曲の頭と一番よく似た場所**を
提案する。ループは「終了位置まで鳴らして頭へ飛ぶ」ので、終了位置の直前が
頭と同じように聞こえるなら、飛んだ瞬間の段差が小さくなる、という理屈。

numpy は使わない（tool/build.spec が意図的に外している）。`array` と
`sum(map(mul, ...))` で十分速い — 実測値は `COARSE_STEP` の説明を参照。
`audioop` も使わない。標準ライブラリだが Python 3.13 で削除済みで、
Python を上げた瞬間に壊れる作りにしたくないため。
"""

from __future__ import annotations

import math
import tempfile
import wave
from array import array
from dataclasses import dataclass
from itertools import accumulate
from operator import mul
from pathlib import Path
from typing import List, Optional

from . import audio, preferences, waveform
from .waveform import WaveformError

#: 解析に使うサンプルレート。**聞くためではなく形を比べるため**なので低くてよい。
#: 8000Hz なら 4kHz までの形が残り、曲の輪郭を見るには十分。落とすほど速くなる。
ANALYSIS_RATE = 8000

#: 「頭と似ているか」を測る長さ（秒）。短いと偶然の一致を拾い、長いと
#: 曲の展開ごと一致することを求めてしまって候補が見つからなくなる。
MATCH_WINDOW = 1.0

#: 今の終了位置から前後どこまで探すか（秒）。
SEARCH_RADIUS = 5.0

#: 粗い探索の刻み（サンプル）。8000Hz の 4 サンプル = 0.5ms。
#:
#: 1 にすれば完全な総当たりだが、探索の時間は刻みにそのまま反比例する。
#: 前後 5 秒を探したときの実測:
#:
#:     刻み 1 … 29.73 秒 / 2 … 15.22 / 4 … 7.42 / 8 … 3.70 / 16 … 1.86
#:
#: **粗く探して、上位の候補だけ 1 サンプル刻みで詰め直す**ので、
#: 刻みを上げても最終的な精度は落ちない。落ちるのは「粗い段階で山を
#: 見落とさないか」だけ。山は高い音ほど鋭い（4kHz なら 0.25ms 幅）ので、
#: 1ms 刻み（= 8）だと跨いでしまう恐れがある。4 にして 0.5ms 刻みにし、
#: 7 秒台と引き換えに余裕を持たせてある（裏で走らせるので待たされない）。
COARSE_STEP = 4

#: これより短いループは提案しない（秒）。
MIN_LOOP_SECONDS = 5.0

#: 候補どうしをこれ以上離す（秒）。近すぎる点を並べても選びようがない。
MIN_SEPARATION = 0.35

#: 「繋がる」と言ってよい一致度の目安。これを下回る候補しか無ければ、
#: 見つかったことにせず**素直にそう言う**（7-5 / 8-2）。
#:
#: 0.5 ではなく 0.7 にしてある。12 秒のフレーズを 6 回並べた素材で測ったとき、
#: 正解（60.00 秒）が 100% だったのに対し、**まるで違う位置が 50% を出した**。
#: フレーズの中に同じ音が何度も出てくれば、その程度は偶然一致する。
#: 0.5 を合格にすると、その偶然を「見つかりました」と言ってしまう。
#: 設定で変えられる（`good_score()`）。ここは既定値と、その理由の置き場。
GOOD_SCORE = 0.7


def good_score() -> float:
    """今の合格ライン（0.0〜1.0）。設定は % で持っている。"""
    return preferences.get("seam_good_score") / 100.0


@dataclass(frozen=True)
class SeamCandidate:
    """ループ終了位置の候補。"""

    #: 提案する終了位置（曲頭からの秒数）。
    end: float
    #: 曲の頭との一致度（-1.0〜1.0）。1.0 に近いほど段差が小さい。
    score: float
    #: 今の終了位置からのずれ（秒）。負なら手前。
    shift: float

    @property
    def percent(self) -> int:
        return int(round(max(0.0, self.score) * 100))


def _read_wav_mono(path: Path) -> array:
    """16bit モノラル WAV を読み、サンプル列を返す。"""
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
            raise WaveformError("解析用の音声を作れませんでした（形式が違います）。")
        frames = handle.readframes(handle.getnframes())
    samples = array("h")
    samples.frombytes(frames)
    return samples


def _scores(hay: array, ref: array, step: int, offsets=None):
    """`ref` を `hay` の各位置に当てて正規化相互相関を計算し、(位置, 一致度) を返す。

    分母（窓ごとのエネルギー）は二乗和の累積和から O(1) で引く。ここを毎回
    足し直すと、それだけで探索の倍の時間がかかる。
    """
    window = len(ref)
    if window == 0 or len(hay) < window:
        return []
    ref_norm = math.sqrt(sum(value * value for value in ref))
    if ref_norm <= 0:
        # 曲の頭が完全な無音。比べようがないので何も提案しない。
        return []

    prefix = [0]
    prefix.extend(accumulate(value * value for value in hay))
    view = memoryview(hay)

    if offsets is None:
        offsets = range(0, len(hay) - window + 1, step)

    result = []
    for offset in offsets:
        if offset < 0 or offset + window > len(hay):
            continue
        energy = prefix[offset + window] - prefix[offset]
        if energy <= 0:
            result.append((offset, 0.0))
            continue
        dot = sum(map(mul, ref, view[offset : offset + window]))
        result.append((offset, dot / (ref_norm * math.sqrt(energy))))
    return result


def find_loop_end(
    source: Path,
    start: float,
    end: float,
    radius: Optional[float] = None,
    window: float = MATCH_WINDOW,
    limit: int = 5,
) -> List[SeamCandidate]:
    """ループ終了位置の候補を、一致度の高い順に返す。

    見つからなければ空のリストを返す。**当てずっぽうの候補は返さない** —
    それらしい数字を出すより「見つかりませんでした」のほうが役に立つ。
    """
    source = Path(source)
    if radius is None:
        radius = preferences.get("seam_search_radius")
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")

    duration = audio.probe_duration(source)
    lowest = start + max(MIN_LOOP_SECONDS, window)
    highest = duration - window
    if highest <= lowest:
        raise WaveformError("曲が短すぎて、繋ぎ目を探せません。")

    search_from = max(lowest, end - radius)
    search_to = min(highest, end + radius)
    if search_to <= search_from:
        raise WaveformError(
            "探せる範囲がありません。ループ終了位置を曲の中ほどへ動かしてください。"
        )

    with tempfile.TemporaryDirectory(prefix="bgmjb_loop_") as work:
        work_dir = Path(work)
        ref_path = waveform.extract_wav(
            source, work_dir / "ref.wav", start=start, duration=window,
            sample_rate=ANALYSIS_RATE,
        )
        hay_path = waveform.extract_wav(
            source,
            work_dir / "hay.wav",
            start=search_from,
            duration=(search_to - search_from) + window,
            sample_rate=ANALYSIS_RATE,
        )
        ref = _read_wav_mono(ref_path)
        hay = _read_wav_mono(hay_path)

    coarse = _scores(hay, ref, COARSE_STEP)
    if not coarse:
        return []

    # 粗い結果から、離れた位置のものを上位から拾う。
    separation = int(MIN_SEPARATION * ANALYSIS_RATE)
    picked = []
    for offset, score in sorted(coarse, key=lambda item: item[1], reverse=True):
        if score <= 0:
            break
        if any(abs(offset - other) < separation for other, _ in picked):
            continue
        picked.append((offset, score))
        if len(picked) >= limit:
            break

    # 拾った候補だけ 1 サンプル刻みで詰め直す。
    refined = []
    for offset, _score in picked:
        neighbourhood = range(offset - COARSE_STEP, offset + COARSE_STEP + 1)
        best = max(_scores(hay, ref, 1, neighbourhood), key=lambda item: item[1], default=None)
        if best is None:
            continue
        refined.append(best)

    candidates = [
        SeamCandidate(
            end=round(search_from + offset / ANALYSIS_RATE, 4),
            score=round(score, 4),
            shift=round(search_from + offset / ANALYSIS_RATE - end, 4),
        )
        for offset, score in refined
    ]
    # 一致度が並んだら**今の位置に近いほう**を上にする。持続音の上では
    # 広い範囲が同点になるので、そこで一番遠い点を勧めると、直す必要のない
    # ものを直させることになる。
    candidates.sort(key=lambda item: (-round(item.score, 3), abs(item.shift)))
    return candidates


def describe(candidate: Optional[SeamCandidate]) -> str:
    """候補 1 件を 1 行で説明する。"""
    if candidate is None:
        return "候補が見つかりませんでした。"
    direction = "後ろへ" if candidate.shift > 0 else "手前へ"
    return (
        f"{candidate.end:.2f} 秒（今より {abs(candidate.shift):.2f} 秒{direction}）"
        f" 一致度 {candidate.percent}%"
    )
