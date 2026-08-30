# -*- coding: utf-8 -*-
"""波形 PNG の生成と、試し聴き用 WAV の切り出し。

**波形の計算は ffmpeg に任せる。** 5 分の曲は 44.1kHz ステレオで約 2,600 万
サンプルあり、素の Python で min/max を取ると数秒かかる。`numpy` を入れれば
速いが、`build.spec` は exe を太らせないために numpy と PIL を明示的に除外して
いる。ffmpeg は既に同梱してあって全体波形が 250ms・一部区間なら 78ms で描けるので、
**依存を増やさずに済む書き方を採る**（2026-08-06 に実測）。

出来た PNG は `tkinter.PhotoImage(file=...)` がそのまま読める（PIL は要らない）。

UI からは独立させてある。Tkinter の画面だけ差し替えれば単体アプリにもできる。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from . import audio, paths, preferences

#: 波形の色（青系）。背景は透明にせず、暗い地に描く。
WAVE_COLOR = "#4aa3ff"
BACKGROUND_COLOR = "#101418"

#: キャッシュに残す PNG の枚数。超えたら古いものから捨てる。
#:
#: **実際に使う値は設定から読む**（`cache_limit()`）。設定の既定は 200 枚で、
#: ここより多い — 先読み（`prefetch.py`）が 60 曲ぶんを描くので、50 枚だと
#: **先に描いたものから押し出されて先読みの意味が無くなる**。
#: この定数は「設定が読めないときの最後の砦」として残してある。
CACHE_LIMIT = 50

#: 試し聴き用に切り出す WAV のサンプルレート。
#:
#: **22050Hz にしてはいけない。** 表せるのはその半分の 11025Hz までなので、
#: イコライザの **16kHz バンドが一切聞こえず、8kHz も上側が欠ける**。
#: 音を作る画面で、触っているものが聞こえないのでは意味がない。
#: 44100Hz にしても切り出しの時間はほぼ変わらない（実測 75ms → 74ms）。
#: 増えるのは一時ファイルのサイズだけ（20 秒で 861KB → 1.7MB）。
PREVIEW_SAMPLE_RATE = 44100


class WaveformError(Exception):
    """波形を描けなかった。画面には「描けません」とだけ出せば足りる。"""


def _cache_key(
    source: Path, start: float, duration: Optional[float], width: int, height: int, color: str
) -> str:
    """キャッシュのファイル名。

    **mtime とサイズを必ず混ぜる。** 同じパスのまま中身が差し替わることがあり
    （元ファイルの取り込み直し・再生成）、パスだけを鍵にすると古い波形を
    出し続けることになる。
    """
    try:
        stat = source.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = (0, 0)
    payload = json.dumps(
        [str(source), stamp[0], stamp[1], round(start, 4), duration, width, height, color],
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def cache_limit() -> int:
    """残す枚数。設定で変えられる（既定は `CACHE_LIMIT`）。"""
    return preferences.get("wavecache_limit")


def cached_png(
    source: Path,
    start: float = 0.0,
    duration: Optional[float] = None,
    width: int = 1200,
    height: int = 160,
    color: str = WAVE_COLOR,
    cache_dir: Optional[Path] = None,
    filter_chain: str = "",
    mono: bool = True,
) -> Optional[Path]:
    """その条件の PNG が**もう出来ているか**。無ければ None。

    先読み（`prefetch.py`）が「描く必要があるか」を ffmpeg を起こさずに判ずるために要る。
    引数は `render` と同じ並びにしてある — ここと `render` で鍵の作り方が
    ずれると、**先読みしたのに毎回描き直す**という一番分かりにくい壊れ方をする。
    """
    _directory, target, _chain = _cache_target(
        Path(source), start, duration, width, height, color, cache_dir, filter_chain, mono
    )
    return target if target.is_file() else None


def _cache_target(
    source: Path,
    start: float,
    duration: Optional[float],
    width: int,
    height: int,
    color: str,
    cache_dir: Optional[Path],
    filter_chain: str,
    mono: bool,
):
    """`(置き場, 出来上がりのパス, 実際に掛けるフィルタ)`。

    **鍵の作り方はここ 1 か所にまとめてある。** `render` も `cached_png` も
    これを通す。ここと `render` で鍵がずれると、**先読みしたのに毎回描き直す**
    という一番分かりにくい壊れ方をする。
    """
    width = max(1, int(width))
    height = max(1, int(height))
    chain_parts = [part for part in (MONO_FILTER if mono else "", filter_chain) if part]
    effective_chain = ",".join(chain_parts)
    directory = Path(cache_dir) if cache_dir else paths.wavecache_dir()
    target = directory / (
        _cache_key(source, start, duration, width, height, f"{color}|{effective_chain}") + ".png"
    )
    return (directory, target, effective_chain)


def _prune_cache(directory: Path) -> None:
    """LRU で枚数を抑える。消せなくても描画は続ける。"""
    try:
        files = sorted(
            (p for p in directory.glob("*.png") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for stale in files[cache_limit():]:
        try:
            stale.unlink()
        except OSError:
            pass


#: 波形を描く前にモノラルへ落とすフィルタ。
#:
#: **`-ac 1` や `pan` ではなくこれを使う。** `pan=mono|c0=0.5*c0+0.5*c1` は
#: モノラル素材に掛けると存在しない c1 を参照して失敗するので、素材の
#: チャンネル数を先に調べる必要が出る。`aformat` はモノラル素材では**完全な
#: 無変化**（実測で出来る PNG がバイト単位で同一）なので、そのまま前置きできる。
#:
#: 掛ける理由は 2 つ:
#:
#: * **速い。** イコライザは 1 サンプルずつ通すので、チャンネルが半分になれば
#:   その手間も半分になる。ステレオ素材の実測で 268ms -> 120ms
#: * **配る音に近い。** パックへ入れる音はモノラル化が既定 ON。ステレオのまま
#:   描くと showwavespic が 2 段に分けて描くので、**実際に鳴る音とも
#:   試聴（モノラルで切り出している）とも違う絵**を見ることになる
MONO_FILTER = "aformat=channel_layouts=mono"


def render(
    source: Path,
    start: float = 0.0,
    duration: Optional[float] = None,
    width: int = 1200,
    height: int = 160,
    color: str = WAVE_COLOR,
    cache_dir: Optional[Path] = None,
    filter_chain: str = "",
    mono: bool = True,
) -> Path:
    """指定区間の波形 PNG を作って、そのパスを返す。

    同じ条件で作った PNG がキャッシュにあればそれを返す。
    上段（曲全体）は 1 曲 1 枚で済むので、ここに必ず乗る。

    `filter_chain` を渡すと**その加工を掛けたあとの波形**を描く。
    イコライザを触ったときに波形が変わって見えるので、
    何をしているのかが目で追える。掛ける内容もキャッシュの鍵に入る。

    `mono` は既定で真（`MONO_FILTER` の説明を参照）。
    """
    source = Path(source)
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")
    width = max(1, int(width))
    height = max(1, int(height))

    # モノラル化は一番外側（EQ より前）。EQ が実際に鳴るモノラルの音に掛かる。
    # 鍵の作り方は `_cache_target` に集めてある（先読みと必ず同じ鍵にするため）。
    directory, target, effective_chain = _cache_target(
        source, start, duration, width, height, color, cache_dir, filter_chain, mono
    )
    directory.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        # 触っておくと LRU の並びで新しい側に来る。
        try:
            target.touch()
        except OSError:
            pass
        return target

    command = [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y"]
    if start > 1e-6:
        command += ["-ss", f"{start:.4f}"]
    command += ["-i", str(source)]
    if duration is not None and duration > 0:
        command += ["-t", f"{duration:.4f}"]
    chain = f"{effective_chain}," if effective_chain else ""
    command += [
        "-filter_complex",
        f"[0:a]{chain}showwavespic=s={width}x{height}:colors={color}[out]",
        "-map",
        "[out]",
        "-frames:v",
        "1",
        str(target),
    ]

    result = audio._run(command, timeout=120)
    if result.returncode != 0 or not target.is_file():
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise WaveformError(f"波形を描けません: {source.name}")

    _prune_cache(directory)
    return target


def extract_wav(
    source: Path,
    destination: Path,
    start: float = 0.0,
    duration: Optional[float] = None,
    sample_rate: Optional[int] = None,
    filter_chain: str = "",
) -> Path:
    """`winsound` で鳴らすための WAV を切り出す。

    モノラルまで落とすのは**確認用だから**（パックへ入るのも既定でモノラル）。
    ただし**サンプルレートは落とさない** — 22050Hz にすると 11kHz より上が
    消えて、イコライザの高域バンドが聞こえなくなる（`PREVIEW_SAMPLE_RATE` の説明）。

    `filter_chain` を渡すとその加工を掛けてから鳴らす。イコライザを触りながら
    聞くために要る（掛けずに鳴らすと、何を調整しているのか分からない）。
    """
    source = Path(source)
    destination = Path(destination)
    if sample_rate is None:
        sample_rate = preferences.get("preview_sample_rate")
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)

    command = [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y"]
    if start > 1e-6:
        command += ["-ss", f"{start:.4f}"]
    command += ["-i", str(source)]
    if duration is not None and duration > 0:
        command += ["-t", f"{duration:.4f}"]
    if filter_chain:
        command += ["-filter:a", filter_chain]
    command += [
        "-c:a",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        str(destination),
    ]

    result = audio._run(command, timeout=300)
    if result.returncode != 0 or not destination.is_file():
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        raise WaveformError(f"再生用の音声を作れません: {source.name}")
    return destination


#: ループの繋ぎ目を試聴するときに、前後それぞれ何秒ぶん聞かせるか。
SEAM_SECONDS = 3.0


def loop_seam_segments(
    start: float, end: float, seam_seconds: float = SEAM_SECONDS
) -> tuple:
    """ループの繋ぎ目を作る 2 区間 (曲の終わり側, 曲の頭側) を返す。

    それぞれ `(開始秒, 長さ秒)`。編集後の長さが短ければ、はみ出さないよう詰める。

    **繋ぎ目は「終わり → 頭」の順**。アドオンは曲が鳴り終わったら頭から鳴らし直すので、
    この並びがそのまま実機で聞こえる並びになる。
    """
    length = max(0.0, float(end) - float(start))
    # 前後で曲を食い合わないよう、それぞれ半分までに抑える。
    span = max(0.05, min(float(seam_seconds), length / 2)) if length > 0 else 0.0
    tail = (max(float(start), float(end) - span), span)
    head = (float(start), span)
    return (tail, head)


def extract_loop_seam_wav(
    source: Path,
    destination: Path,
    start: float,
    end: float,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    seam_seconds: float = SEAM_SECONDS,
    sample_rate: Optional[int] = None,
    filter_chain: str = "",
) -> Path:
    """ループの繋ぎ目だけを繋いだ WAV を作る（曲の終わり → 曲の頭）。

    **これを聞くために毎回 Minecraft へ入るのは割に合わない。** ループの繋ぎ目が
    自然かどうかは耳でしか判断できないので、その場で確かめられるようにする。

    フェードも一緒に掛ける。掛けずに繋ぐと、実機では滑らかなのにここでは
    ブツ切りに聞こえて（あるいはその逆で）判断を誤る。
    """
    source = Path(source)
    destination = Path(destination)
    if sample_rate is None:
        sample_rate = preferences.get("preview_sample_rate")
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")
    (tail_start, tail_len), (head_start, head_len) = loop_seam_segments(start, end, seam_seconds)
    if tail_len <= 0 or head_len <= 0:
        raise WaveformError("区間が短すぎて繋ぎ目を作れません。")
    destination.parent.mkdir(parents=True, exist_ok=True)

    # 終わり側にフェードアウトの掛かる部分が入っていれば、その位置に合わせて掛ける。
    tail_filters = []
    if fade_out > 1e-6:
        # フェードアウトは曲の最後から fade_out 秒。切り出した終わり側の中では
        # 「長さ - 重なっているぶん」の位置から始まる。
        overlap = min(fade_out, tail_len)
        tail_filters.append(f"afade=t=out:st={tail_len - overlap:.3f}:d={overlap:.3f}")
    head_filters = []
    if fade_in > 1e-6:
        head_filters.append(f"afade=t=in:st=0:d={min(fade_in, head_len):.3f}")

    # イコライザは両側に同じものを掛ける（実際に鳴るのは EQ 後の音なので）。
    if filter_chain:
        tail_filters.append(filter_chain)
        head_filters.append(filter_chain)

    tail_chain = ",".join(tail_filters) if tail_filters else "anull"
    head_chain = ",".join(head_filters) if head_filters else "anull"
    filter_complex = (
        f"[0:a]{tail_chain}[a0];[1:a]{head_chain}[a1];[a0][a1]concat=n=2:v=0:a=1[out]"
    )

    command = [
        str(audio.ffmpeg_path()),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{tail_start:.4f}",
        "-t",
        f"{tail_len:.4f}",
        "-i",
        str(source),
        "-ss",
        f"{head_start:.4f}",
        "-t",
        f"{head_len:.4f}",
        "-i",
        str(source),
        "-filter_complex",
        filter_complex,
        "-map",
        "[out]",
        "-c:a",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        str(destination),
    ]

    result = audio._run(command, timeout=300)
    if result.returncode != 0 or not destination.is_file():
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        raise WaveformError(f"繋ぎ目の音声を作れません: {source.name}")
    return destination


#: 帯域解析で切り出す窓の長さと本数。
#:
#: **曲を丸ごと測らない。** イコライザのスライダーを動かすたびに走るので、
#: 待ち時間がそのまま操作感になる。EQ を掛けた 3.5 分の曲を実測すると:
#:
#:     30 秒 422ms / 60 秒 750ms / 210 秒（全体） 2,326ms
#:
#: 全体を測ると 2.3 秒。デバウンスの 250ms を足すと**押してから 2.6 秒**かかり、
#: その間グラフは前のままなので「動いていない」ようにしか見えない。
#:
#: かといって頭 30 秒だけでは、間奏で傾向が変わる曲を読み違える（それを直すために
#: 全体へ広げたのが元の変更）。だから**全体へ散らした窓を並列に測って合成する**。
#:
#: 前半 100 秒が低音だけ・後半 100 秒が高音だけ、という極端な素材で
#: 全体を測った値と比べた実測:
#:
#:     6 本散らし … ずれ最大 **0.10 dB** / 213ms
#:     頭 30 秒   … ずれ最大 **35.70 dB** / 422ms
#:
#: つまり**全体を測るのと同じ答えが 12 分の 1 の時間で出る**。
#: 窓を減らしたり端に寄せたりすると、この 0.10 dB が崩れる。
BAND_SAMPLE_SECONDS = 8.0
BAND_SAMPLE_COUNT = 6


def band_sample_windows(
    start: float,
    duration: Optional[float],
    count: Optional[int] = None,
    seconds: Optional[float] = None,
) -> list:
    """帯域解析で測る窓 [(開始, 長さ), ...]。短ければ 1 本のまま。

    本数と長さは設定で変えられる（渡さなければ設定の値）。
    """
    if count is None:
        count = preferences.get("band_sample_count")
    if seconds is None:
        seconds = preferences.get("band_sample_seconds")
    if duration is None or duration <= 0:
        return [(start, duration)]
    covered = seconds * count
    if duration <= covered:
        # 分けても速くならないので、そのまま丸ごと測る。
        return [(start, duration)]
    # 端に寄らないよう、窓の中心を等間隔に置く。
    step = duration / count
    windows = []
    for index in range(count):
        centre = start + step * (index + 0.5)
        begin = max(start, centre - seconds / 2)
        begin = min(begin, start + duration - seconds)
        windows.append((begin, seconds))
    return windows


def measure_band_levels(
    source: Path,
    frequencies,
    start: float = 0.0,
    duration: Optional[float] = None,
    filter_chain: str = "",
) -> list:
    """バンドごとの平均レベル（dB）を、区間全体に散らした窓から測る。

    窓ごとの測定を**並列**で走らせ、**電力（dB を線形に戻した値）で平均**する。
    dB のまま足すと大きい側に引っ張られて実際の平均からずれる。

    測れなかった窓は捨てて残りで出す。全部失敗したときだけ例外にする。
    """
    windows = band_sample_windows(start, duration)
    if len(windows) == 1:
        begin, length = windows[0]
        return _measure_band_levels_once(source, frequencies, begin, length, filter_chain)

    count = len(list(frequencies))
    with ThreadPoolExecutor(max_workers=len(windows)) as pool:
        futures = [
            pool.submit(
                _measure_band_levels_once, source, frequencies, begin, length, filter_chain
            )
            for begin, length in windows
        ]
        measured = []
        for future in futures:
            try:
                measured.append(future.result())
            except (WaveformError, audio.AudioError, OSError):
                continue

    if not measured:
        raise WaveformError(f"帯域を測れません: {Path(source).name}")

    levels = []
    for index in range(count):
        values = [row[index] for row in measured if index < len(row) and row[index] is not None]
        if not values:
            levels.append(None)
            continue
        power = sum(10 ** (value / 10) for value in values) / len(values)
        levels.append(round(10 * math.log10(power), 1) if power > 0 else None)
    return levels


def _measure_band_levels_once(
    source: Path,
    frequencies,
    start: float = 0.0,
    duration: Optional[float] = None,
    filter_chain: str = "",
) -> list:
    """1 つの窓を測る。イコライザのスライダーと同じ並びで返す。

    **スペクトログラムより読みやすいものを既定にするために作った。**
    時間×周波数の絵は「今どの帯域が出ているか」は分かるが、
    「どの帯域が全体として大きいか」＝EQ で触るべき場所は読み取りにくい。
    スライダーと同じ 10 本の棒にすれば、そのまま対応が付く。

    **1 回の ffmpeg で全バンドを測る。** バンドごとに呼ぶと 10 倍時間がかかる。
    入力を `asplit` で分岐させ、それぞれに `bandpass` + `volumedetect` を掛け、
    最後に `amix` で 1 本に戻す（出力が 0 本のグラフは受け付けてもらえない）。

    バンド幅を中心周波数に比例させている（定 Q）のは、人の聴覚がそうなっているため。
    ピンクノイズを測ると平坦になるのが正しい。

    @returns 測れなかったバンドは None。
    """
    source = Path(source)
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")
    frequencies = list(frequencies)
    if not frequencies:
        return []

    # 波形の絵と同じくモノラルへ落としてから測る（`MONO_FILTER` を参照）。
    # 実測 207ms -> 129ms で、出る値は変わらない。
    filter_chain = ",".join(part for part in (MONO_FILTER, filter_chain) if part)
    count = len(frequencies)
    parts = [f"[0:a]{filter_chain + ',' if filter_chain else ''}asplit={count}"
             + "".join(f"[s{i}]" for i in range(count))]
    for index, frequency in enumerate(frequencies):
        width = max(10.0, frequency * 0.7)
        parts.append(
            f"[s{index}]bandpass=f={frequency}:width_type=h:w={width:.0f},"
            f"volumedetect[b{index}]"
        )
    parts.append("".join(f"[b{i}]" for i in range(count)) + f"amix=inputs={count}[out]")

    command = [str(audio.ffmpeg_path()), "-hide_banner", "-nostats"]
    if start > 1e-6:
        command += ["-ss", f"{start:.4f}"]
    command += ["-i", str(source)]
    if duration is not None and duration > 0:
        command += ["-t", f"{duration:.4f}"]
    command += ["-filter_complex", ";".join(parts), "-map", "[out]", "-f", "null", "-"]

    result = audio._run(command, timeout=300)
    text = result.stderr.decode("utf-8", errors="replace")

    # フィルタ名の番号はグラフ全体の通し番号なので 0..N-1 とは限らない。
    # 出した順に並ぶことだけが頼りなので、番号でソートして対応させる。
    found = {}
    for match in re.finditer(
        r"\[Parsed_volumedetect_(\d+) @ [^\]]+\]\s*mean_volume:\s*(-?[\d.]+)", text
    ):
        found[int(match.group(1))] = float(match.group(2))
    if len(found) != count:
        raise WaveformError(f"帯域を測れません: {source.name}")
    return [found[key] for key in sorted(found)]


def render_spectrum(
    source: Path,
    start: float = 0.0,
    duration: Optional[float] = None,
    width: int = 700,
    height: int = 220,
    filter_chain: str = "",
    cache_dir: Optional[Path] = None,
) -> Path:
    """周波数の分布を PNG にする（イコライザを触るときの目安）。

    `showspectrumpic` は縦軸が周波数の画像を出す。**対数目盛りにする**のは、
    人の聴覚が対数だから。線形だと下half が全部低域で潰れて、
    EQ で触りたい帯域が読み取れない。

    `filter_chain` を渡すと**掛けたあとの**分布を描く。掛ける前と後を見比べれば、
    自分が何を削ったのかが目で分かる。
    """
    source = Path(source)
    if not source.is_file():
        raise WaveformError(f"音声ファイルが見つかりません: {source.name}")
    width = max(1, int(width))
    height = max(1, int(height))

    directory = Path(cache_dir) if cache_dir else paths.wavecache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    key = _cache_key(source, start, duration, width, height, f"spectrum:{filter_chain}")
    target = directory / f"{key}.png"
    if target.is_file():
        try:
            target.touch()
        except OSError:
            pass
        return target

    command = [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y"]
    if start > 1e-6:
        command += ["-ss", f"{start:.4f}"]
    command += ["-i", str(source)]
    if duration is not None and duration > 0:
        command += ["-t", f"{duration:.4f}"]

    chain = f"{filter_chain}," if filter_chain else ""
    command += [
        "-filter_complex",
        f"[0:a]{chain}showspectrumpic=s={width}x{height}:legend=disabled:scale=log:fscale=log[out]",
        "-map",
        "[out]",
        "-frames:v",
        "1",
        str(target),
    ]

    result = audio._run(command, timeout=300)
    if result.returncode != 0 or not target.is_file():
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise WaveformError(f"周波数の分布を描けません: {source.name}")

    _prune_cache(directory)
    return target


def clear_cache(cache_dir: Optional[Path] = None) -> int:
    """キャッシュを空にする。消せた枚数を返す。"""
    directory = Path(cache_dir) if cache_dir else paths.wavecache_dir()
    removed = 0
    if not directory.is_dir():
        return 0
    for png in directory.glob("*.png"):
        try:
            png.unlink()
            removed += 1
        except OSError:
            pass
    return removed
