# -*- coding: utf-8 -*-
"""エフェクト（残響・音圧・速さ・高さ・ペダル系・繋ぎ替え）。

**フィルタ文字列は実際に ffmpeg へ通して確かめる。** 「LGPL ビルドに入って
いるはず」で済ませると、配ったあとで「エフェクトを掛けると生成に失敗する」
という形でしか分からない。同梱の ffmpeg が無い環境ではその分だけ飛ばす。

**板は空から始まる。** `Effects.add_node(kind, **params)` でボードの末尾へ
箱を1個足す（GX-100 のパレット/チェインと同じ発想）。**同じ種類を何個でも
重ねがけできる** — 箱ごとに自分の params（量・種類・つまみ・出力音量）を
持つので、同じ種類を2つ挿しても別々の値にできる。
"""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from helpers import IsolatedTestCase

from bgm_tool import audio, effects


class EffectsModelTest(IsolatedTestCase):
    def test_既定は何も掛けない(self):
        fx = effects.Effects()
        self.assertFalse(fx.is_active())
        self.assertEqual(fx.filters(), [])
        self.assertEqual(fx.to_json(), "")
        self.assertEqual(fx.summary(), "")

    def test_範囲外は弾かずに丸める(self):
        fx = effects.Effects(speed=9.0, pitch=-40.0).normalized()
        self.assertEqual(fx.speed, effects.MAX_SPEED)
        self.assertEqual(fx.pitch, -effects.MAX_PITCH)
        node = effects.new_node("compress", amount=500.0)
        self.assertEqual(node.params["amount"], effects.MAX_AMOUNT)
        node = effects.new_node("reverb", amount=-3.0)
        self.assertEqual(node.params["amount"], 0.0)

    def test_知らない種類は既定に倒す(self):
        node = effects.new_node("reverb", variant="洞窟")
        self.assertEqual(node.params["variant"], effects.REVERB_ROOM)

    def test_量が0なら残響は掛からない(self):
        fx = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=0.0)
        self.assertFalse(fx.has_pedal_effects())
        self.assertEqual(fx.sound_filters(), [])

    def test_速さだけが長さを変える(self):
        self.assertAlmostEqual(effects.Effects(speed=2.0).duration_scale(), 0.5)
        self.assertAlmostEqual(effects.Effects(speed=0.5).duration_scale(), 2.0)
        # 高さは atempo で戻すので長さは変わらない。
        self.assertAlmostEqual(effects.Effects(pitch=12).duration_scale(), 1.0)

    def test_残響は尾を引くぶんだけ長くなる(self):
        self.assertEqual(effects.Effects().tail_seconds(), 0.0)
        fx = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=50)
        self.assertAlmostEqual(fx.tail_seconds(), 0.17)

    def test_プリディレイを足すと尾がさらに伸びる(self):
        base = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=50)
        delayed = effects.Effects().add_node(
            "reverb", variant=effects.REVERB_HALL, amount=50, predelay=100
        )
        self.assertGreater(delayed.tail_seconds(), base.tail_seconds())

    def test_高さを変えると標本化周波数をそろえてから掛ける(self):
        parts = effects.Effects(pitch=12).time_filters()
        self.assertEqual(parts[0], f"aresample={effects.PITCH_BASE_RATE}")
        self.assertEqual(parts[1], f"asetrate={effects.PITCH_BASE_RATE * 2}")
        # 速さが変わらないよう atempo で戻している。
        self.assertIn("atempo=0.500000", parts)

    def test_atempoの範囲を跨ぐときは段に分ける(self):
        # 2 倍速 + 1 オクターブ下げ = 4 倍の atempo が要る（1 段では掛けられない）。
        parts = effects.Effects(speed=2.0, pitch=-12).time_filters()
        self.assertEqual([p for p in parts if p.startswith("atempo")],
                         ["atempo=2.000000", "atempo=2.000000"])

    def test_残響を上げても出力は抑えられる(self):
        weak = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=10).sound_filters()[0]
        strong = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=100).sound_filters()[0]
        weak_gain = float(weak.split(":")[1])
        strong_gain = float(strong.split(":")[1])
        self.assertLess(strong_gain, weak_gain)

    def test_音圧は上げるほど強く潰す(self):
        low = effects.Effects().add_node("compress", amount=20).sound_filters()[0]
        high = effects.Effects().add_node("compress", amount=100).sound_filters()[0]
        self.assertLess(
            float(low.split("ratio=")[1].split(":")[0]),
            float(high.split("ratio=")[1].split(":")[0]),
        )

    def test_保存と読み込みが往復する(self):
        fx = effects.Effects(speed=1.25, pitch=-3)
        fx = fx.add_node("booster", amount=40, variant=effects.BOOSTER_TREBLE, volume=60)
        fx = fx.add_node(
            "distortion", amount=35, variant=effects.DISTORTION_FUZZ,
            tone=15, bottom=-20, volume=60,
        )
        fx = fx.add_node("amp", amount=45, variant=effects.AMP_BOUTIQUE, character=70, volume=55)
        fx = fx.add_node("compress", amount=30, attack=80, volume=45)
        fx = fx.add_node("chorus", amount=20, variant=effects.CHORUS_RICH, rate=70, volume=35)
        fx = fx.add_node(
            "flanger", amount=15, variant=effects.FLANGER_VINTAGE, rate=30, resonance=75,
        )
        fx = fx.add_node("phaser", amount=25, variant=effects.PHASER_VINTAGE, rate=60, manual=45)
        fx = fx.add_node("tremolo", amount=45, variant=effects.TREMOLO_HARSH, rate=40)
        fx = fx.add_node("vibrato", amount=30, variant=effects.VIBRATO_DEEP, rate=55)
        fx = fx.add_node("delay", amount=20, variant=effects.DELAY_AMBIENT, time=70)
        fx = fx.add_node("slicer", amount=35, variant=effects.SLICER_HEAVY, rate=65)
        fx = fx.add_node("rotary", amount=25, variant=effects.ROTARY_FAST, rate=45)
        fx = fx.add_node("reverb", amount=40, variant=effects.REVERB_PLATE, predelay=20, time=65)
        self.assertEqual(effects.Effects.from_json(fx.to_json()), fx.normalized())

    def test_旧形式の保存データも読める(self):
        # 板が生まれる前の「種類ごとに1つだけ」の保存形式。アンプ系の歪みは
        # `amp` へ付け替わる（歪みから探しても見つからなくなるため）。
        import json

        legacy = {
            "reverb": "hall", "reverb_amount": 30.0, "reverb_predelay": 5.0, "reverb_time": 50.0,
            "compress": 20.0, "compress_attack": 50.0, "speed": 1.0, "pitch": 0.0,
            "distortion": 40.0, "distortion_kind": "amp_natural", "distortion_tone": 0.0,
            "distortion_level": 60.0, "distortion_bottom": 0.0,
            "board": [[{"kind": "reverb", "enabled": True}, {"kind": "distortion", "enabled": True},
                       {"kind": "compress", "enabled": False}]],
        }
        fx = effects.Effects.from_json(json.dumps(legacy))
        kinds = {n.kind for branch in fx.effective_board() for n in branch}
        self.assertEqual(kinds, {"reverb", "amp", "compress"})
        for branch in fx.effective_board():
            for node in branch:
                if node.kind == "amp":
                    self.assertEqual(node.params["variant"], effects.AMP_NATURAL)
                    self.assertAlmostEqual(node.params["amount"], 40.0)
                if node.kind == "compress":
                    self.assertFalse(node.enabled)

    def test_知らないペダルの種類は既定に倒す(self):
        for kind in ("distortion", "amp", "booster", "chorus", "flanger", "phaser",
                     "tremolo", "vibrato", "delay", "slicer", "rotary", "reverb"):
            node = effects.new_node(kind, variant="ありえない種類")
            self.assertEqual(node.params["variant"], effects.default_params(kind)["variant"], kind)

    def test_量が0ならペダル系は掛からない(self):
        fx = effects.Effects()
        for kind in effects.BOARD_KINDS:
            fx = fx.add_node(kind, amount=0)
        self.assertFalse(fx.has_pedal_effects())
        self.assertEqual(fx.sound_filters(), [])

    def test_ペダル系が掛かっていれば要約に出る(self):
        fx = effects.Effects().add_node("distortion", amount=40, variant=effects.DISTORTION_HARD)
        self.assertIn("歪み(ハード", fx.summary())

    def test_ビブラートが掛かっていれば要約に出る(self):
        fx = effects.Effects().add_node("vibrato", amount=30, variant=effects.VIBRATO_DEEP)
        self.assertIn("ビブラート(深め", fx.summary())

    def test_歪みは強くするほど閾値を下げる(self):
        weak = effects.Effects().add_node("distortion", amount=10).sound_filters()[0]
        strong = effects.Effects().add_node("distortion", amount=100).sound_filters()[0]
        weak_threshold = float(weak.split("threshold=")[1].split(":")[0])
        strong_threshold = float(strong.split("threshold=")[1].split(":")[0])
        self.assertLess(strong_threshold, weak_threshold)

    def test_歪みの音色つまみは中央だと何も足さない(self):
        fx = effects.Effects().add_node("distortion", amount=40, tone=0)
        self.assertNotIn("treble", fx.sound_filters()[0])

    def test_歪みの音色つまみを動かすとtrebleが足される(self):
        fx = effects.Effects().add_node("distortion", amount=40, tone=30)
        self.assertIn("treble", fx.sound_filters()[0])

    def test_RATEつまみは既定値50で今までどおりの速さになる(self):
        # 後から足したつまみなので、既定 50 は「掛けなかったのと同じ」でないと
        # 既存の曲の音が変わってしまう。
        default = effects.Effects().add_node("chorus", amount=40).sound_filters()[0]
        explicit_default = effects.Effects().add_node(
            "chorus", amount=40, rate=effects.TRIM_DEFAULT
        ).sound_filters()[0]
        self.assertEqual(default, explicit_default)

    def test_ATTACKつまみは既定値50で今までどおりの音圧になる(self):
        default = effects.Effects().add_node("compress", amount=40).sound_filters()[0]
        explicit_default = effects.Effects().add_node(
            "compress", amount=40, attack=effects.TRIM_DEFAULT
        ).sound_filters()[0]
        self.assertEqual(default, explicit_default)

    def test_ATTACKつまみを動かすと掛かり始めるまでの速さが変わる(self):
        slow = effects.Effects().add_node("compress", amount=40, attack=0).sound_filters()[0]
        fast = effects.Effects().add_node("compress", amount=40, attack=100).sound_filters()[0]
        slow_attack = float(slow.split("attack=")[1].split(":")[0])
        fast_attack = float(fast.split("attack=")[1].split(":")[0])
        self.assertLess(slow_attack, fast_attack)

    def test_出力音量つまみは既定値50で今までどおりの音量になる(self):
        # 歪み・コーラス以外（フランジャー等）にも共通で付いている出力音量。
        for kind in ("distortion", "chorus", "flanger", "phaser", "tremolo", "delay", "slicer", "rotary"):
            default = effects.Effects().add_node(kind, amount=40).sound_filters()[0]
            explicit = effects.Effects().add_node(
                kind, amount=40, volume=effects.TRIM_DEFAULT
            ).sound_filters()[0]
            self.assertEqual(default, explicit, kind)

    def test_出力音量つまみを動かすとvolumeフィルタが足される(self):
        # 歪み・コーラス・残響は自前の出力補正に混ぜ込むので `volume=` 単体では
        # 出ないが、それ以外（フランジャー等）は末尾に `volume=` が足される。
        for kind in ("flanger", "phaser", "tremolo", "vibrato", "delay", "slicer", "rotary", "compress"):
            low = effects.Effects().add_node(kind, amount=40, volume=0.0).sound_filters()[0]
            high = effects.Effects().add_node(kind, amount=40, volume=100.0).sound_filters()[0]
            self.assertNotEqual(low, high, kind)
            self.assertIn("volume=", high.split(",")[-1], kind)

    def test_歪みのBOTTOMつまみは中央だと何も足さない(self):
        fx = effects.Effects().add_node("distortion", amount=40, bottom=0)
        self.assertNotIn("bass", fx.sound_filters()[0])

    def test_歪みのBOTTOMつまみを動かすとbassが足される(self):
        fx = effects.Effects().add_node("distortion", amount=40, bottom=30)
        self.assertIn("bass", fx.sound_filters()[0])

    def test_コーラスの出力音量つまみを動かすと出力音量が変わる(self):
        low = effects.Effects().add_node("chorus", amount=40, volume=0).sound_filters()[0]
        high = effects.Effects().add_node("chorus", amount=40, volume=100).sound_filters()[0]
        # "chorus=in_gain:out_gain:..." の2番目が out_gain。
        low_out = float(low.split(":")[1])
        high_out = float(high.split(":")[1])
        self.assertLess(low_out, high_out)

    def test_フランジャーのレゾナンスを動かすとregenが変わる(self):
        low = effects.Effects().add_node("flanger", amount=40, resonance=0).sound_filters()[0]
        high = effects.Effects().add_node("flanger", amount=40, resonance=100).sound_filters()[0]
        low_regen = float(low.split("regen=")[1].split(":")[0])
        high_regen = float(high.split("regen=")[1].split(":")[0])
        self.assertLess(low_regen, high_regen)

    def test_フェイザーのマニュアルを動かすとdelayが変わる(self):
        low = effects.Effects().add_node("phaser", amount=40, manual=0).sound_filters()[0]
        high = effects.Effects().add_node("phaser", amount=40, manual=100).sound_filters()[0]
        low_delay = float(low.split("delay=")[1].split(":")[0])
        high_delay = float(high.split("delay=")[1].split(":")[0])
        self.assertLess(low_delay, high_delay)

    def test_残響のTIMEを動かすと尾の長さが変わる(self):
        short = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=50, time=0)
        long_ = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=50, time=100)
        self.assertLess(short.tail_seconds(), long_.tail_seconds())

    def test_RATEつまみを上げるとフランジャーの速さが上がる(self):
        slow = effects.Effects().add_node("flanger", amount=40, rate=0).sound_filters()[0]
        fast = effects.Effects().add_node("flanger", amount=40, rate=100).sound_filters()[0]
        slow_speed = float(slow.split("speed=")[1].split(":")[0])
        fast_speed = float(fast.split("speed=")[1].split(":")[0])
        self.assertLess(slow_speed, fast_speed)

    def test_トレモロのRATEを上げると周波数が上がる(self):
        slow = effects.Effects().add_node("tremolo", amount=40, rate=0).sound_filters()[0]
        fast = effects.Effects().add_node("tremolo", amount=40, rate=100).sound_filters()[0]
        slow_f = float(slow.split("f=")[1].split(":")[0])
        fast_f = float(fast.split("f=")[1].split(":")[0])
        self.assertLess(slow_f, fast_f)

    def test_ビブラートはトレモロと違うフィルタになる(self):
        # トレモロ(音量が揺れる)とビブラート(音程が揺れる)は別物であること。
        fx = effects.Effects().add_node("vibrato", amount=40)
        self.assertTrue(fx.sound_filters()[0].startswith("vibrato="))

    def test_ディストーションの種類は26種類ある(self):
        # GX-100 の OVERDRIVE/DISTORTION/METAL/FUZZ を近似したぶんで増えた。
        # アンプ系(AIRD PREAMP)は `amp` へ分離してあるのでここには含まない。
        self.assertEqual(len(effects.DISTORTION_KINDS), 26)
        for kind in effects.DISTORTION_KINDS:
            self.assertIn(kind, effects.DISTORTION_KIND_LABELS, kind)
            self.assertNotIn("amp", kind)

    def test_アンプは歪みと別の箱で6種類ある(self):
        self.assertEqual(len(effects.AMP_KINDS), 6)
        for kind in effects.AMP_KINDS:
            self.assertIn(kind, effects.AMP_KIND_LABELS, kind)

    def test_アンプのキャラクターはチューブとデジタルで帯域が逆になる(self):
        tube = effects.Effects().add_node(
            "amp", amount=50, variant=effects.AMP_NATURAL, character=0
        ).sound_filters()[0]
        digital = effects.Effects().add_node(
            "amp", amount=50, variant=effects.AMP_NATURAL, character=100
        ).sound_filters()[0]
        tube_bass = float(tube.split("bass=g=")[1].split(":")[0])
        digital_bass = float(digital.split("bass=g=")[1].split(":")[0])
        # チューブ寄り(0)は低音を足し、デジタル寄り(100)は低音を削る。
        self.assertGreater(tube_bass, 0.0)
        self.assertLess(digital_bass, 0.0)
        tube_treble = float(tube.split("treble=g=")[1].split(":")[0])
        digital_treble = float(digital.split("treble=g=")[1].split(":")[0])
        self.assertLess(tube_treble, digital_treble)

    def test_アンプと歪みは重ねがけできる(self):
        # 実機のペダル+アンプの2段掛けと同じ組み方。
        fx = effects.Effects()
        fx = fx.add_node("distortion", amount=40, variant=effects.DISTORTION_SCREAMER)
        fx = fx.add_node("amp", amount=50, variant=effects.AMP_MAXIMUM)
        filters = fx.sound_filters()
        self.assertEqual(len(filters), 2)
        self.assertIn("歪み", fx.summary())
        self.assertIn("アンプ", fx.summary())

    def test_ブースターは歪ませずに音量だけ持ち上げる(self):
        fx = effects.Effects().add_node("booster", amount=60, variant=effects.BOOSTER_CLEAN)
        filter_str = fx.sound_filters()[0]
        self.assertNotIn("asoftclip", filter_str)
        self.assertTrue(filter_str.startswith("volume="))

    def test_ブースターの帯域はクリーン以外で傾く(self):
        clean = effects.Effects().add_node("booster", amount=60, variant=effects.BOOSTER_CLEAN).sound_filters()[0]
        treble = effects.Effects().add_node("booster", amount=60, variant=effects.BOOSTER_TREBLE).sound_filters()[0]
        mid = effects.Effects().add_node("booster", amount=60, variant=effects.BOOSTER_MID).sound_filters()[0]
        self.assertNotIn("treble=", clean)
        self.assertIn("treble=", treble)
        self.assertIn("equalizer=", mid)

    def test_ブースターの音量ブーストは既定0で今までどおりの音量になる(self):
        default = effects.Effects().add_node("booster", amount=50).sound_filters()[0]
        explicit_default = effects.Effects().add_node("booster", amount=50, boost=0).sound_filters()[0]
        self.assertEqual(default, explicit_default)

    def test_ブースターの音量ブーストを上げると種類を問わず音量が上がる(self):
        for variant in effects.BOOSTER_KINDS:
            low = effects.Effects().add_node("booster", amount=50, variant=variant, boost=0).sound_filters()[0]
            high = effects.Effects().add_node("booster", amount=50, variant=variant, boost=100).sound_filters()[0]
            low_db = float(low.split("volume=")[1].split("dB")[0])
            high_db = float(high.split("volume=")[1].split("dB")[0])
            self.assertLess(low_db, high_db, variant)
            self.assertAlmostEqual(high_db - low_db, effects.BOOSTER_BOOST_MAX_DB, places=2, msg=variant)

    def test_同じ種類を2つ重ねがけすると別々の値を持てる(self):
        fx = effects.Effects()
        fx = fx.add_node("distortion", amount=30, variant=effects.DISTORTION_WARM)
        fx = fx.add_node("distortion", amount=80, variant=effects.DISTORTION_METAL_ZONE)
        nodes = [n for branch in fx.effective_board() for n in branch]
        self.assertEqual(len(nodes), 2)
        self.assertEqual({n.id for n in nodes} and len({n.id for n in nodes}), 2)
        amounts = sorted(n.params["amount"] for n in nodes)
        self.assertEqual(amounts, [30.0, 80.0])
        filters = fx.sound_filters()
        self.assertEqual(len(filters), 2)
        self.assertNotEqual(filters[0], filters[1])

    def test_ディレイは量が0なら掛からない(self):
        fx = effects.Effects().add_node("delay", amount=0)
        self.assertFalse(fx.has_pedal_effects())
        self.assertEqual(fx.sound_filters(), [])

    def test_ディレイのTIMEを動かすと間隔が広がる(self):
        short = effects.Effects().add_node("delay", amount=50, time=0).sound_filters()[0]
        long_ = effects.Effects().add_node("delay", amount=50, time=100).sound_filters()[0]
        short_first_tap = float(short.split(":")[2].split("|")[0])
        long_first_tap = float(long_.split(":")[2].split("|")[0])
        self.assertLess(short_first_tap, long_first_tap)

    def test_ディレイは残響より長い尾があればそちらを見積もりに使う(self):
        reverb_only = effects.Effects().add_node("reverb", variant=effects.REVERB_ROOM, amount=50)
        with_long_delay = reverb_only.add_node(
            "delay", variant=effects.DELAY_AMBIENT, amount=50, time=100
        )
        self.assertGreater(with_long_delay.tail_seconds(), reverb_only.tail_seconds())

    def test_スライサーのRATEを上げると刻みが速くなる(self):
        slow = effects.Effects().add_node("slicer", amount=50, rate=0).sound_filters()[0]
        fast = effects.Effects().add_node("slicer", amount=50, rate=100).sound_filters()[0]
        slow_hz = float(slow.split("hz=")[1].split(":")[0])
        fast_hz = float(fast.split("hz=")[1].split(":")[0])
        self.assertLess(slow_hz, fast_hz)

    def test_ロータリーは音量と音程の両方を揺らす(self):
        fx = effects.Effects().add_node("rotary", amount=50, variant=effects.ROTARY_FAST)
        filter_str = fx.sound_filters()[0]
        self.assertIn("tremolo=", filter_str)
        self.assertIn("vibrato=", filter_str)

    def test_ペダルプリセットはどれも何かを掛ける(self):
        for name, description, kind, params in effects.PEDAL_PRESETS:
            applied = effects.apply_pedal_preset(effects.Effects(), kind, params)
            self.assertTrue(applied.is_active(), name)
            self.assertTrue(applied.has_pedal_effects(), name)
            self.assertTrue(description)

    def test_壊れた値でも落ちない(self):
        for text in ("", None, "{", "[]", '{"speed": "はやい"}', '{"board": 5}'):
            self.assertIsInstance(effects.Effects.from_json(text), effects.Effects)

    def test_要約は掛かっているものだけを並べる(self):
        fx = effects.Effects(speed=0.9).add_node("reverb", variant=effects.REVERB_ROOM, amount=45)
        summary = fx.summary()
        self.assertIn("残響(部屋", summary)
        self.assertIn("速さ×0.90", summary)
        self.assertNotIn("音圧", summary)

    def test_プリセットはどれも何かを掛ける(self):
        for name, description, apply_fn in effects.PRESETS:
            self.assertTrue(apply_fn(effects.Effects()).is_active(), name)
            self.assertTrue(description)


class BoardTest(IsolatedTestCase):
    """繋ぎ替え（ペダルボード式の板）。"""

    def test_既定は空(self):
        self.assertEqual(effects.Effects().effective_board(), ())

    def test_add_nodeでボードの末尾へ挿さる(self):
        fx = effects.Effects().add_node("compress", amount=50)
        self.assertTrue(fx.has_pedal_effects())
        kinds = [n.kind for branch in fx.effective_board() for n in branch]
        self.assertEqual(kinds, ["compress"])

    def test_複数回add_nodeすると末尾に積み重なる(self):
        fx = effects.Effects().add_node("compress", amount=50).add_node("distortion", amount=40)
        kinds = [n.kind for branch in fx.effective_board() for n in branch]
        self.assertEqual(kinds, ["compress", "distortion"])

    def test_ボードから外すと鳴らない(self):
        fx = effects.Effects().add_node("compress", amount=50)
        node_id = fx.effective_board()[0][0].id
        emptied = fx.with_values(
            board=tuple(
                tuple(n for n in branch if n.id != node_id) for branch in fx.effective_board()
            ) or None
        )
        self.assertFalse(emptied.has_pedal_effects())

    def test_バイパスした種類は鳴らない(self):
        fx = effects.Effects().add_node("compress", amount=80)
        board = tuple(
            tuple(effects.replace(n, enabled=False) for n in branch)
            for branch in fx.effective_board()
        )
        fx = fx.with_values(board=board)
        self.assertFalse(fx.has_pedal_effects())
        self.assertNotIn("acompressor", ",".join(fx.sound_filters()))

    def test_バイパスした残響は長さの見積もりにも入らない(self):
        on = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=80)
        node_id = on.effective_board()[0][0].id
        off_board = tuple(
            tuple(effects.replace(n, enabled=False) if n.id == node_id else n for n in branch)
            for branch in on.effective_board()
        )
        off = on.with_values(board=off_board)
        self.assertGreater(on.tail_seconds(), 0.0)
        self.assertEqual(off.tail_seconds(), 0.0)

    def test_順番を入れ替えられる(self):
        fx = effects.Effects().add_node("compress", amount=50).add_node(
            "reverb", variant=effects.REVERB_ROOM, amount=50
        )
        reordered_branch = tuple(reversed(fx.effective_board()[0]))
        fx = fx.with_values(board=(reordered_branch,))
        filters = fx.sound_filters()
        self.assertLess(
            [i for i, f in enumerate(filters) if f.startswith("aecho")][0],
            [i for i, f in enumerate(filters) if f.startswith("acompressor")][0],
        )

    def test_同じ種類を重ねても正規化は壊さない(self):
        stacked = ((effects.new_node("compress", amount=30), effects.new_node("compress", amount=70)),)
        fx = effects.Effects(board=stacked).normalized()
        self.assertIsNotNone(fx.board)
        nodes = fx.effective_board()[0]
        self.assertEqual(len(nodes), 2)
        self.assertEqual(len({n.id for n in nodes}), 2, "id は重複しない")

    def test_id重複した板は正規化で振り直す(self):
        node = effects.new_node("compress", amount=50)
        duplicated = ((node, effects.replace(node, params={"amount": 90.0, "attack": 50.0, "volume": 50.0})),)
        fx = effects.Effects(board=duplicated).normalized()
        nodes = fx.effective_board()[0]
        self.assertEqual(len({n.id for n in nodes}), 2)

    def test_知らない種類が混じった板は既定に倒す(self):
        broken = ((effects.new_node("compress"), effects.Node("wah")),)
        fx = effects.Effects(board=broken).normalized()
        self.assertIsNone(fx.board)

    def test_2段に分けると並列扱いになる(self):
        parallel = (
            (effects.new_node("compress", amount=50),),
            (effects.new_node("distortion", amount=40),),
        )
        fx = effects.Effects(board=parallel)
        self.assertTrue(fx.has_parallel_board())

    def test_並列のグラフはasplitとamixで組む(self):
        parallel = (
            (effects.new_node("compress", amount=50),),
            (effects.new_node("reverb", variant=effects.REVERB_ROOM, amount=50),),
        )
        fx = effects.Effects(board=parallel)
        parts, out_label = fx.board_graph("in")
        joined = ";".join(parts)
        self.assertIn("[in]asplit=2", joined)
        self.assertIn("acompressor", joined)
        self.assertIn("aecho", joined)
        self.assertIn("amix=inputs=2", joined)
        self.assertEqual(out_label, "board")

    def test_直列だけならasplitを使わない(self):
        fx = effects.Effects().add_node("compress", amount=50)
        parts, out_label = fx.board_graph("in")
        self.assertFalse(any("asplit" in p for p in parts))
        self.assertEqual(out_label, "board")

    def test_何も掛からなければグラフは空(self):
        fx = effects.Effects()
        parts, out_label = fx.board_graph("in")
        self.assertEqual(parts, [])
        self.assertEqual(out_label, "in")

    def test_板もJSONを往復する(self):
        fx = effects.Effects()
        fx = fx.add_node("reverb", variant=effects.REVERB_ROOM, amount=40)
        node_id = fx.effective_board()[0][-1].id
        board = tuple(
            tuple(effects.replace(n, enabled=False) if n.id == node_id else n for n in branch)
            for branch in fx.effective_board()
        ) + ((effects.new_node("compress", amount=50),),)
        fx = fx.with_values(board=board)
        restored = effects.Effects.from_json(fx.to_json())
        self.assertEqual(restored.board, fx.normalized().board)

    def test_板が無ければJSONにboard鍵は出ない(self):
        fx = effects.Effects()
        self.assertEqual(fx.to_json(), "")

    def test_全部バイパスしても板は保存される(self):
        # is_active() はバイパスを見るので、これが無いと「繋ぎ替えた結果
        # 全部オフにした」だけで板の情報ごと消えてしまう。
        fx = effects.Effects().add_node("compress", amount=50)
        board = tuple(
            tuple(effects.replace(n, enabled=False) for n in branch) for branch in fx.effective_board()
        )
        fx = fx.with_values(board=board)
        self.assertNotEqual(fx.to_json(), "")
        restored = effects.Effects.from_json(fx.to_json())
        self.assertEqual(restored.board, fx.normalized().board)


class EffectsInAudioOptionsTest(IsolatedTestCase):
    def test_時間軸のフィルタはフェードより前に来る(self):
        options = audio.AudioOptions(
            effects=effects.Effects(speed=1.5), fade_in=2.0, mono=False
        )
        chain = options.filter_chain(source_channels=1, source_duration=60.0)
        self.assertLess(chain.index("atempo"), chain.index("afade"))

    def test_残響と音圧はイコライザのあと正規化の前(self):
        from bgm_tool import equalizer

        fx = effects.Effects().add_node("compress", amount=50).add_node(
            "reverb", variant=effects.REVERB_ROOM, amount=50
        )
        options = audio.AudioOptions(
            equalizer=equalizer.Equalizer(highpass=80),
            effects=fx,
            normalize_loudness=True,
            mono=False,
        )
        chain = options.filter_chain(source_channels=1, source_duration=60.0)
        self.assertLess(chain.index("highpass"), chain.index("acompressor"))
        self.assertLess(chain.index("acompressor"), chain.index("aecho"))
        self.assertLess(chain.index("aecho"), chain.index("loudnorm"))

    def test_フェードアウトの位置は速さを掛けたあとの長さで決まる(self):
        options = audio.AudioOptions(
            effects=effects.Effects(speed=2.0), fade_out=5.0, mono=False, end=60.0
        )
        # 60 秒を 2 倍速にすると 30 秒。その 5 秒手前＝25 秒から掛かる。
        self.assertIn("afade=t=out:st=25.000:d=5.000", options.filter_chain(1, 60.0))

    def test_エフェクトが掛かっていれば長さを測り直す(self):
        self.assertFalse(audio.AudioOptions().changes_duration())
        self.assertTrue(audio.AudioOptions(effects=effects.Effects(speed=1.2)).changes_duration())
        self.assertFalse(
            audio.AudioOptions(effects=effects.Effects()).changes_duration()
        )

    def test_エフェクトがあれば素通しにはしない(self):
        self.assertTrue(audio.AudioOptions(mono=False).is_noop())
        fx = effects.Effects().add_node("compress", amount=50)
        self.assertFalse(
            audio.AudioOptions(mono=False, effects=fx).is_noop()
        )


class EffectsThroughFfmpegTest(unittest.TestCase):
    """**同梱の ffmpeg に実際に通す。** 掛からないフィルタを配らないため。"""

    @classmethod
    def setUpClass(cls):
        if not audio.is_available():
            raise unittest.SkipTest("ffmpeg が見つかりません")
        import tempfile

        cls.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_fx_"))
        cls.source = cls.tmp / "tone.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=4:sample_rate=44100",
             "-ac", "2", str(cls.source)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        import shutil

        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _render(self, fx, name: str) -> float:
        target = self.tmp / f"{name}.wav"
        result = subprocess.run(
            [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(self.source), "-filter:a", fx.filter_chain(), str(target)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, f"{fx.filter_chain()}\n{result.stderr}")
        return audio.probe_duration(target)

    def test_どのプリセットも通る(self):
        for index, (name, _description, apply_fn) in enumerate(effects.PRESETS):
            with self.subTest(name):
                self._render(apply_fn(effects.Effects()), f"preset{index}")

    def test_速さを変えると見込みどおりの長さになる(self):
        for speed in (0.5, 0.9, 1.5, 2.0):
            with self.subTest(speed=speed):
                length = self._render(effects.Effects(speed=speed), f"speed{speed}")
                self.assertAlmostEqual(length, 4.0 / speed, delta=0.05)

    def test_高さを変えても長さは変わらない(self):
        for pitch in (-12, -2, 3, 12):
            with self.subTest(pitch=pitch):
                length = self._render(effects.Effects(pitch=pitch), f"pitch{pitch}")
                self.assertAlmostEqual(length, 4.0, delta=0.05)

    def test_速さと高さを同時に変えても通る(self):
        length = self._render(effects.Effects(speed=2.0, pitch=-12), "both")
        self.assertAlmostEqual(length, 2.0, delta=0.05)

    def test_残響は尾のぶんだけ長くなる(self):
        fx = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=100)
        length = self._render(fx, "reverb")
        self.assertAlmostEqual(length, 4.0 + fx.tail_seconds(), delta=0.05)

    def test_プリディレイも実際にffmpegを通る(self):
        fx = effects.Effects().add_node(
            "reverb", variant=effects.REVERB_PLATE, amount=80, predelay=100
        )
        self._render(fx, "reverb_predelay")

    def test_ペダルプリセットはどれも実際に通る(self):
        for index, (name, _description, kind, params) in enumerate(effects.PEDAL_PRESETS):
            with self.subTest(name):
                fx = effects.apply_pedal_preset(effects.Effects(), kind, params)
                self._render(fx, f"pedal_preset{index}")

    def test_並列の板が実際にffmpegを通る(self):
        parallel = (
            (effects.new_node("compress", amount=60),),
            (effects.new_node("reverb", variant=effects.REVERB_HALL, amount=60),),
        )
        fx = effects.Effects(board=parallel)
        parts, out_label = fx.board_graph("0:a")
        target = self.tmp / "parallel.wav"
        result = subprocess.run(
            [str(audio.ffmpeg_path()), "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(self.source), "-filter_complex", ";".join(parts),
             "-map", f"[{out_label}]", str(target)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, f"{parts}\n{result.stderr}")

    def test_ビブラートは実際にffmpegを通る(self):
        for kind in effects.VIBRATO_KINDS:
            for amount in (1.0, 100.0):
                name = f"vibrato_{kind}_{amount:.0f}"
                with self.subTest(name):
                    fx = effects.Effects().add_node("vibrato", amount=amount, variant=kind)
                    length = self._render(fx, name)
                    self.assertAlmostEqual(length, 4.0, delta=0.1)

    def test_ペダル系フィルタは種類と両端の量と追加つまみで通る(self):
        # 種類ごとに 100 まで振り切っても ffmpeg に弾かれないことを確かめる。
        # `PEDAL_PARAM_SPECS` そのものから作るので、種類を増やしたときに
        # ここを更新し忘れても自動でカバーされる。
        non_tail_kinds = (
            "booster", "distortion", "amp", "compress", "chorus",
            "flanger", "phaser", "tremolo", "slicer", "rotary",
        )
        for kind in non_tail_kinds:
            specs = effects.PEDAL_PARAM_SPECS[kind]
            variant_spec = next((s for s in specs if s[0] == "variant"), None)
            variants = variant_spec[3][0] if variant_spec else (None,)
            other_keys = [
                (key, param_type) for key, _label, param_type, _choices in specs
                if key not in ("amount", "variant")
            ]
            for variant in variants:
                for amount in (1.0, 100.0):
                    for extreme_low in (True, False):
                        name = f"{kind}_{variant}_{amount:.0f}_{extreme_low}"
                        with self.subTest(name):
                            params = {"amount": amount}
                            if variant is not None:
                                params["variant"] = variant
                            for key, param_type in other_keys:
                                if param_type == "bipolar":
                                    params[key] = -50.0 if extreme_low else 50.0
                                else:
                                    params[key] = 0.0 if extreme_low else 100.0
                            fx = effects.Effects().add_node(kind, **params)
                            length = self._render(fx, name)
                            self.assertAlmostEqual(length, 4.0, delta=0.1)

    def test_残響のTIMEとATTACKも実際にffmpegを通る(self):
        for reverb_time in (0.0, 100.0):
            with self.subTest(reverb_time=reverb_time):
                fx = effects.Effects().add_node(
                    "reverb", variant=effects.REVERB_PLATE, amount=80, time=reverb_time
                )
                length = self._render(fx, f"reverb_time_{reverb_time:.0f}")
                self.assertAlmostEqual(length, 4.0 + fx.tail_seconds(), delta=0.05)
        for attack in (0.0, 100.0):
            with self.subTest(attack=attack):
                fx = effects.Effects().add_node("compress", amount=60, attack=attack)
                self._render(fx, f"compress_attack_{attack:.0f}")

    def test_ディレイは実際にffmpegを通り尾のぶんだけ長くなる(self):
        # aecho ベースなので残響と同じく、掛かった尾のぶんだけ実際の長さが伸びる。
        for kind in effects.DELAY_KINDS:
            for amount in (1.0, 100.0):
                for delay_time in (0.0, 100.0):
                    name = f"delay_{kind}_{amount:.0f}_{delay_time:.0f}"
                    with self.subTest(name):
                        fx = effects.Effects().add_node(
                            "delay", amount=amount, variant=kind, time=delay_time
                        )
                        length = self._render(fx, name)
                        self.assertAlmostEqual(length, 4.0 + fx.tail_seconds(), delta=0.1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
