# -*- coding: utf-8 -*-
"""いま鳴っている音の帯域を、その場で測る（スペクトルアナライザー）。

**素の Python で足りる。** numpy は `build.spec` が除外しているので使えないが、
測ってみると困らない（2026-08-12 実測、1 フレームぶん）:

    反復 FFT  N=256   0.23ms      Goertzel 10 バンド N=1024  0.39ms
    反復 FFT  N=512   0.56ms      Goertzel 31 バンド N=1024  1.30ms
    反復 FFT  N=1024  1.21ms
    反復 FFT  N=2048  2.57ms

30fps でも 1 フレームの予算は 33ms あるので、N=2048 でも 1 割に届かない。
バンドだけ欲しいなら Goertzel のほうが安いが、**FFT を採った** —
バンドを増やしても値段がほとんど変わらず、後から見た目を変えやすい。

**鳴っている音そのものを読む。** MCI に位置を聞き（推定ではない実測値）、
いま鳴らしている WAV のその場所を読んで測る。だから
**画面に出ている絵と耳に聞こえている音が必ず一致する**。
別に作った解析用の音を測ると、EQ を触った瞬間だけ食い違う。

UI からは独立させてある（数字を出すところまでが責務）。
"""

from __future__ import annotations

import math
import wave
from array import array
from typing import List, Optional, Tuple

#: 一度に測るサンプル数。2 のべき乗であること（radix-2 の FFT なので）。
#:
#: 大きいほど低い音の分解能が上がり、そのぶん遅くなって反応も鈍くなる
#: （44100Hz で N=2048 なら 21.5Hz 刻み・46ms ぶんの平均）。
DEFAULT_FFT_SIZE = 2048

#: 出す棒の数。1/3 オクターブでだいたいこの本数になる。
DEFAULT_BANDS = 31

#: 表示する下限（dB）。これより静かなものは底に貼り付く。
FLOOR_DB = -72.0

#: 帯域の下端と上端（Hz）。人が聞ける範囲。
MIN_HZ = 20.0
MAX_HZ = 20000.0

#: 窓関数のキャッシュ。毎フレーム作り直すと FFT より高く付く。
_WINDOW_CACHE: dict = {}


def hann(size: int) -> List[float]:
    """ハン窓。**掛けないと隣の帯域へ漏れる**（矩形の切り出しは端が段差になる）。"""
    cached = _WINDOW_CACHE.get(size)
    if cached is None:
        cached = [0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)) for i in range(size)]
        _WINDOW_CACHE[size] = cached
    return cached


def fft(values: List[float]) -> List[complex]:
    """反復版の radix-2 FFT。長さは 2 のべき乗であること。

    再帰版よりリストの作り直しが少ないぶん速い（N=1024 で実測 1.21ms）。
    """
    n = len(values)
    if n & (n - 1):
        raise ValueError(f"長さは 2 のべき乗でなければなりません: {n}")
    data = [complex(value, 0.0) for value in values]

    # ビット反転で並べ替える。
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            data[i], data[j] = data[j], data[i]

    length = 2
    while length <= n:
        angle = -2 * math.pi / length
        step = complex(math.cos(angle), math.sin(angle))
        half = length // 2
        for start in range(0, n, length):
            factor = complex(1.0, 0.0)
            for k in range(start, start + half):
                upper = data[k]
                lower = data[k + half] * factor
                data[k] = upper + lower
                data[k + half] = upper - lower
                factor *= step
        length <<= 1
    return data


def band_edges(count: int = DEFAULT_BANDS) -> List[Tuple[float, float]]:
    """棒 1 本ずつの下端と上端（Hz）。**対数で刻む。**

    等間隔に刻むと、下半分がぜんぶ低域になって何も読み取れない
    （スペクトログラムを対数目盛りにしたのと同じ理由）。
    """
    ratio = (MAX_HZ / MIN_HZ) ** (1.0 / count)
    edges = []
    low = MIN_HZ
    for _ in range(count):
        high = low * ratio
        edges.append((low, high))
        low = high
    return edges


def band_label(low: float, high: float) -> str:
    """棒の下に出す文字。中心の周波数を丸めて出す。"""
    centre = math.sqrt(low * high)
    if centre >= 1000:
        return f"{centre / 1000:.0f}k"
    return f"{centre:.0f}"


def levels(
    samples,
    rate: int,
    bands: int = DEFAULT_BANDS,
    edges: Optional[List[Tuple[float, float]]] = None,
) -> List[float]:
    """サンプル列 → 棒ごとのレベル（dB）。

    `samples` は -1.0〜1.0 に正規化済みの実数列で、長さは 2 のべき乗。
    返す値は `FLOOR_DB`〜0 あたり（大きい音ほど 0 に近い）。

    **同じ棒に入るビンは足す**（平均ではない）。帯域が広いほどエネルギーが
    集まるのが自然で、平均にすると高い帯域だけ不当に持ち上がる。
    """
    size = len(samples)
    if size == 0:
        return [FLOOR_DB] * bands
    if edges is None:
        edges = band_edges(bands)

    window = hann(size)
    spectrum = fft([samples[i] * window[i] for i in range(size)])

    # 窓を掛けたぶんの目減りを戻す（ハン窓の平均は 0.5）。
    scale = 2.0 / (size * 0.5)
    half = size // 2
    power = [0.0] * bands
    step = rate / size
    for index in range(1, half):
        frequency = index * step
        if frequency < edges[0][0]:
            continue
        if frequency > edges[-1][1]:
            break
        value = spectrum[index]
        magnitude = math.hypot(value.real, value.imag) * scale
        # どの棒に入るかは対数で決まるので、割り算 1 回で引ける。
        slot = int(
            math.log(frequency / MIN_HZ) / math.log(MAX_HZ / MIN_HZ) * bands
        )
        if 0 <= slot < bands:
            power[slot] += magnitude * magnitude

    result = []
    for value in power:
        if value <= 1e-12:
            result.append(FLOOR_DB)
        else:
            result.append(max(FLOOR_DB, 10.0 * math.log10(value)))
    return result


class WavReader:
    """再生中の WAV を、位置を指定して少しずつ読む。

    **開きっぱなしにする。** 1 フレームごとに開き直すと、読むより開くほうが
    高く付く。再生する窓が変わったら `open()` で入れ替える。

    再生装置（MCI）が同じファイルを掴んでいるが、どちらも読み取りなので
    競合しない。
    """

    def __init__(self):
        self._wave = None
        self.path = None
        self.rate = 0
        self.channels = 0
        self.frames = 0

    def open(self, path) -> bool:
        """読めたら True。読めなくても例外にしない（画面が止まるだけで済ませる）。"""
        self.close()
        try:
            handle = wave.open(str(path), "rb")
        except (OSError, wave.Error):
            return False
        if handle.getsampwidth() != 2:
            # 切り出しは必ず 16bit で作っている（`waveform.extract_wav`）。
            handle.close()
            return False
        self._wave = handle
        self.path = path
        self.rate = handle.getframerate()
        self.channels = handle.getnchannels()
        self.frames = handle.getnframes()
        return True

    def close(self) -> None:
        if self._wave is not None:
            try:
                self._wave.close()
            except (OSError, wave.Error):  # pragma: no cover
                pass
        self._wave = None
        self.path = None

    @property
    def is_open(self) -> bool:
        return self._wave is not None

    def read_at(self, seconds: float, size: int) -> Optional[List[float]]:
        """その位置から `size` サンプルぶん。足りなければ None。

        **足りないときに 0 で埋めない。** 埋めると曲の終わりで
        「急に静かになった」という嘘の絵が出る。
        """
        if self._wave is None:
            return None
        start = int(max(0.0, seconds) * self.rate)
        if start + size > self.frames:
            return None
        try:
            self._wave.setpos(start)
            raw = self._wave.readframes(size)
        except (OSError, wave.Error):  # pragma: no cover - 途中で消えた場合
            return None
        if len(raw) < size * 2 * self.channels:
            return None
        values = array("h")
        values.frombytes(raw)
        if self.channels == 1:
            return [value / 32768.0 for value in values]
        # ステレオなら混ぜる（切り出しはモノラルだが、念のため）。
        return [
            (values[i * self.channels] + values[i * self.channels + 1]) / 65536.0
            for i in range(size)
        ]
