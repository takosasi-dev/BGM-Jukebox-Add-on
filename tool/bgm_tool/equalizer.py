# -*- coding: utf-8 -*-
"""イコライザの設定と、それを ffmpeg のフィルタ文字列にする処理。

**なぜ入れたか。** 音源エディタ設計書 12章では「エフェクト（EQ・リバーブ・コンプ）は
やらない、ラウドネス正規化で足りる」と外していたが、この用途では理由がある:

* **モノラル化が既定 ON** なので、ダウンミックスで低域が濁りやすい
* Minecraft の距離減衰つき再生では、低域の唸りは遠くで濁って聞こえるだけで得がない
* 要らない低域を落とすと、**同じ音質設定でもパックが軽くなる**
  （マルチでのパック配信待ち対策と噛み合う）

**形は 2 つを切り替え式にしてある。**

* `graphic`     … 31Hz〜16kHz のオクターブ 10 バンド。見慣れた形で迷わない
* `parametric`  … 周波数・ゲイン・Q を自分で決めるバンドを増やせる。狙い撫でができる

**切り替えても、もう片方の設定は残す。** 戻したときに消えていると、
試しに切り替えることすらできなくなる。

UI からは独立させてある（filter 文字列を作るところまでが責務）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Optional, Tuple

MODE_OFF = "off"
MODE_GRAPHIC = "graphic"
MODE_PARAMETRIC = "parametric"
MODES = (MODE_OFF, MODE_GRAPHIC, MODE_PARAMETRIC)

#: グラフィック EQ の中心周波数（オクターブ間隔の定番）。
GRAPHIC_FREQUENCIES: Tuple[int, ...] = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

#: オクターブ間隔のバンドに合う Q。隣のバンドと素直に繋がる。
GRAPHIC_Q = 1.4

#: 低域カット（ハイパス）の選択肢（Hz）。0 は掛けない。
HIGHPASS_CHOICES: Tuple[int, ...] = (0, 40, 80, 120)

#: ゲインの上下限（dB）。これ以上は歪ませるだけで得がない。
GAIN_LIMIT = 12.0

#: パラメトリックのバンド数の上限。増やしすぎると何をしているか分からなくなる。
MAX_PARAMETRIC_BANDS = 8

#: パラメトリックの範囲。
MIN_FREQUENCY = 20.0
MAX_FREQUENCY = 20000.0
MIN_Q = 0.1
MAX_Q = 10.0

#: ゲインがこの値未満のバンドはフィルタに出さない（無駄な段を増やさない）。
GAIN_EPSILON = 0.05


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(float(value), high))


@dataclass(frozen=True)
class Band:
    """パラメトリックの 1 バンド。"""

    frequency: float = 1000.0
    gain: float = 0.0
    q: float = 1.0

    def normalized(self) -> "Band":
        return Band(
            frequency=clamp(self.frequency, MIN_FREQUENCY, MAX_FREQUENCY),
            gain=clamp(self.gain, -GAIN_LIMIT, GAIN_LIMIT),
            q=clamp(self.q, MIN_Q, MAX_Q),
        )


def _default_graphic() -> Tuple[float, ...]:
    return tuple(0.0 for _ in GRAPHIC_FREQUENCIES)


@dataclass(frozen=True)
class Equalizer:
    """曲ごとのイコライザ設定。

    `graphic` と `parametric` は**どちらのモードでも保持する**。
    モードを切り替えたときに、もう片方の設定が消えないようにするため。
    """

    mode: str = MODE_OFF
    #: 低域カット（Hz）。0 は掛けない。モードに関わらず効く。
    highpass: int = 0
    #: グラフィック EQ の各バンドのゲイン（dB）。GRAPHIC_FREQUENCIES と同じ並び。
    graphic: Tuple[float, ...] = field(default_factory=_default_graphic)
    #: パラメトリックのバンド。
    parametric: Tuple[Band, ...] = ()

    # --- 正規化と検査 -------------------------------------------------------

    def normalized(self) -> "Equalizer":
        """範囲外の値を丸め、長さを揃えたものを返す。保存前に必ず通す。"""
        mode = self.mode if self.mode in MODES else MODE_OFF
        highpass = int(self.highpass) if int(self.highpass) in HIGHPASS_CHOICES else 0

        gains = list(self.graphic)[: len(GRAPHIC_FREQUENCIES)]
        while len(gains) < len(GRAPHIC_FREQUENCIES):
            gains.append(0.0)
        gains = [clamp(g, -GAIN_LIMIT, GAIN_LIMIT) for g in gains]

        bands = tuple(
            band.normalized() for band in self.parametric[:MAX_PARAMETRIC_BANDS]
        )
        return Equalizer(
            mode=mode, highpass=highpass, graphic=tuple(gains), parametric=bands
        )

    def is_active(self) -> bool:
        """実際に音を変えるか。

        モードが off でも**低域カットは効く**。「EQ は使わないが低域だけ落としたい」は
        ありがちな使い方で、そのためにモードを graphic にさせるのは筋が悪い。
        """
        if self.highpass > 0:
            return True
        if self.mode == MODE_GRAPHIC:
            return any(abs(g) >= GAIN_EPSILON for g in self.graphic)
        if self.mode == MODE_PARAMETRIC:
            return any(abs(b.gain) >= GAIN_EPSILON for b in self.parametric)
        return False

    # --- ffmpeg -------------------------------------------------------------

    def filters(self) -> list:
        """`-filter:a` に並べるフィルタの一覧。掛けるものが無ければ空。

        並びは「低域カット → 低い帯域から順に」。音としての結果は順番に依らないが、
        毎回同じ文字列になるほうが差分再生成の鍵として素直。
        """
        settings = self.normalized()
        parts = []
        if settings.highpass > 0:
            parts.append(f"highpass=f={settings.highpass}")

        if settings.mode == MODE_GRAPHIC:
            for frequency, gain in zip(GRAPHIC_FREQUENCIES, settings.graphic):
                if abs(gain) < GAIN_EPSILON:
                    continue
                parts.append(
                    f"equalizer=f={frequency}:t=q:w={GRAPHIC_Q}:g={gain:.2f}"
                )
        elif settings.mode == MODE_PARAMETRIC:
            for band in sorted(settings.parametric, key=lambda b: b.frequency):
                if abs(band.gain) < GAIN_EPSILON:
                    continue
                parts.append(
                    f"equalizer=f={band.frequency:.0f}:t=q:w={band.q:.2f}:g={band.gain:.2f}"
                )
        return parts

    def filter_chain(self) -> str:
        return ",".join(self.filters())

    # --- 保存 ---------------------------------------------------------------

    def to_json(self) -> str:
        """DB に入れる形。掛けるものが無ければ空文字（列を無駄に埋めない）。"""
        settings = self.normalized()
        if settings == Equalizer():
            return ""
        return json.dumps(
            {
                "mode": settings.mode,
                "highpass": settings.highpass,
                "graphic": [round(g, 2) for g in settings.graphic],
                "parametric": [
                    {"f": round(b.frequency, 2), "g": round(b.gain, 2), "q": round(b.q, 2)}
                    for b in settings.parametric
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        )

    @staticmethod
    def from_json(text: Optional[str]) -> "Equalizer":
        """壊れた値でも落ちない。読めなければ「掛けない」に倒す。

        ここで例外を投げると、DB に妙な値が 1 つ入っただけで
        プロジェクトごと開けなくなる。
        """
        if not text:
            return Equalizer()
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                return Equalizer()
            bands = []
            for item in raw.get("parametric") or []:
                if not isinstance(item, dict):
                    continue
                bands.append(
                    Band(
                        frequency=float(item.get("f", 1000.0)),
                        gain=float(item.get("g", 0.0)),
                        q=float(item.get("q", 1.0)),
                    )
                )
            return Equalizer(
                mode=str(raw.get("mode", MODE_OFF)),
                highpass=int(raw.get("highpass", 0) or 0),
                graphic=tuple(float(g) for g in (raw.get("graphic") or [])),
                parametric=tuple(bands),
            ).normalized()
        except (TypeError, ValueError, json.JSONDecodeError):
            return Equalizer()

    # --- 編集の補助 ---------------------------------------------------------

    def with_graphic_gain(self, index: int, gain: float) -> "Equalizer":
        gains = list(self.graphic)
        while len(gains) < len(GRAPHIC_FREQUENCIES):
            gains.append(0.0)
        if 0 <= index < len(gains):
            gains[index] = clamp(gain, -GAIN_LIMIT, GAIN_LIMIT)
        return replace(self, graphic=tuple(gains))

    def with_band_added(self, band: Optional[Band] = None) -> "Equalizer":
        if len(self.parametric) >= MAX_PARAMETRIC_BANDS:
            return self
        return replace(self, parametric=self.parametric + ((band or Band()).normalized(),))

    def with_band_removed(self, index: int) -> "Equalizer":
        if not 0 <= index < len(self.parametric):
            return self
        bands = list(self.parametric)
        del bands[index]
        return replace(self, parametric=tuple(bands))

    def with_band_replaced(self, index: int, band: Band) -> "Equalizer":
        if not 0 <= index < len(self.parametric):
            return self
        bands = list(self.parametric)
        bands[index] = band.normalized()
        return replace(self, parametric=tuple(bands))


#: 押しやすいプリセット。狙いを名前で選べるようにしておく。
#:
#: どれも**やりすぎない値**にしてある。EQ は掛けすぎると戻せなくなる
#: （生成のたびに元から掛け直すので実際は戻せるが、耳が慣れて気づけなくなる）。
PRESETS = (
    (
        "低域を清める",
        "モノラル化で濁りがちな低域を整理する。まず試す値。",
        Equalizer(
            mode=MODE_GRAPHIC,
            highpass=40,
            graphic=(0.0, -2.0, -1.5, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        ),
    ),
    (
        "こもりを取る",
        "200〜500Hz を削って、抜けを良くする。",
        Equalizer(
            mode=MODE_GRAPHIC,
            highpass=40,
            graphic=(0.0, 0.0, -1.0, -3.0, -2.0, 0.0, 1.0, 1.0, 0.0, 0.0),
        ),
    ),
    (
        "キツさを抑える",
        "耳に刺さる 2〜8kHz を落とす。長く流す BGM 向け。",
        Equalizer(
            mode=MODE_GRAPHIC,
            graphic=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -2.0, -3.0, -2.0, -1.0),
        ),
    ),
    (
        "遠くで鳴らす",
        "低域と高域を落として、環境音として馴染ませる。",
        Equalizer(
            mode=MODE_GRAPHIC,
            highpass=80,
            graphic=(0.0, -3.0, -2.0, 0.0, 0.0, 0.0, -1.0, -3.0, -5.0, -6.0),
        ),
    ),
)
