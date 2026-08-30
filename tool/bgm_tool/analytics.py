# -*- coding: utf-8 -*-
"""プロジェクト全体を見渡すための集計（ラウドネスの分布と、サイズの内訳）。

**なぜ一覧の列では足りないか。**

* ラウドネス … 一覧には曲ごとの LUFS が出ていて「浮いている曲」に印も付くが、
  **全体がどれくらいばらついているか**は読み取れない。3 曲だけ外れているのか、
  そもそも全体が散らばっているのかで打つ手が違う（前者は個別に直す、
  後者はプロジェクト全体の正規化を掛ける）。
* サイズ … 合計は分かるが、**どの曲が食っているか**が分からない。
  音質を下げるにしても、まず削るべきは長い曲の側。

UI からは独立させてある（数えるところまでが責務。描くのは呼ぶ側）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import builder
from .models import Addon, Song

#: ラウドネスのヒストグラムの刻み（LUFS）。1dB 刻みだと山が見えず、
#: 5dB 刻みだと粗すぎる（実素材の分布はおおむね 10dB の幅に収まる）。
LOUDNESS_BIN_DB = 2.0

#: ヒストグラムに出す範囲。これより外は端の桶へまとめる
#: （-40 より静かい曲・0 に近い曲は、いずれにせよ「外れ値」として見れば足りる）。
LOUDNESS_MIN_DB = -40.0
LOUDNESS_MAX_DB = -6.0


@dataclass(frozen=True)
class Bin:
    """ヒストグラムの 1 本。"""

    low: float
    high: float
    count: int

    @property
    def label(self) -> str:
        return f"{self.low:.0f}〜{self.high:.0f}"


@dataclass
class LoudnessDistribution:
    """測ってある曲のラウドネスの分布。"""

    bins: Tuple[Bin, ...] = ()
    #: 測ってある曲の数と、まだ測っていない曲の数。
    measured: int = 0
    unmeasured: int = 0
    quietest: Optional[Song] = None
    loudest: Optional[Song] = None
    median: Optional[float] = None
    #: 中央値からの差の絶対値の最大。ばらつきの目安。
    spread: float = 0.0

    @property
    def total(self) -> int:
        return self.measured + self.unmeasured

    @property
    def peak_count(self) -> int:
        """一番高い桶の本数。棒の高さを正規化するのに使う。"""
        return max((b.count for b in self.bins), default=0)


def loudness_distribution(addon: Addon) -> LoudnessDistribution:
    """全曲のラウドネスを桶に分ける。**測っていない曲は数えるだけ。**

    測っていない曲を 0 として混ぜると分布が嘘になるので、別に数える
    （「まだ測っていません」と出して、測るよう促すのは呼ぶ側の仕事）。
    """
    songs = [song for category in addon.categories for song in category.songs]
    measured = [song for song in songs if song.loudness_lufs is not None]
    unmeasured = len(songs) - len(measured)

    if not measured:
        return LoudnessDistribution(bins=(), measured=0, unmeasured=unmeasured)

    edges = []
    value = LOUDNESS_MIN_DB
    while value < LOUDNESS_MAX_DB - 1e-9:
        edges.append((value, min(value + LOUDNESS_BIN_DB, LOUDNESS_MAX_DB)))
        value += LOUDNESS_BIN_DB

    counts = [0] * len(edges)
    for song in measured:
        level = float(song.loudness_lufs)
        # 範囲の外は端の桶へ寄せる（外れ値も「そこにある」ことは見せる）。
        index = int((level - LOUDNESS_MIN_DB) // LOUDNESS_BIN_DB)
        index = max(0, min(len(edges) - 1, index))
        counts[index] += 1

    levels = sorted(float(song.loudness_lufs) for song in measured)
    middle = len(levels) // 2
    median = (
        levels[middle]
        if len(levels) % 2 == 1
        else (levels[middle - 1] + levels[middle]) / 2.0
    )
    spread = max(abs(level - median) for level in levels)

    return LoudnessDistribution(
        bins=tuple(Bin(low=low, high=high, count=count) for (low, high), count in zip(edges, counts)),
        measured=len(measured),
        unmeasured=unmeasured,
        quietest=min(measured, key=lambda s: float(s.loudness_lufs)),
        loudest=max(measured, key=lambda s: float(s.loudness_lufs)),
        median=median,
        spread=spread,
    )


@dataclass(frozen=True)
class SizeRow:
    """サイズの内訳の 1 行。"""

    song: Song
    category_name: str
    size: int
    #: 実測（作ってある .ogg を数えた）か、長さ×ビットレートの見込みか。
    measured: bool

    @property
    def seconds(self) -> float:
        return float(self.song.edited_duration() or self.song.duration_seconds or 0.0)


@dataclass
class SizeBreakdown:
    rows: Tuple[SizeRow, ...] = ()
    overhead: int = 0

    @property
    def songs_total(self) -> int:
        return sum(row.size for row in self.rows)

    @property
    def total(self) -> int:
        return self.songs_total + self.overhead

    def share(self, row: SizeRow) -> float:
        """その曲がパック全体に占める割合（0.0〜1.0）。"""
        total = self.total
        return row.size / total if total > 0 else 0.0

    def top(self, count: int = 10) -> Tuple[SizeRow, ...]:
        return self.rows[:count]


def size_breakdown(addon: Addon) -> SizeBreakdown:
    """曲ごとのサイズを大きい順に。**`estimate_pack` と同じ数え方をする。**

    合計だけを出す `estimate_pack` と食い違うと「内訳を足しても合計にならない」
    ことになるので、判定（実測か見込みか）はあちらと同じ条件で行う。
    """
    kbps = builder.audio.quality_kbps(addon.audio_quality, bool(addon.mono))
    rows: List[SizeRow] = []
    for category in addon.categories:
        for song in category.songs:
            cached = builder.build_cache_path(addon, song)
            measured = False
            size = 0
            if (
                song.build_key
                and cached.is_file()
                and song.build_key == builder.build_key(addon, song)
            ):
                try:
                    size = cached.stat().st_size
                    measured = True
                except OSError:  # pragma: no cover - 直後に消された場合
                    size = 0
            if not measured:
                length = song.edited_duration() or float(song.duration_seconds or 0.0)
                size = int(length * kbps * 1000 / 8)
            rows.append(
                SizeRow(song=song, category_name=category.name, size=size, measured=measured)
            )

    rows.sort(key=lambda row: row.size, reverse=True)
    return SizeBreakdown(rows=tuple(rows), overhead=builder.estimate_pack(addon).overhead)
