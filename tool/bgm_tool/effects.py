# -*- coding: utf-8 -*-
"""エフェクト（残響・音圧・速さ・高さ・ペダル系・繋ぎ替え）と、それを ffmpeg のフィルタにする処理。

**イコライザ（`equalizer.py`）と分けてある理由。** EQ は「帯域ごとの音量」だけを
触るもので、長さも時間軸も変えない。ここに入れるものはそれぞれ性質が違う:

* **残響 (aecho)** … 音を伸ばす。曲の終わりに尾を引く
* **速さ (atempo)** … **曲の長さが変わる**。カタログの長さを測り直す必要がある
* **高さ (asetrate)** … 半音単位。速さが変わらないよう `atempo` で戻す
* **音圧・歪み・アンプ・ブースター・コーラス・フランジャー・フェイザー・トレモロ・
  ビブラート・ディレイ・スライサー・ロータリー・残響** … ギターの
  ペダルボードに相当するもの。どれも長さは変えない（残響とディレイだけ尾を引く）

**ペダル系は「ボード（`Chain`）に挿した実体（`Node`）」として持つ。** 実機の
ペダルボードと同じ発想 — パレットは「買える種類」の一覧で、ボードへ挿した
分だけ鳴る。**同じ種類を何個でも重ねがけできる**（歪み→アンプの2段掛け等）。
挿した箱ひとつひとつが自分の量・種類・つまみ（`Node.params`）を持つので、
同じ種類を2つ挿しても別々の設定にできる。値の範囲・既定値・表示名は
`PEDAL_PARAM_SPECS` に集約してあり、正規化・保存・画面の3つがここだけを見る
（種類を増やすたびに3か所を直す事故を避けるため）。

**同梱の ffmpeg で動くものだけを使う。** BtbN の LGPL 共有ビルドを配っているので、
GPL 側にしか無いもの（`rubberband` など）は使えない。ここに出てくるフィルタは
すべて libavfilter 標準（`chorus`/`flanger`/`aphaser`/`tremolo`/`vibrato`/
`asoftclip`/`treble`/`bass`/`equalizer`/`aecho`/`apulsator`/`acompressor`）で
LGPL ビルドに入っている（`tests/test_effects.py` が実際に通して確かめている）。

**やりすぎない値にしてある。** BGM は長く流れるもので、掛けすぎたエフェクトは
1 周目には気づかなくても 3 周目には耳につく。0〜100 の目盛りは
「100 でも実用の範囲に収まる」ように振ってある。

UI からは独立（フィルタ文字列を作るところまでが責務）。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Optional, Tuple

#: 残響の種類。**「掛けない」はボードに挿さない事で表す** ので、ここには
#: 実際に選べる3つだけを持つ（昔あった REVERB_OFF は板が生まれる前の名残で、
#: 旧形式の保存データを読むときの判定にだけ使う）。
REVERB_OFF = "off"
REVERB_ROOM = "room"
REVERB_HALL = "hall"
REVERB_PLATE = "plate"
REVERB_VARIANTS = (REVERB_ROOM, REVERB_HALL, REVERB_PLATE)

#: 残響の種類ごとの (遅れ[ms], 減衰の最大値)。**遅れが長いほど広い場所に聞こえる。**
#: PLATE は金属板のリバーブ・ユニットを模したもの — 部屋/ホールより遅れを短く
#: 密にして、響きよりも「質感」が立つようにしてある。
REVERB_TAPS = {
    REVERB_ROOM: ((35, 0.25), (55, 0.15)),
    REVERB_HALL: ((70, 0.35), (110, 0.25), (170, 0.15)),
    REVERB_PLATE: ((15, 0.2), (25, 0.25), (38, 0.2), (52, 0.15)),
}
REVERB_KIND_LABELS = {REVERB_ROOM: "部屋", REVERB_HALL: "ホール", REVERB_PLATE: "プレート"}

#: 速さの範囲（1.0 が原曲）。`atempo` 1 段の範囲は 0.5〜2.0 だが、
#: それを跨ぐぶんは段を分けて掛ける（`_atempo_parts`）。
MIN_SPEED = 0.5
MAX_SPEED = 2.0

#: 高さの範囲（半音）。±12 で 1 オクターブ。
MAX_PITCH = 12.0

#: 0〜100 の目盛りを使うもの（量・つまみ全般）。
MAX_AMOUNT = 100.0

#: これ未満は「掛けない」と見なす。つまみの端で 0.4 が残っても段を増やさない。
AMOUNT_EPSILON = 0.5
SPEED_EPSILON = 0.005
PITCH_EPSILON = 0.01

#: 追加つまみ（RATE/LEVEL/アタック/レゾナンス/マニュアル/TIME/出力音量 等、
#: 0〜100・既定 50）の中心値。**50 で「ちょうど良い」既定になるよう振ってある。**
TRIM_DEFAULT = 50.0
TRIM_MIN_MULT = 0.4
TRIM_MAX_MULT = 1.6


def _trim_multiplier(rate: float) -> float:
    return TRIM_MIN_MULT + (TRIM_MAX_MULT - TRIM_MIN_MULT) * (rate / MAX_AMOUNT)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(float(value), high))


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


#: 高さを変えるときに一度そろえる標本化周波数。
#:
#: `asetrate` は「この標本化周波数だったことにする」フィルタなので、**具体的な
#: 数値が要る**（入力の値を指す変数が無い）。素材によって 44.1k / 48k / 22.05k と
#: まちまちなので、先に `aresample` でそろえてから掛ける。
PITCH_BASE_RATE = 44100

# --- ペダル系の種類（歪み・アンプ・ブースター・コーラス・フランジャー・
#     フェイザー・トレモロ・ビブラート・ディレイ・スライサー・ロータリー） ---

DISTORTION_WARM = "warm"
DISTORTION_HARD = "hard"
DISTORTION_FUZZ = "fuzz"
#: GX-100 の BOOSTER/OVERDRIVE(9)/X OVERDRIVE/DISTORTION(7+1)/METAL DISTORTION(4)/
#: FUZZ(3) を「asoftclip の曲線 + 駆動量 + 潰れやすさ」の組み合わせで近似した種類。
#: **実機のクローンではない** — 9種類ある asoftclip の曲線（tanh/atan/cubic/exp/
#: alg/quintic/sin/erf/hard）を「軽いブースト→スクリーマー系→クランチ→
#: ディストーション→メタル→ファズ」の順に強さで割り振り、名前は GX-100 の
#: 呼び名に寄せてある。ベース(bass)向けの同名エフェクトは中身が同じ曲線
#: なので別種類にはしていない（曲を選ばず使える）。
#: **AIRD PREAMP（アンプ系）は `amp` へ分離してある**（歪みとアンプは別の箱）。
DISTORTION_NATURAL_OD = "natural_od"
DISTORTION_BLUES_OD = "blues_od"
DISTORTION_OD1 = "od1"
DISTORTION_SD1 = "sd1"
DISTORTION_CRUNCH = "crunch"
DISTORTION_SCREAMER = "screamer"
DISTORTION_TURBO_OD = "turbo_od"
DISTORTION_TRANSPARENT_OD = "transparent_od"
DISTORTION_ADAPTIVE_OD = "adaptive_od"
DISTORTION_DIST = "dist"
DISTORTION_DS1 = "ds1"
DISTORTION_A_DIST = "a_dist"
DISTORTION_FAT_DS = "fat_ds"
DISTORTION_LEAD_DS = "lead_ds"
DISTORTION_RAT = "rat"
DISTORTION_GUV_DS = "guv_ds"
DISTORTION_DIST_PLUS = "dist_plus"
DISTORTION_METAL_ZONE = "metal_zone"
DISTORTION_HM2 = "hm2"
DISTORTION_METAL_CORE = "metal_core"
DISTORTION_OCT_FUZZ = "oct_fuzz"
DISTORTION_CLASSIC_FUZZ = "classic_fuzz"
DISTORTION_MUFF_FUZZ = "muff_fuzz"
DISTORTION_KINDS = (
    DISTORTION_WARM, DISTORTION_HARD, DISTORTION_FUZZ,
    DISTORTION_NATURAL_OD, DISTORTION_BLUES_OD, DISTORTION_OD1, DISTORTION_SD1,
    DISTORTION_CRUNCH, DISTORTION_SCREAMER, DISTORTION_TURBO_OD,
    DISTORTION_TRANSPARENT_OD, DISTORTION_ADAPTIVE_OD,
    DISTORTION_DIST, DISTORTION_DS1, DISTORTION_A_DIST, DISTORTION_FAT_DS,
    DISTORTION_LEAD_DS, DISTORTION_RAT, DISTORTION_GUV_DS, DISTORTION_DIST_PLUS,
    DISTORTION_METAL_ZONE, DISTORTION_HM2, DISTORTION_METAL_CORE,
    DISTORTION_OCT_FUZZ, DISTORTION_CLASSIC_FUZZ, DISTORTION_MUFF_FUZZ,
)
#: 画面と要約の両方で使う表示名（1か所にまとめて二重管理を避ける）。
DISTORTION_KIND_LABELS = {
    DISTORTION_WARM: "ウォーム", DISTORTION_HARD: "ハード", DISTORTION_FUZZ: "ファズ",
    DISTORTION_NATURAL_OD: "ナチュラルOD", DISTORTION_BLUES_OD: "ブルースOD",
    DISTORTION_OD1: "OD-1", DISTORTION_SD1: "SD-1", DISTORTION_CRUNCH: "クランチ",
    DISTORTION_SCREAMER: "スクリーマー", DISTORTION_TURBO_OD: "ターボOD",
    DISTORTION_TRANSPARENT_OD: "トランスペアレントOD", DISTORTION_ADAPTIVE_OD: "アダプティブOD",
    DISTORTION_DIST: "ディスト", DISTORTION_DS1: "DS-1", DISTORTION_A_DIST: "Aディスト",
    DISTORTION_FAT_DS: "ファットディスト", DISTORTION_LEAD_DS: "リードディスト",
    DISTORTION_RAT: "ラット", DISTORTION_GUV_DS: "ガヴァナー", DISTORTION_DIST_PLUS: "ディスト+",
    DISTORTION_METAL_ZONE: "メタルゾーン", DISTORTION_HM2: "HM-2",
    DISTORTION_METAL_CORE: "メタルコア", DISTORTION_OCT_FUZZ: "オクターブファズ",
    DISTORTION_CLASSIC_FUZZ: "60'sファズ", DISTORTION_MUFF_FUZZ: "マフファズ",
}
#: type: asoftclip の softclip 種別。drive_db: 掛ける前段のブースト上限。
#: threshold_floor: 量 100 で threshold がどこまで下がるか（低いほど強く潰れる）。
_DISTORTION_SPECS = {
    DISTORTION_WARM: {"type": "tanh", "drive_db": 10.0, "threshold_floor": 0.5},
    DISTORTION_HARD: {"type": "hard", "drive_db": 16.0, "threshold_floor": 0.15},
    DISTORTION_FUZZ: {"type": "alg", "drive_db": 20.0, "threshold_floor": 0.1},
    DISTORTION_NATURAL_OD: {"type": "tanh", "drive_db": 7.0, "threshold_floor": 0.6},
    DISTORTION_BLUES_OD: {"type": "tanh", "drive_db": 9.0, "threshold_floor": 0.55},
    DISTORTION_OD1: {"type": "sin", "drive_db": 11.0, "threshold_floor": 0.45},
    DISTORTION_SD1: {"type": "quintic", "drive_db": 12.0, "threshold_floor": 0.4},
    DISTORTION_CRUNCH: {"type": "cubic", "drive_db": 13.0, "threshold_floor": 0.4},
    DISTORTION_SCREAMER: {"type": "atan", "drive_db": 12.0, "threshold_floor": 0.42},
    DISTORTION_TURBO_OD: {"type": "tanh", "drive_db": 14.0, "threshold_floor": 0.35},
    DISTORTION_TRANSPARENT_OD: {"type": "erf", "drive_db": 10.0, "threshold_floor": 0.5},
    DISTORTION_ADAPTIVE_OD: {"type": "atan", "drive_db": 13.0, "threshold_floor": 0.4},
    DISTORTION_DIST: {"type": "hard", "drive_db": 17.0, "threshold_floor": 0.2},
    DISTORTION_DS1: {"type": "hard", "drive_db": 15.0, "threshold_floor": 0.25},
    DISTORTION_A_DIST: {"type": "cubic", "drive_db": 16.0, "threshold_floor": 0.22},
    DISTORTION_FAT_DS: {"type": "tanh", "drive_db": 18.0, "threshold_floor": 0.2},
    DISTORTION_LEAD_DS: {"type": "sin", "drive_db": 17.0, "threshold_floor": 0.18},
    DISTORTION_RAT: {"type": "quintic", "drive_db": 16.0, "threshold_floor": 0.22},
    DISTORTION_GUV_DS: {"type": "hard", "drive_db": 15.0, "threshold_floor": 0.25},
    DISTORTION_DIST_PLUS: {"type": "exp", "drive_db": 14.0, "threshold_floor": 0.3},
    DISTORTION_METAL_ZONE: {"type": "hard", "drive_db": 22.0, "threshold_floor": 0.1},
    DISTORTION_HM2: {"type": "hard", "drive_db": 24.0, "threshold_floor": 0.08},
    DISTORTION_METAL_CORE: {"type": "alg", "drive_db": 23.0, "threshold_floor": 0.1},
    DISTORTION_OCT_FUZZ: {"type": "alg", "drive_db": 21.0, "threshold_floor": 0.12},
    DISTORTION_CLASSIC_FUZZ: {"type": "alg", "drive_db": 19.0, "threshold_floor": 0.15},
    DISTORTION_MUFF_FUZZ: {"type": "alg", "drive_db": 22.0, "threshold_floor": 0.08},
}

#: アンプ・プリアンプ（AIRD PREAMP 相当）。実測インパルスレスポンスが要る
#: 本格モデリングは同梱ffmpegの汎用フィルタでは組めないので、**歪みの音色
#: プリセット + 「チューブ⇔デジタル」のキャラクターつまみ**として近似する
#: （LEVEL/GAIN SW/SP TYPE/MIC 等は再現しない）。歪みと分けてあるのは、
#: 実機のペダル+アンプの2段掛けと同じ組み方をボード上で再現するため。
AMP_TRANSPARENT = "transparent"
AMP_NATURAL = "natural"
AMP_BOUTIQUE = "boutique"
AMP_SUPREME = "supreme"
AMP_MAXIMUM = "maximum"
AMP_JUGGERNAUT = "juggernaut"
AMP_KINDS = (AMP_TRANSPARENT, AMP_NATURAL, AMP_BOUTIQUE, AMP_SUPREME, AMP_MAXIMUM, AMP_JUGGERNAUT)
AMP_KIND_LABELS = {
    AMP_TRANSPARENT: "トランスペアレント", AMP_NATURAL: "ナチュラル", AMP_BOUTIQUE: "ブティック",
    AMP_SUPREME: "シュプリーム", AMP_MAXIMUM: "マキシマム", AMP_JUGGERNAUT: "ジャガーノート",
}
_AMP_SPECS = {
    AMP_TRANSPARENT: {"type": "erf", "drive_db": 6.0, "threshold_floor": 0.65},
    AMP_NATURAL: {"type": "tanh", "drive_db": 8.0, "threshold_floor": 0.6},
    AMP_BOUTIQUE: {"type": "atan", "drive_db": 11.0, "threshold_floor": 0.45},
    AMP_SUPREME: {"type": "cubic", "drive_db": 13.0, "threshold_floor": 0.38},
    AMP_MAXIMUM: {"type": "hard", "drive_db": 19.0, "threshold_floor": 0.2},
    AMP_JUGGERNAUT: {"type": "hard", "drive_db": 25.0, "threshold_floor": 0.07},
}

#: ブースター（GX-100 の各種 BOOSTER 相当）。歪ませず音量だけ持ち上げる
#: エフェクトなので `asoftclip` は使わず `volume` + 帯域を軽く傾けるだけ。
BOOSTER_CLEAN = "clean"
BOOSTER_TREBLE = "treble"
BOOSTER_MID = "mid"
BOOSTER_BASS = "bass"
BOOSTER_KINDS = (BOOSTER_CLEAN, BOOSTER_TREBLE, BOOSTER_MID, BOOSTER_BASS)
BOOSTER_KIND_LABELS = {
    BOOSTER_CLEAN: "クリーン", BOOSTER_TREBLE: "トレブル", BOOSTER_MID: "ミッド", BOOSTER_BASS: "ベース",
}
#: gain_db_max: 量 100 での持ち上げ幅。tilt: (帯域, 中心Hz, その帯域の最大dB) か None。
_BOOSTER_SPECS = {
    BOOSTER_CLEAN: {"gain_db_max": 10.0, "tilt": None},
    BOOSTER_TREBLE: {"gain_db_max": 8.0, "tilt": ("treble", 2500, 6.0)},
    BOOSTER_MID: {"gain_db_max": 8.0, "tilt": ("mid", 800, 6.0)},
    BOOSTER_BASS: {"gain_db_max": 8.0, "tilt": ("bass", 150, 6.0)},
}

CHORUS_LIGHT = "light"
CHORUS_DEEP = "deep"
CHORUS_RICH = "rich"
CHORUS_KINDS = (CHORUS_LIGHT, CHORUS_DEEP, CHORUS_RICH)
CHORUS_KIND_LABELS = {CHORUS_LIGHT: "浅め", CHORUS_DEEP: "深め", CHORUS_RICH: "リッチ"}
#: delays[ms] / speeds[Hz] は種類で固定（RATE つまみで倍率を掛ける）。
#: depth_max/decay_max を量で線形に掛ける。
_CHORUS_SPECS = {
    CHORUS_LIGHT: {"delays": (35,), "speeds": (0.3,), "depth_max": (3.0,), "decay_max": (0.35,)},
    CHORUS_DEEP: {
        "delays": (35, 50),
        "speeds": (0.2, 0.35),
        "depth_max": (4.0, 5.0),
        "decay_max": (0.4, 0.35),
    },
    # RICH は3声。声を足すほど分厚くなるが、ここまでで十分実用的な重さになる。
    CHORUS_RICH: {
        "delays": (30, 45, 60),
        "speeds": (0.15, 0.25, 0.35),
        "depth_max": (3.0, 4.0, 5.0),
        "decay_max": (0.3, 0.35, 0.3),
    },
}

FLANGER_CLASSIC = "classic"
FLANGER_JET = "jet"
FLANGER_VINTAGE = "vintage"
#: PRIME FLANGER（GX-100 の上位版。TURBO・SEPARATION 等の細かいつまみは
#: 持たないので、それらを最初から強めに盛った「深いフランジャー」として近似。
FLANGER_PRIME = "prime"
FLANGER_KINDS = (FLANGER_CLASSIC, FLANGER_JET, FLANGER_VINTAGE, FLANGER_PRIME)
FLANGER_KIND_LABELS = {
    FLANGER_CLASSIC: "定番", FLANGER_JET: "ジェット", FLANGER_VINTAGE: "ビンテージ",
    FLANGER_PRIME: "プライム(深め)",
}
_FLANGER_SPECS = {
    FLANGER_CLASSIC: {
        "delay": 0.0, "speed": 0.5, "shape": "sinusoidal",
        "depth_max": 3.0, "width_max": 60.0, "regen_max": 20.0,
    },
    FLANGER_JET: {
        "delay": 1.0, "speed": 2.0, "shape": "triangular",
        "depth_max": 6.0, "width_max": 90.0, "regen_max": 45.0,
    },
    FLANGER_VINTAGE: {
        "delay": 0.0, "speed": 0.25, "shape": "sinusoidal",
        "depth_max": 2.5, "width_max": 50.0, "regen_max": 15.0,
    },
    FLANGER_PRIME: {
        "delay": 0.5, "speed": 0.4, "shape": "sinusoidal",
        "depth_max": 7.0, "width_max": 95.0, "regen_max": 55.0,
    },
}

PHASER_SLOW = "slow"
PHASER_FAST = "fast"
PHASER_VINTAGE = "vintage"
#: PRIME PHASER（GX-100 の上位版。STAGE 数の違いは aphaser に無いので、
#: 段数が多いほど深くなる効きの傾向を decay で近似。
PHASER_PRIME = "prime"
PHASER_KINDS = (PHASER_SLOW, PHASER_FAST, PHASER_VINTAGE, PHASER_PRIME)
PHASER_KIND_LABELS = {
    PHASER_SLOW: "ゆっくり", PHASER_FAST: "速め", PHASER_VINTAGE: "ビンテージ",
    PHASER_PRIME: "プライム(深め)",
}
_PHASER_SPECS = {
    PHASER_SLOW: {"speed": 0.3, "type": "sinusoidal", "decay_max": 0.6},
    PHASER_FAST: {"speed": 1.2, "type": "triangular", "decay_max": 0.8},
    PHASER_VINTAGE: {"speed": 0.5, "type": "sinusoidal", "decay_max": 0.5},
    PHASER_PRIME: {"speed": 0.4, "type": "sinusoidal", "decay_max": 0.92},
}

TREMOLO_SOFT = "soft"
TREMOLO_CHOPPY = "choppy"
TREMOLO_HARSH = "harsh"
TREMOLO_KINDS = (TREMOLO_SOFT, TREMOLO_CHOPPY, TREMOLO_HARSH)
TREMOLO_KIND_LABELS = {TREMOLO_SOFT: "なめらか", TREMOLO_CHOPPY: "刻み", TREMOLO_HARSH: "激しめ"}
_TREMOLO_SPECS = {
    TREMOLO_SOFT: {"f": 3.0, "depth_max": 0.5},
    TREMOLO_CHOPPY: {"f": 9.0, "depth_max": 0.9},
    TREMOLO_HARSH: {"f": 14.0, "depth_max": 1.0},
}

VIBRATO_GENTLE = "gentle"
VIBRATO_DEEP = "deep"
VIBRATO_KINDS = (VIBRATO_GENTLE, VIBRATO_DEEP)
VIBRATO_KIND_LABELS = {VIBRATO_GENTLE: "穏やか", VIBRATO_DEEP: "深め"}
#: トレモロ（音量の揺れ）と違い、こちらはピッチ（音の高さ）が揺れる。
_VIBRATO_SPECS = {
    VIBRATO_GENTLE: {"f_max": 4.0, "d_max": 0.15},
    VIBRATO_DEEP: {"f_max": 6.0, "d_max": 0.35},
}

DELAY_ANALOG = "analog"
DELAY_DIGITAL = "digital"
DELAY_AMBIENT = "ambient"
DELAY_KINDS = (DELAY_ANALOG, DELAY_DIGITAL, DELAY_AMBIENT)
DELAY_KIND_LABELS = {DELAY_ANALOG: "アナログ", DELAY_DIGITAL: "デジタル", DELAY_AMBIENT: "アンビエント"}
_DELAY_SPECS = {
    DELAY_ANALOG: {"taps": 5, "out_gain_bias": 0.9},
    DELAY_DIGITAL: {"taps": 7, "out_gain_bias": 1.0},
    DELAY_AMBIENT: {"taps": 10, "out_gain_bias": 0.8},
}
#: 間隔つまみ（TIME、0〜100）が対応する実際のミリ秒の範囲。
DELAY_TIME_MIN_MS = 50.0
DELAY_TIME_MAX_MS = 1200.0

SLICER_LIGHT = "light"
SLICER_HEAVY = "heavy"
SLICER_KINDS = (SLICER_LIGHT, SLICER_HEAVY)
SLICER_KIND_LABELS = {SLICER_LIGHT: "軽め", SLICER_HEAVY: "激しめ"}
_SLICER_SPECS = {
    SLICER_LIGHT: {"width": 1.2, "hz_max": 6.0},
    SLICER_HEAVY: {"width": 0.55, "hz_max": 10.0},
}

ROTARY_SLOW = "slow"
ROTARY_FAST = "fast"
ROTARY_KINDS = (ROTARY_SLOW, ROTARY_FAST)
ROTARY_KIND_LABELS = {ROTARY_SLOW: "遅い", ROTARY_FAST: "速い"}
_ROTARY_SPECS = {
    ROTARY_SLOW: {"trem_f": 1.0, "trem_depth_max": 0.35, "vib_f": 1.0, "vib_depth_max": 0.12},
    ROTARY_FAST: {"trem_f": 6.0, "trem_depth_max": 0.55, "vib_f": 6.0, "vib_depth_max": 0.2},
}

# --- ボードに挿せる種類とその表示名 -----------------------------------------

BOARD_KINDS = (
    "booster", "distortion", "amp", "compress", "chorus", "flanger", "phaser",
    "tremolo", "vibrato", "delay", "slicer", "rotary", "reverb",
)

BOARD_KIND_LABELS: Dict[str, str] = {
    "booster": "ブースター",
    "distortion": "歪み",
    "amp": "アンプ",
    "compress": "音圧",
    "chorus": "コーラス",
    "flanger": "フランジャー",
    "phaser": "フェイザー",
    "tremolo": "トレモロ",
    "vibrato": "ビブラート",
    "delay": "ディレイ",
    "slicer": "スライサー",
    "rotary": "ロータリー",
    "reverb": "残響",
}

#: 種類ごとのつまみ定義。**正規化・既定値・画面のスライダー生成の全部がここ
#: だけを見る。** (params キー, 表示名, 種類, 種類が "variant" のときの
#: (選べる値のタプル, 表示名の辞書))。
#: - "amount": 0〜100、既定 50（ボードへ挿した瞬間から聞こえるように）。
#: - "variant": 種類固有のプリセット名。
#: - "trim": 0〜100、既定 TRIM_DEFAULT（50 で「ちょうど良い」）。
#: - "bipolar": -50〜+50、既定 0。
#: - "zero": 0〜100、既定 0（残響の PREDELAY 等、「無い」が既定であるべきもの）。
PEDAL_PARAM_SPECS: Dict[str, Tuple[Tuple[str, str, str, Optional[tuple]], ...]] = {
    "booster": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (BOOSTER_KINDS, BOOSTER_KIND_LABELS)),
        ("boost", "音量ブースト", "zero", None),
        ("volume", "出力音量", "trim", None),
    ),
    "distortion": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (DISTORTION_KINDS, DISTORTION_KIND_LABELS)),
        ("tone", "音色", "bipolar", None),
        ("bottom", "低音", "bipolar", None),
        ("volume", "出力音量", "trim", None),
    ),
    "amp": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (AMP_KINDS, AMP_KIND_LABELS)),
        ("character", "キャラクター(チューブ⇔デジタル)", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "compress": (
        ("amount", "量", "amount", None),
        ("attack", "掛かる速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "chorus": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (CHORUS_KINDS, CHORUS_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "flanger": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (FLANGER_KINDS, FLANGER_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("resonance", "レゾナンス", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "phaser": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (PHASER_KINDS, PHASER_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("manual", "マニュアル", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "tremolo": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (TREMOLO_KINDS, TREMOLO_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "vibrato": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (VIBRATO_KINDS, VIBRATO_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "delay": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (DELAY_KINDS, DELAY_KIND_LABELS)),
        ("time", "間隔", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "slicer": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (SLICER_KINDS, SLICER_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "rotary": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (ROTARY_KINDS, ROTARY_KIND_LABELS)),
        ("rate", "速さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
    "reverb": (
        ("amount", "量", "amount", None),
        ("variant", "種類", "variant", (REVERB_VARIANTS, REVERB_KIND_LABELS)),
        ("predelay", "残響の間", "zero", None),
        ("time", "残響の長さ", "trim", None),
        ("volume", "出力音量", "trim", None),
    ),
}


def _default_param_value(param_type: str, choices: Optional[tuple]):
    if param_type == "variant":
        options, _labels = choices
        return options[0]
    if param_type == "bipolar":
        return 0.0
    if param_type == "amount":
        return 50.0
    if param_type == "zero":
        return 0.0
    return TRIM_DEFAULT  # trim


def _build_default_params() -> Dict[str, Dict[str, object]]:
    result = {}
    for kind, specs in PEDAL_PARAM_SPECS.items():
        result[kind] = {
            key: _default_param_value(param_type, choices) for key, _label, param_type, choices in specs
        }
    return result


_DEFAULT_PARAMS = _build_default_params()


def default_params(kind: str) -> Dict[str, object]:
    """その種類の既定値（すべてのつまみが埋まった辞書）。"""
    return dict(_DEFAULT_PARAMS[kind])


def _normalize_params(kind: str, params: dict) -> Dict[str, object]:
    result = {}
    for key, _label, param_type, choices in PEDAL_PARAM_SPECS[kind]:
        value = params.get(key)
        if param_type == "variant":
            options, _labels = choices
            result[key] = value if value in options else options[0]
        elif param_type == "bipolar":
            result[key] = clamp(_as_float(value, 0.0), -50.0, 50.0)
        else:  # amount / trim はどちらも 0〜100
            default = _default_param_value(param_type, choices)
            result[key] = clamp(_as_float(value, default), 0.0, MAX_AMOUNT)
    return result


def new_node_id() -> str:
    return uuid.uuid4().hex[:8]


# --- 繋ぎ替え（ペダルボード式の板） ------------------------------------------
#
# 板は「ボードに挿した実体（Node）」の並びで、各 Node が自分の量・種類・
# つまみ（params）を持つ。**同じ種類を何個でも重ねがけできる**（実機のペダル
# ボードで同じペダルを2台繋ぐのと同じ）。パレット側は `BOARD_KINDS` の一覧
# そのもの（挿しても減らない — 「買える種類のカタログ」）。

@dataclass(frozen=True)
class Node:
    """板の箱ひとつ。"""

    kind: str
    id: str = ""
    enabled: bool = True
    params: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "id": self.id, "enabled": bool(self.enabled),
            "params": dict(self.params),
        }

    @staticmethod
    def from_dict(raw) -> Optional["Node"]:
        if not isinstance(raw, dict):
            return None
        kind = raw.get("kind")
        if not isinstance(kind, str):
            return None
        node_id = raw.get("id")
        params_raw = raw.get("params")
        return Node(
            kind=kind,
            id=node_id if isinstance(node_id, str) else "",
            enabled=bool(raw.get("enabled", True)),
            params=params_raw if isinstance(params_raw, dict) else {},
        )


def new_node(kind: str, **overrides) -> Node:
    """パレットから挿す・プリセットを足すときの、既定値入りの新しい箱。"""
    params = default_params(kind)
    params.update(overrides)
    return _normalize_node(Node(kind=kind, params=params))


#: Chain = 外側が並列の段（枝）、内側がその枝の中の直列の並び。
Chain = Tuple[Tuple[Node, ...], ...]

#: 何も繋ぎ替えていない・何も挿していないときの板。**空。**
DEFAULT_CHAIN: Chain = ()


def _normalize_node(node) -> Optional[Node]:
    if not isinstance(node, Node) or node.kind not in BOARD_KINDS:
        return None
    params = node.params if isinstance(node.params, dict) else {}
    node_id = node.id if isinstance(node.id, str) and node.id else new_node_id()
    return Node(
        kind=node.kind, id=node_id, enabled=bool(node.enabled),
        params=_normalize_params(node.kind, params),
    )


def _normalize_chain(chain) -> Optional[Chain]:
    """壊れた/知らない形の板は諦めて None（＝空の既定に倒す）を返す。

    `equalizer.Equalizer.from_json` 等と同じ方針で、ここで例外を投げると
    DB に妙な値が 1 つ入っただけで曲が開けなくなる。**同じ種類が何個あっても
    構わない**（重ねがけできるようにしたので、昔と違って唯一性は求めない）。
    id が重複していれば新しく振り直して黙って直す。
    """
    if not chain:
        return None
    try:
        seen_ids = set()
        branches = []
        for branch in chain:
            nodes = []
            for node in branch:
                normalized_node = _normalize_node(node)
                if normalized_node is None:
                    return None
                if normalized_node.id in seen_ids:
                    normalized_node = replace(normalized_node, id=new_node_id())
                seen_ids.add(normalized_node.id)
                nodes.append(normalized_node)
            if nodes:
                branches.append(tuple(nodes))
        if not branches:
            return None
        return tuple(branches)
    except TypeError:
        return None


def _chain_to_list(chain: Optional[Chain]):
    if chain is None:
        return None
    return [[node.to_dict() for node in branch] for branch in chain]


def _chain_from_list(raw) -> Optional[Chain]:
    if not isinstance(raw, list) or not raw:
        return None
    branches = []
    for branch_raw in raw:
        if not isinstance(branch_raw, list):
            return None
        nodes = []
        for node_raw in branch_raw:
            node = Node.from_dict(node_raw)
            if node is None:
                return None
            nodes.append(node)
        branches.append(tuple(nodes))
    return tuple(branches)


def _atempo_parts(factor: float) -> List[str]:
    """`atempo` を必要なだけ分けて掛ける。

    1 段で扱えるのは 0.5〜2.0 倍まで。範囲を跨ぐときは 2 段に割る
    （4 倍なら 2 倍 × 2 倍）。ここが 1 段だけの実装だと、
    「速さ 2 倍 + 1 オクターブ下げ」のような組み合わせで ffmpeg に弾かれる。
    """
    if abs(factor - 1.0) < 1e-6:
        return []
    parts = []
    remaining = float(factor)
    # 端に貼り付いたまま抜けられない事故を避けるため、段数の上限を切る。
    for _ in range(8):
        if remaining > MAX_SPEED:
            parts.append(MAX_SPEED)
            remaining /= MAX_SPEED
        elif remaining < MIN_SPEED:
            parts.append(MIN_SPEED)
            remaining /= MIN_SPEED
        else:
            parts.append(remaining)
            break
    return [f"atempo={value:.6f}" for value in parts]


# --- ノードごとのフィルタ組み立て -------------------------------------------
#
# **すべて params 辞書だけを受け取る純粋な関数。** Node が板の上で何個
# あっても、自分の params しか見ないので独立に鳴らせる。「量が落ちる」と
# 言われたエフェクトのぶんは、末尾に共通の `volume=` を足して補正できるように
# してある（`_volume_filter_from`）。

def _volume_filter_from(params: dict) -> Optional[str]:
    """出力音量つまみ（既定 TRIM_DEFAULT=0dB、±12dB）。"""
    db = (clamp(params.get("volume", TRIM_DEFAULT), 0.0, MAX_AMOUNT) - TRIM_DEFAULT) / TRIM_DEFAULT * 12.0
    if abs(db) < 0.05:
        return None
    return f"volume={db:.2f}dB"


#: 音量ブーストつまみ（既定 0＝無し）が対応する上限。量（`amount`）が種類ごとの
#: 音色込みの持ち上げなのに対し、こちらは種類を問わず素の音量だけを追加で持ち上げる
#: （「もっと大きくしたいだけ」のときに使う）。
BOOSTER_BOOST_MAX_DB = 18.0


def _booster_filter(params: dict) -> str:
    spec = _BOOSTER_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    boost_db = clamp(params["boost"], 0.0, MAX_AMOUNT) / MAX_AMOUNT * BOOSTER_BOOST_MAX_DB
    parts = [f"volume={spec['gain_db_max'] * t + boost_db:.2f}dB"]
    tilt = spec["tilt"]
    if tilt:
        band, freq, max_db = tilt
        db = max_db * t
        if band == "mid":
            parts.append(f"equalizer=f={freq}:width_type=q:width=1.0:g={db:.2f}")
        else:
            parts.append(f"{band}=g={db:.2f}:f={freq}")
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _distortion_filter(params: dict) -> str:
    spec = _DISTORTION_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    drive_db = spec["drive_db"] * t
    # 量 0 で threshold=1（実質クリップしない）、100 で floor まで下げる。
    threshold = 1.0 - (1.0 - spec["threshold_floor"]) * t
    # 潰した分だけ聞こえる音量が落ちるので、量に応じて出力を持ち上げて補う。
    # 出力音量（既定 TRIM_DEFAULT）はその補正量そのものに掛かる倍率。
    level_mult = _trim_multiplier(params["volume"])
    output = clamp((1.0 + 0.4 * t) * level_mult, 0.5, 2.5)
    parts = [
        f"volume={drive_db:.2f}dB",
        f"asoftclip=type={spec['type']}:threshold={threshold:.4f}:output={output:.3f}",
    ]
    tone = params["tone"]
    if abs(tone) >= 0.5:
        parts.append(f"treble=g={tone / 50.0 * 10.0:.2f}:f=2500")
    bottom = params["bottom"]
    if abs(bottom) >= 0.5:
        parts.append(f"bass=g={bottom / 50.0 * 10.0:.2f}:f=150")
    return ",".join(parts)


def _amp_filter(params: dict) -> str:
    spec = _AMP_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    drive_db = spec["drive_db"] * t
    threshold = 1.0 - (1.0 - spec["threshold_floor"]) * t
    output = clamp(1.0 + 0.4 * t, 0.5, 2.5)
    # キャラクター（既定 TRIM_DEFAULT=中間）: 0でチューブ寄り（柔らかい・低音が
    # 太い）、100でデジタル寄り（タイト・高音が立つ・エッジが硬い）。
    # asoftclip の曲線そのものは種類で固定なので、帯域の傾きと threshold の
    # 締まりだけで軸を作る近似。
    c = (clamp(params["character"], 0.0, MAX_AMOUNT) - TRIM_DEFAULT) / TRIM_DEFAULT  # -1..+1
    threshold = clamp(threshold - max(c, 0.0) * 0.05, 0.05, 1.0)
    parts = [
        f"volume={drive_db:.2f}dB",
        f"asoftclip=type={spec['type']}:threshold={threshold:.4f}:output={output:.3f}",
        f"bass=g={-c * 4.0:.2f}:f=150",
        f"treble=g={c * 5.0:.2f}:f=2500",
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _compress_filter(params: dict) -> str:
    amount = params["amount"] / MAX_AMOUNT
    # しきい値は線形（ffmpeg の acompressor は dB を受け取らない）。
    threshold = 10.0 ** ((-10.0 - 14.0 * amount) / 20.0)
    ratio = 1.5 + 4.5 * amount
    makeup = 1.0 + 1.0 * amount
    attack = clamp(20.0 * _trim_multiplier(params["attack"]), 1.0, 100.0)
    parts = [
        f"acompressor=threshold={threshold:.6f}:ratio={ratio:.2f}"
        f":attack={attack:.1f}:release=250:makeup={makeup:.2f}"
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _chorus_filter(params: dict) -> str:
    spec = _CHORUS_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    # 出力音量（既定 TRIM_DEFAULT）は既定 50 で ×1.0 → 今までどおり 0.5。
    out_gain = clamp(0.5 * _trim_multiplier(params["volume"]), 0.1, 1.0)
    delays = "|".join(str(v) for v in spec["delays"])
    speeds = "|".join(f"{v * mult:.3f}" for v in spec["speeds"])
    depths = "|".join(f"{v * t:.3f}" for v in spec["depth_max"])
    decays = "|".join(f"{v * t:.3f}" for v in spec["decay_max"])
    return f"chorus=0.5:{out_gain:.3f}:{delays}:{decays}:{speeds}:{depths}"


def _flanger_filter(params: dict) -> str:
    spec = _FLANGER_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    speed = clamp(spec["speed"] * mult, 0.1, 10.0)
    regen = clamp(spec["regen_max"] * t * _trim_multiplier(params["resonance"]), 0.0, 95.0)
    parts = [
        f"flanger=delay={spec['delay']:.2f}:depth={spec['depth_max'] * t:.3f}"
        f":regen={regen:.3f}:width={spec['width_max'] * t:.3f}"
        f":speed={speed:.3f}:shape={spec['shape']}"
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _phaser_filter(params: dict) -> str:
    spec = _PHASER_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    speed = clamp(spec["speed"] * mult, 0.1, 2.0)
    delay = clamp(3.0 * _trim_multiplier(params["manual"]), 0.5, 5.0)
    parts = [
        f"aphaser=in_gain=0.6:out_gain=0.74:delay={delay:.3f}"
        f":decay={spec['decay_max'] * t:.3f}:speed={speed:.3f}:type={spec['type']}"
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _tremolo_filter(params: dict) -> str:
    spec = _TREMOLO_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    freq = clamp(spec["f"] * mult, 0.1, 20000.0)
    parts = [f"tremolo=f={freq:.2f}:d={spec['depth_max'] * t:.3f}"]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _vibrato_filter(params: dict) -> str:
    spec = _VIBRATO_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    freq = clamp(spec["f_max"] * mult, 0.1, 20000.0)
    parts = [f"vibrato=f={freq:.3f}:d={spec['d_max'] * t:.3f}"]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _delay_taps(params: dict) -> List[Tuple[float, float]]:
    """ディレイのタップ（間隔ms, 減衰）の列。

    `_delay_filter` と `Effects.tail_seconds` の両方がここを通る（1か所に
    まとめておかないと、弱い量で後ろのタップを打ち切ったときに
    `tail_seconds` の見積もりだけ古い本数のまま伸びて、実際より
    長く見積もる／短く見積もるのズレが起きる）。
    """
    spec = _DELAY_SPECS[params["variant"]]
    feedback = 0.15 + 0.6 * (params["amount"] / MAX_AMOUNT)
    time_ms = DELAY_TIME_MIN_MS + (DELAY_TIME_MAX_MS - DELAY_TIME_MIN_MS) * (
        clamp(params["time"], 0.0, MAX_AMOUNT) / MAX_AMOUNT
    )
    # **ffmpeg の aecho は decay が 0 だと弾く。** feedback が弱いと後ろの
    # タップは丸めで 0.0000 になるので、聞こえなくなった時点で打ち切る。
    taps = [
        (round(time_ms * i), decay)
        for i in range(1, spec["taps"] + 1)
        for decay in [round(feedback ** i, 4)]
        if decay > 0.0
    ]
    return taps or [(round(time_ms), max(round(feedback, 4), 0.0001))]


def _delay_filter(params: dict) -> str:
    spec = _DELAY_SPECS[params["variant"]]
    taps = _delay_taps(params)
    delays = "|".join(f"{d:.0f}" for d, _decay in taps)
    decays = "|".join(f"{decay:.4f}" for _d, decay in taps)
    total = sum(decay for _d, decay in taps)
    out_gain = clamp(spec["out_gain_bias"] / (1.0 + total), 0.2, 1.0)
    parts = [f"aecho=0.8:{out_gain:.3f}:{delays}:{decays}"]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _slicer_filter(params: dict) -> str:
    spec = _SLICER_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    hz = clamp(spec["hz_max"] * mult, 0.1, 50.0)
    # offset_l/offset_r を揃えて左右同位相にする（パンではなく音量の刻みだけ使う）。
    parts = [
        f"apulsator=mode=square:hz={hz:.3f}:width={spec['width']:.3f}"
        f":amount={t:.3f}:offset_l=0:offset_r=0"
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _rotary_filter(params: dict) -> str:
    spec = _ROTARY_SPECS[params["variant"]]
    t = params["amount"] / MAX_AMOUNT
    mult = _trim_multiplier(params["rate"])
    trem_f = clamp(spec["trem_f"] * mult, 0.1, 20000.0)
    vib_f = clamp(spec["vib_f"] * mult, 0.1, 20000.0)
    parts = [
        f"tremolo=f={trem_f:.3f}:d={spec['trem_depth_max'] * t:.3f}"
        f",vibrato=f={vib_f:.3f}:d={spec['vib_depth_max'] * t:.3f}"
    ]
    extra = _volume_filter_from(params)
    if extra:
        parts.append(extra)
    return ",".join(parts)


def _reverb_filter(params: dict) -> str:
    amount = params["amount"] / MAX_AMOUNT
    predelay = clamp(params["predelay"], 0.0, MAX_AMOUNT) / MAX_AMOUNT * 40.0
    time_mult = _trim_multiplier(params["time"])
    taps = REVERB_TAPS[params["variant"]]
    delays = "|".join(f"{delay * time_mult + predelay:.0f}" for delay, _ in taps)
    decays = "|".join(f"{decay * amount:.3f}" for _, decay in taps)
    # **出力を抑えて音量を保つ。** 反射を足したぶん振幅は増えるので、
    # そのまま出すと残響を上げるだけで音が大きくなる。出力音量つまみは
    # そのうえからさらに掛かる倍率。
    total = sum(decay * amount for _, decay in taps)
    out_gain = clamp(1.0 / (1.0 + total) * _trim_multiplier(params["volume"]), 0.2, 1.0)
    return f"aecho=0.8:{out_gain:.3f}:{delays}:{decays}"


#: 種類 → params からフィルタ文字列を作る関数。`Node._node_filter` が
#: ここだけを見る（種類を増やすたびに複数箇所を直す事故を避けるため）。
_FILTER_BUILDERS: Dict[str, Callable[[dict], str]] = {
    "booster": _booster_filter,
    "distortion": _distortion_filter,
    "amp": _amp_filter,
    "compress": _compress_filter,
    "chorus": _chorus_filter,
    "flanger": _flanger_filter,
    "phaser": _phaser_filter,
    "tremolo": _tremolo_filter,
    "vibrato": _vibrato_filter,
    "delay": _delay_filter,
    "slicer": _slicer_filter,
    "rotary": _rotary_filter,
    "reverb": _reverb_filter,
}


def _node_active(node: Node) -> bool:
    if not node.enabled:
        return False
    return _as_float(node.params.get("amount"), 0.0) >= AMOUNT_EPSILON


def _node_filter(node: Node) -> Optional[str]:
    if not _node_active(node):
        return None
    return _FILTER_BUILDERS[node.kind](node.params)


# --- 旧形式（板が生まれる前・種類ごとに1つだけだった時代）からの読み込み ------

#: 旧・歪みの種類のうち、今は `amp` へ分離したもの（歪みから探しても
#: 見つからなくなるので、読み込み時に付け替える）。
_LEGACY_AMP_DISTORTION_VARIANTS = {
    "amp_transparent": AMP_TRANSPARENT,
    "amp_natural": AMP_NATURAL,
    "amp_boutique": AMP_BOUTIQUE,
    "amp_supreme": AMP_SUPREME,
    "amp_maximum": AMP_MAXIMUM,
    "amp_juggernaut": AMP_JUGGERNAUT,
}


def _migrate_legacy(raw: dict) -> dict:
    """板より前の「種類ごとに1つだけ」形式を、ノードごとの params 形式へ
    組み替える。読めない値は既定値に倒すだけで、例外は投げない
    （`from_json` がここへ来る前に dict と分かっている前提）。
    """

    def g(key, default):
        return _as_float(raw.get(key), default)

    def s(key, default):
        value = raw.get(key, default)
        return value if isinstance(value, str) else default

    distortion_variant = s("distortion_kind", DISTORTION_WARM)
    amp_variant = _LEGACY_AMP_DISTORTION_VARIANTS.get(distortion_variant)
    distortion_actual_kind = "amp" if amp_variant else "distortion"

    params_by_kind = {
        "amp": {
            "amount": g("distortion", 0.0), "variant": amp_variant or AMP_NATURAL,
            "character": TRIM_DEFAULT, "volume": g("distortion_level", TRIM_DEFAULT),
        },
        "distortion": {
            "amount": g("distortion", 0.0), "variant": distortion_variant,
            "tone": g("distortion_tone", 0.0), "bottom": g("distortion_bottom", 0.0),
            "volume": g("distortion_level", TRIM_DEFAULT),
        },
        "compress": {"amount": g("compress", 0.0), "attack": g("compress_attack", TRIM_DEFAULT)},
        "chorus": {
            "amount": g("chorus", 0.0), "variant": s("chorus_kind", CHORUS_LIGHT),
            "rate": g("chorus_rate", TRIM_DEFAULT), "volume": g("chorus_level", TRIM_DEFAULT),
        },
        "flanger": {
            "amount": g("flanger", 0.0), "variant": s("flanger_kind", FLANGER_CLASSIC),
            "rate": g("flanger_rate", TRIM_DEFAULT), "resonance": g("flanger_resonance", TRIM_DEFAULT),
        },
        "phaser": {
            "amount": g("phaser", 0.0), "variant": s("phaser_kind", PHASER_SLOW),
            "rate": g("phaser_rate", TRIM_DEFAULT), "manual": g("phaser_manual", TRIM_DEFAULT),
        },
        "tremolo": {
            "amount": g("tremolo", 0.0), "variant": s("tremolo_kind", TREMOLO_SOFT),
            "rate": g("tremolo_rate", TRIM_DEFAULT),
        },
        "vibrato": {
            "amount": g("vibrato", 0.0), "variant": s("vibrato_kind", VIBRATO_GENTLE),
            "rate": g("vibrato_rate", TRIM_DEFAULT),
        },
        "delay": {
            "amount": g("delay", 0.0), "variant": s("delay_kind", DELAY_DIGITAL),
            "time": g("delay_time", TRIM_DEFAULT),
        },
        "slicer": {
            "amount": g("slicer", 0.0), "variant": s("slicer_kind", SLICER_LIGHT),
            "rate": g("slicer_rate", TRIM_DEFAULT),
        },
        "rotary": {
            "amount": g("rotary", 0.0), "variant": s("rotary_kind", ROTARY_SLOW),
            "rate": g("rotary_rate", TRIM_DEFAULT),
        },
        "reverb": {
            "amount": g("reverb_amount", 0.0), "variant": s("reverb", REVERB_ROOM),
            "predelay": g("reverb_predelay", 0.0), "time": g("reverb_time", TRIM_DEFAULT),
        },
    }

    migrated: dict = {"speed": raw.get("speed", 1.0), "pitch": raw.get("pitch", 0.0)}
    board_raw = raw.get("board")
    branches = []
    if isinstance(board_raw, list):
        for branch_raw in board_raw:
            if not isinstance(branch_raw, list):
                continue
            new_branch = []
            for node_raw in branch_raw:
                if not isinstance(node_raw, dict):
                    continue
                kind = node_raw.get("kind")
                if kind == "distortion":
                    kind = distortion_actual_kind
                params = params_by_kind.get(kind)
                if params is None:
                    continue
                new_branch.append({"kind": kind, "enabled": node_raw.get("enabled", True), "params": params})
            if new_branch:
                branches.append(new_branch)
    if branches:
        migrated["board"] = branches
    return migrated


@dataclass(frozen=True)
class Effects:
    """曲ごとのエフェクト。区間やフェードと同じく非破壊で、生成のたびに掛け直す。

    **速さ・高さだけが単独の値で、それ以外は全部ボード（`board`）の中。**
    量圧・歪み・アンプ・ブースター・残響…は板に挿した `Node` が自分の
    params を持つので、同じ種類を何個重ねても構わない。
    """

    #: 速さ（1.0 が原曲）。**曲の長さが変わる。**
    speed: float = 1.0
    #: 高さ（半音）。速さは変えない。
    pitch: float = 0.0
    #: 繋ぎ替えた板。**None は「まだ何も挿していない」＝ 空。**
    board: Optional[Chain] = None

    # --- 正規化と検査 -------------------------------------------------------

    def normalized(self) -> "Effects":
        return Effects(
            speed=clamp(self.speed, MIN_SPEED, MAX_SPEED),
            pitch=clamp(self.pitch, -MAX_PITCH, MAX_PITCH),
            board=_normalize_chain(self.board) if self.board is not None else None,
        )

    def effective_board(self) -> Chain:
        """実際に使う板。None／壊れていれば空に倒す。いつ呼んでも安全。"""
        board = _normalize_chain(self.board) if self.board is not None else None
        return board if board is not None else DEFAULT_CHAIN

    def has_parallel_board(self) -> bool:
        """並列の段があるか。`audio._encode` がここで `-filter:a` と
        `-filter_complex` のどちらを使うか決める。"""
        return len(self.effective_board()) > 1

    def has_pedal_effects(self) -> bool:
        """ボードに挿してあって、実際に鳴っている箱がひとつでもあるか。"""
        return any(_node_active(node) for branch in self.effective_board() for node in branch)

    def changes_pitch(self) -> bool:
        return abs(clamp(self.pitch, -MAX_PITCH, MAX_PITCH)) >= PITCH_EPSILON

    def changes_speed(self) -> bool:
        return abs(clamp(self.speed, MIN_SPEED, MAX_SPEED) - 1.0) >= SPEED_EPSILON

    def is_active(self) -> bool:
        return self.changes_speed() or self.changes_pitch() or self.has_pedal_effects()

    def duration_scale(self) -> float:
        """加工後の長さが元の何倍になるか。

        **高さは長さを変えない**（`atempo` で戻しているため）。変えるのは速さだけ。
        """
        speed = clamp(self.speed, MIN_SPEED, MAX_SPEED)
        return 1.0 / speed if speed > 0 else 1.0

    def tail_seconds(self) -> float:
        """残響・ディレイが伸ばすぶんの見込み（秒）。長さの見積もりに足す。

        **重ねがけできるので、ボード上の全部の残響・ディレイのうち
        いちばん長いものだけを見る**（足し算にすると、どれかひとつ上げただけで
        見積もりが余計に伸びてループの継ぎ目が不自然になる）。
        """
        longest = 0.0
        for branch in self.effective_board():
            for node in branch:
                if not _node_active(node):
                    continue
                if node.kind == "reverb":
                    taps = REVERB_TAPS[node.params["variant"]]
                    longest_tap = max(delay for delay, _decay in taps)
                    mult = _trim_multiplier(node.params["time"])
                    t = (longest_tap * mult + node.params["predelay"] * 0.4) / 1000.0
                    longest = max(longest, t)
                elif node.kind == "delay":
                    taps = _delay_taps(node.params)
                    longest = max(longest, taps[-1][0] / 1000.0)
        return longest

    # --- ffmpeg -------------------------------------------------------------

    def time_filters(self) -> List[str]:
        """速さと高さ。**時間軸を変えるので、他のどれよりも先に掛ける。**

        フェードは「切り出したあとの長さ」を基準に位置を決めるので、
        速さを変えたあとの長さで測らないと掛かる場所がずれる。
        """
        settings = self.normalized()
        parts: List[str] = []
        ratio = 1.0
        if settings.changes_pitch():
            ratio = 2.0 ** (settings.pitch / 12.0)
            parts.append(f"aresample={PITCH_BASE_RATE}")
            parts.append(f"asetrate={int(round(PITCH_BASE_RATE * ratio))}")
            parts.append(f"aresample={PITCH_BASE_RATE}")
        # 高さを変えたぶんの速さの変化を打ち消しつつ、狙いの速さにする。
        parts.extend(_atempo_parts(settings.speed / ratio))
        return parts

    def _branch_filters(self, nodes: Tuple[Node, ...]) -> List[str]:
        return [f for f in (_node_filter(n) for n in nodes) if f]

    def sound_filters(self) -> List[str]:
        """音圧・ペダル系・残響をまとめた文字列リスト。
        **イコライザのあと、ラウドネス正規化より前**に掛ける。

        中身は**板（`board`）に挿してあるものだけ**。板が空なら何も返らない
        （繋いでいないペダルは鳴らない）。

        **並列の板があっても構わずすべて繋げた近似を返す。** 波形・スペクトルの
        プレビューや `AudioOptions.filter_chain()` の素通し文字列はここで足りる。
        実際に鳴らす・パックへ入れる経路（`audio._encode`）は
        `has_parallel_board()` で分かれ、並列があれば `board_graph()` を使う
        （並列を正しく混ぜるには `asplit`/`amix` の枝分かれた記法が要り、
        1本のフィルタ文字列では表せないため）。
        """
        settings = self.normalized()
        parts: List[str] = []
        for branch in settings.effective_board():
            parts.extend(settings._branch_filters(branch))
        return parts

    def board_graph(self, input_label: str) -> Tuple[List[str], str]:
        """`board` を `-filter_complex` の断片にする。

        並列（`asplit` して各枝へ、`amix` で混ぜ戻す）を正確に表せるのはここだけ。
        戻り値は (断片の並び, 出力のラベル)。何も掛からなければ空の並びと
        入力ラベルそのままを返す（呼び出し側は「何も繋がなかった」を
        「入力をそのまま次へ回す」として扱えばよい）。
        """
        settings = self.normalized()
        chain = settings.effective_board()
        branch_filters = [settings._branch_filters(branch) for branch in chain]

        if len(chain) <= 1:
            filters = branch_filters[0] if branch_filters else []
            if not filters:
                return [], input_label
            return [f"[{input_label}]{','.join(filters)}[board]"], "board"

        parts = [f"[{input_label}]asplit={len(chain)}" + "".join(f"[bi{i}]" for i in range(len(chain)))]
        outs = []
        for index, filters in enumerate(branch_filters):
            label = f"bo{index}"
            outs.append(label)
            if filters:
                parts.append(f"[bi{index}]{','.join(filters)}[{label}]")
            else:
                # 全部バイパスした枝でも、他の枝と合流できるようそのまま繋ぐ。
                parts.append(f"[bi{index}]anull[{label}]")
        parts.append(
            "".join(f"[{o}]" for o in outs)
            + f"amix=inputs={len(outs)}:duration=first:dropout_transition=0[board]"
        )
        return parts, "board"

    def filters(self) -> List[str]:
        """並べる場所が 2 つに分かれるので、まとめて欲しいときだけ使う。
        **並列の板がある場合の近似**は `sound_filters()` を参照。
        """
        return self.time_filters() + self.sound_filters()

    def filter_chain(self) -> str:
        return ",".join(self.filters())

    # --- 保存 ---------------------------------------------------------------

    def to_json(self) -> str:
        """DB に入れる形。掛けるものが無ければ空文字。

        **`board is not None` なら、全部バイパスしていても保存する。**
        `is_active()` だけで判定すると「板は組んだが全部オフにした」状態が
        「何も触っていない」と区別できなくなり、開き直すと板ごと消える。
        """
        settings = self.normalized()
        if not settings.is_active() and settings.board is None:
            return ""
        data = {"speed": round(settings.speed, 4), "pitch": round(settings.pitch, 2)}
        if settings.board is not None:
            data["board"] = _chain_to_list(settings.board)
        return json.dumps(data, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def from_json(text: Optional[str]) -> "Effects":
        """壊れた値でも落ちない。読めなければ「掛けない」に倒す。

        `equalizer.Equalizer.from_json` と同じ方針。ここで例外を投げると、
        DB に妙な値が 1 つ入っただけでプロジェクトごと開けなくなる。
        **板より前の保存形式（種類ごとに1つだけ）も読める**
        （`_migrate_legacy`）。
        """
        if not text:
            return Effects()
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                return Effects()
            if "distortion_kind" in raw or "reverb_amount" in raw:
                raw = _migrate_legacy(raw)
            return Effects(
                speed=float(raw.get("speed", 1.0)),
                pitch=float(raw.get("pitch", 0.0)),
                board=_chain_from_list(raw.get("board")) if "board" in raw else None,
            ).normalized()
        except (TypeError, ValueError, json.JSONDecodeError):
            return Effects()

    # --- 編集の補助 -----------------------------------------------------------

    def with_values(self, **values) -> "Effects":
        return replace(self, **values).normalized()

    def add_node(self, kind: str, **params) -> "Effects":
        """パレット・プリセットから新しい箱をボードの末尾へ足す。"""
        node = new_node(kind, **params)
        branches = list(self.effective_board())
        if branches:
            branches[-1] = branches[-1] + (node,)
        else:
            branches = [(node,)]
        return replace(self, board=tuple(branches)).normalized()

    def summary(self) -> str:
        """いま掛かっているものを一言で。画面と一覧の両方から使う。"""
        settings = self.normalized()
        parts = []
        if settings.changes_speed():
            parts.append(f"速さ×{settings.speed:.2f}")
        if settings.changes_pitch():
            parts.append(f"高さ{settings.pitch:+.1f}半音")
        for branch in settings.effective_board():
            for node in branch:
                if not _node_active(node):
                    continue
                label = BOARD_KIND_LABELS.get(node.kind, node.kind)
                amount = node.params.get("amount", 0.0)
                variant = node.params.get("variant")
                if variant is not None:
                    variant_spec = next(
                        spec for spec in PEDAL_PARAM_SPECS[node.kind] if spec[0] == "variant"
                    )
                    _options, labels_map = variant_spec[3]
                    variant_label = labels_map.get(variant, variant)
                    parts.append(f"{label}({variant_label} {amount:.0f})")
                else:
                    parts.append(f"{label}({amount:.0f})")
        return " / ".join(parts)


#: 押しやすいプリセット（速さ・高さだけ。ペダル系は `PEDAL_PRESETS` を参照）。
PRESETS: Tuple[Tuple[str, str, Callable[["Effects"], "Effects"]], ...] = (
    ("少しゆっくり", "速さを 0.9 倍に。高さは変わらない。", lambda e: replace(e, speed=0.9).normalized()),
    ("1音下げる", "高さを 2 半音下げる。速さは変わらない。", lambda e: replace(e, pitch=-2.0).normalized()),
)

#: ペダル系のプリセット。**ボードの末尾へ、指定した種類・値の箱を1個足す。**
#: （名前, 説明, 種類, params の上書き分）。他は `default_params()` で埋まる。
PEDAL_PRESETS: Tuple[Tuple[str, str, str, Dict[str, object]], ...] = (
    ("部屋の響き", "狭い場所で鳴らしたような残響。乾いた音源に馴染みを足す。",
     "reverb", {"amount": 45.0, "variant": REVERB_ROOM}),
    ("ホールの響き", "広い場所の残響。ゆっくりした曲・環境音向け。",
     "reverb", {"amount": 55.0, "variant": REVERB_HALL}),
    ("音圧を上げる", "静かなところを持ち上げて、遠くでも聞き取りやすくする。",
     "compress", {"amount": 60.0}),
    ("クリーンブースト", "歪ませずに音量だけ持ち上げる。他のペダルの前段に。",
     "booster", {"amount": 50.0, "variant": BOOSTER_CLEAN}),
    ("軽く歪ませる", "ウォーム系の歪みを控えめに。ロックっぽさを少し足す。",
     "distortion", {"amount": 35.0, "variant": DISTORTION_WARM}),
    ("がっつり歪ませる", "ハード系の歪みを強め。BGM というよりインパクト重視。",
     "distortion", {"amount": 70.0, "variant": DISTORTION_HARD}),
    ("分厚いファズ", "ファズ系を強めに。倍音たっぷりの過激な歪み。",
     "distortion", {"amount": 75.0, "variant": DISTORTION_FUZZ}),
    ("温かいチューブアンプ", "キャラクターをチューブ寄りにしたアンプ。",
     "amp", {"amount": 55.0, "variant": AMP_NATURAL, "character": 20.0}),
    ("硬いデジタルアンプ", "キャラクターをデジタル寄りにしたアンプ。タイトで硬質。",
     "amp", {"amount": 60.0, "variant": AMP_MAXIMUM, "character": 85.0}),
    ("厚みのあるコーラス", "深めのコーラスで音を分厚くする。",
     "chorus", {"amount": 50.0, "variant": CHORUS_DEEP}),
    ("3声のリッチなコーラス", "声を3つ重ねたコーラス。もっとも分厚い設定。",
     "chorus", {"amount": 55.0, "variant": CHORUS_RICH}),
    ("SF風フランジャー", "速く強くうねるフランジャー。個性づけ向け。",
     "flanger", {"amount": 65.0, "variant": FLANGER_JET}),
    ("ビンテージ・フランジャー", "アナログ機のような穏やかなうねり。",
     "flanger", {"amount": 50.0, "variant": FLANGER_VINTAGE}),
    ("ゆったりフェイザー", "穏やかに回転するような揺れ。環境音向け。",
     "phaser", {"amount": 45.0, "variant": PHASER_SLOW}),
    ("レトロなトレモロ", "音量を刻むように揺らす。ゲーム的な質感。",
     "tremolo", {"amount": 55.0, "variant": TREMOLO_CHOPPY}),
    ("穏やかなビブラート", "音程がわずかに揺れる。トレモロ（音量が揺れる）とは違う揺れ方。",
     "vibrato", {"amount": 40.0, "variant": VIBRATO_GENTLE}),
)


def apply_pedal_preset(effects_obj: Effects, kind: str, params: Dict[str, object]) -> Effects:
    return effects_obj.add_node(kind, **params)
