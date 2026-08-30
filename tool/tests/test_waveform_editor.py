# -*- coding: utf-8 -*-
"""音源エディタ（区間・フェード）と、元ファイルの取り込み直し・差分再生成の検査。

音源エディタ設計書 12章の「自動テストで押さえる」ぶんをここで見る。
ffmpeg は helpers が差し替えているので、**実際に音が切れているか**は
test_end_to_end.py（実 ffmpeg）と実機に任せ、ここでは
「どんな指示が組み立てられたか」「作り直しが起きたか」を検査する。
"""

from __future__ import annotations

import dataclasses
import os
import time
from pathlib import Path

from helpers import CONVERSIONS, FAKE_DURATION, ToolTestCase

from bgm_tool import audio, builder, waveform
from bgm_tool import db as db_module
from bgm_tool import equalizer as eq_module


class AudioOptionEditTest(ToolTestCase):
    """AudioOptions に足した区間とフェードの扱い。"""

    def test_区間指定は長さを変える扱いになる(self):
        # ここを落とすとカタログの duration_seconds が切る前の値のまま残り、
        # アドオン側のループが実尺とずれる（繋ぎ目に無音が入る / 曲が重なる）。
        self.assertFalse(audio.AudioOptions().changes_duration())
        self.assertTrue(audio.AudioOptions(start=1.0).changes_duration())
        self.assertTrue(audio.AudioOptions(end=30.0).changes_duration())
        self.assertTrue(audio.AudioOptions(trim_silence=True).changes_duration())

    def test_フェードだけなら長さは変わらない(self):
        self.assertFalse(audio.AudioOptions(fade_in=2.0, fade_out=2.0).changes_duration())

    def test_編集が入っていれば加工なしとは見なさない(self):
        self.assertTrue(audio.AudioOptions(mono=False).is_noop())
        self.assertFalse(audio.AudioOptions(mono=False, start=0.5).is_noop())
        self.assertFalse(audio.AudioOptions(mono=False, end=10.0).is_noop())
        self.assertFalse(audio.AudioOptions(mono=False, fade_in=1.0).is_noop())

    def test_フィルタの順番はafade_pan_loudnorm_volume(self):
        # 順番には理由がある（設計書 8章）。afade は切り出し後の長さ基準、
        # pan より後に測らないと loudnorm が実際に出る音を測れない。
        options = audio.AudioOptions(
            volume=0.5,
            normalize_loudness=True,
            mono=True,
            fade_in=1.0,
            fade_out=2.0,
            start=10.0,
            end=40.0,
        )
        chain = options.filter_chain(source_channels=2).split(",")
        names = [part.split("=")[0] for part in chain]
        self.assertEqual(names, ["afade", "afade", "pan", "loudnorm", "volume"])

    def test_フェードアウトは切り出し後の長さから逆算する(self):
        options = audio.AudioOptions(fade_out=2.0, start=10.0, end=40.0, mono=False)
        chain = options.filter_chain()
        # 30 秒ぶんの区間なので、28 秒地点から掛かる。
        self.assertIn("afade=t=out:st=28.000:d=2.000", chain)

    def test_終了位置が無ければ元の長さから逆算する(self):
        options = audio.AudioOptions(fade_out=3.0, start=0.0, mono=False)
        self.assertIn("st=97.000", options.filter_chain(source_duration=100.0))
        # 長さが分からなければフェードアウトは組み立てられない（黙って変な値にしない）
        self.assertNotIn("t=out", options.filter_chain(source_duration=None))

    def test_フェードが曲より長ければ全体に掛ける(self):
        options = audio.AudioOptions(fade_out=10.0, end=5.0, mono=False)
        self.assertIn("afade=t=out:st=0.000", options.filter_chain())

    def test_編集後の長さ(self):
        self.assertEqual(audio.AudioOptions(start=10, end=40).effective_duration(None), 30)
        self.assertEqual(audio.AudioOptions(start=10).effective_duration(100), 90)
        self.assertIsNone(audio.AudioOptions().effective_duration(None))


class EqualizerModelTest(ToolTestCase):
    """イコライザの設定とフィルタ文字列。ffmpeg は呼ばない。"""

    def test_何も設定しなければ掛からない(self):
        self.assertFalse(eq_module.Equalizer().is_active())
        self.assertEqual(eq_module.Equalizer().filter_chain(), "")

    def test_低域カットはモードがoffでも効く(self):
        # 「EQ は使わないが低域だけ落としたい」はありがちな使い方。
        settings = eq_module.Equalizer(highpass=80)
        self.assertTrue(settings.is_active())
        self.assertEqual(settings.filter_chain(), "highpass=f=80")

    def test_グラフィックは0dBのバンドを出さない(self):
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            graphic=(0.0, -3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0),
        )
        chain = settings.filter_chain()
        self.assertEqual(chain.count("equalizer="), 2, "0dB のバンドまで並べている")
        self.assertIn("f=62", chain)
        self.assertIn("f=16000", chain)

    def test_パラメトリックは周波数順に並ぶ(self):
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_PARAMETRIC,
            parametric=(
                eq_module.Band(frequency=5000, gain=1.0),
                eq_module.Band(frequency=100, gain=-2.0),
            ),
        )
        chain = settings.filter_chain()
        self.assertLess(chain.index("f=100"), chain.index("f=5000"))

    def test_モードを切り替えても両方の設定が残る(self):
        # 戻したときに消えていると、試しに切り替えることすらできない。
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            graphic=(0.0, -3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            parametric=(eq_module.Band(frequency=800, gain=-4.0),),
        )
        as_parametric = dataclasses.replace(settings, mode=eq_module.MODE_PARAMETRIC)
        self.assertIn("f=800", as_parametric.filter_chain())
        self.assertNotIn("f=62", as_parametric.filter_chain())

        back = dataclasses.replace(as_parametric, mode=eq_module.MODE_GRAPHIC)
        self.assertIn("f=62", back.filter_chain())
        self.assertEqual(back.parametric, settings.parametric, "パラメトリック側が消えた")

    def test_範囲外の値は丸める(self):
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_PARAMETRIC,
            highpass=999,  # 選択肢に無い
            graphic=(99.0,),  # 上限超え・数も足りない
            parametric=(eq_module.Band(frequency=99999, gain=-99, q=99),),
        ).normalized()
        self.assertEqual(settings.highpass, 0)
        self.assertEqual(len(settings.graphic), len(eq_module.GRAPHIC_FREQUENCIES))
        self.assertEqual(settings.graphic[0], eq_module.GAIN_LIMIT)
        band = settings.parametric[0]
        self.assertEqual(band.frequency, eq_module.MAX_FREQUENCY)
        self.assertEqual(band.gain, -eq_module.GAIN_LIMIT)
        self.assertEqual(band.q, eq_module.MAX_Q)

    def test_バンド数の上限を超えない(self):
        settings = eq_module.Equalizer()
        for _ in range(eq_module.MAX_PARAMETRIC_BANDS + 5):
            settings = settings.with_band_added(eq_module.Band(frequency=1000, gain=1.0))
        self.assertEqual(len(settings.parametric), eq_module.MAX_PARAMETRIC_BANDS)

    def test_保存して読み直すと同じになる(self):
        settings = eq_module.Equalizer(
            mode=eq_module.MODE_PARAMETRIC,
            highpass=120,
            graphic=(1.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 3.0),
            parametric=(eq_module.Band(300, -4.0, 1.4), eq_module.Band(3000, 2.0, 0.7)),
        )
        restored = eq_module.Equalizer.from_json(settings.to_json())
        self.assertEqual(restored, settings.normalized())

    def test_何も無ければ空文字で保存する(self):
        self.assertEqual(eq_module.Equalizer().to_json(), "")

    def test_壊れた値でも落ちない(self):
        # DB に妙な値が 1 つ入っただけでプロジェクトごと開けなくなるのは困る。
        for broken in ("", None, "{", "[]", '{"mode": 5}', '{"parametric": "x"}'):
            self.assertFalse(eq_module.Equalizer.from_json(broken).is_active())


class EqualizerPipelineTest(ToolTestCase):
    """イコライザが生成の経路に正しく乗るか。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.song = self.add_song(self.addon, self.category_id, "戦闘曲A", "battle.mp3")
        self.addon = self.db.load_addon(self.addon.id)
        self.settings = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            highpass=80,
            graphic=(0.0, -3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        )

    def test_保存して読み直せる(self):
        self.db.set_song_equalizer(self.song.id, self.settings)
        song = self.db.get_song(self.song.id)
        self.assertEqual(song.equalizer, self.settings.normalized())
        self.assertTrue(song.has_equalizer())

    def test_EQはloudnormより前に入る(self):
        # 後に置くと「そろえたはずの音量」が EQ でずれる。
        options = audio.AudioOptions(
            mono=True, normalize_loudness=True, volume=0.5, equalizer=self.settings
        )
        chain = options.filter_chain(source_channels=2)
        self.assertLess(chain.index("highpass="), chain.index("loudnorm"))
        self.assertLess(chain.index("equalizer="), chain.index("loudnorm"))
        self.assertLess(chain.index("pan="), chain.index("highpass="))
        self.assertLess(chain.index("loudnorm"), chain.index("volume="))

    def test_EQがあれば加工なしとは見なさない(self):
        self.assertTrue(audio.AudioOptions(mono=False).is_noop())
        self.assertFalse(
            audio.AudioOptions(mono=False, equalizer=self.settings).is_noop()
        )
        # 平らな EQ は掛かっていないのと同じ
        self.assertTrue(
            audio.AudioOptions(mono=False, equalizer=eq_module.Equalizer()).is_noop()
        )

    def test_EQは曲の長さを変えない(self):
        self.assertFalse(
            audio.AudioOptions(equalizer=self.settings).changes_duration()
        )

    def test_生成にEQが渡る(self):
        self.db.set_song_equalizer(self.song.id, self.settings)
        addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, addon, self.output_dir)

        built = [c for c in CONVERSIONS if c["destination"].parent.name == "build"]
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0]["options"].equalizer, self.settings.normalized())

    def test_EQを変えるとその曲だけ作り直す(self):
        other = self.add_song(self.addon, self.category_id, "静かな曲", "calm.mp3")
        addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, addon, self.output_dir)
        before = len([c for c in CONVERSIONS if c["destination"].parent.name == "build"])
        self.assertEqual(before, 2)

        self.db.set_song_equalizer(self.song.id, self.settings)
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)

        rebuilt = [c for c in CONVERSIONS if c["destination"].parent.name == "build"][before:]
        self.assertEqual(len(rebuilt), 1, "EQ を変えていない曲まで作り直している")
        self.assertEqual(rebuilt[0]["destination"].stem, self.song.slug)
        self.assertNotEqual(rebuilt[0]["destination"].stem, other.slug)

    def test_EQを外すと元に戻る(self):
        self.db.set_song_equalizer(self.song.id, self.settings)
        self.assertTrue(self.db.get_song(self.song.id).has_equalizer())
        self.db.set_song_equalizer(self.song.id, eq_module.Equalizer())
        self.assertFalse(self.db.get_song(self.song.id).has_equalizer())

    def test_一覧の印は区間とEQを別々に見る(self):
        song = self.db.get_song(self.song.id)
        self.assertFalse(song.has_any_edit())

        self.db.set_song_equalizer(self.song.id, self.settings)
        song = self.db.get_song(self.song.id)
        # EQ は長さを変えないので has_edits には入れない（無音カットの分岐に使うため）
        self.assertFalse(song.has_edits())
        self.assertTrue(song.has_equalizer())
        self.assertTrue(song.has_any_edit())


class CopySettingsTest(ToolTestCase):
    """音づくりを他の曲へ配る。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.source = self.add_song(self.addon, self.category_id, "見本", "a.mp3")
        self.others = [
            self.add_song(self.addon, self.category_id, f"曲{i}", f"b{i}.mp3")
            for i in range(3)
        ]
        self.settings = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            highpass=80,
            graphic=(0.0, -3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        )
        self.db.set_song_equalizer(self.source.id, self.settings)
        self.db.set_song_edit(
            self.source.id, edit_start=5.0, edit_end=60.0, fade_in=1.0, fade_out=2.0,
            volume=0.4, cuts=[(20.0, 30.0)],
        )

    def test_EQとフェードと音量を配る(self):
        copied = self.db.copy_song_settings(
            self.source.id, [song.id for song in self.others]
        )
        self.assertEqual(copied, 3)
        for song in self.others:
            updated = self.db.get_song(song.id)
            self.assertEqual(updated.equalizer, self.settings.normalized())
            self.assertAlmostEqual(updated.fade_in, 1.0)
            self.assertAlmostEqual(updated.fade_out, 2.0)
            self.assertAlmostEqual(updated.volume, 0.4)

    def test_区間とカットは配らない(self):
        # 別の曲ではまったく違う場所を指すので、貼ると事故になる。
        self.db.copy_song_settings(self.source.id, [self.others[0].id])
        updated = self.db.get_song(self.others[0].id)
        self.assertEqual(updated.edit_start, 0.0)
        self.assertIsNone(updated.edit_end)
        self.assertEqual(updated.cuts, ())

    def test_自分自身には配らない(self):
        copied = self.db.copy_song_settings(
            self.source.id, [self.source.id, self.others[0].id]
        )
        self.assertEqual(copied, 1)

    def test_配り先が短ければフェードを詰める(self):
        # そのまま貼ると「フェードの合計が曲より長い」状態になり、
        # 次にエディタで保存しようとしたときに弾かれて直せなくなる。
        self.db.set_song_edit(self.others[0].id, edit_start=0.0, edit_end=2.0)
        self.db.copy_song_settings(self.source.id, [self.others[0].id])

        updated = self.db.get_song(self.others[0].id)
        self.assertLessEqual(updated.fade_in + updated.fade_out, 2.0 + 1e-6)
        # 詰めた値でもエディタから保存し直せる
        self.db.set_song_edit(
            updated.id,
            edit_start=updated.edit_start,
            edit_end=updated.edit_end,
            fade_in=updated.fade_in,
            fade_out=updated.fade_out,
        )

    def test_配った曲だけ次の生成で作り直す(self):
        addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, addon, self.output_dir)
        before = len([c for c in CONVERSIONS if c["destination"].parent.name == "build"])

        self.db.copy_song_settings(self.source.id, [self.others[0].id])
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)

        rebuilt = [c for c in CONVERSIONS if c["destination"].parent.name == "build"][before:]
        self.assertEqual(len(rebuilt), 1)
        self.assertEqual(rebuilt[0]["destination"].stem, self.others[0].slug)


class CutEditTest(ToolTestCase):
    """カット（途中を取り除く編集）。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.song = self.add_song(self.addon, self.category_id, "戦闘曲A", "battle.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def test_残る区間を計算する(self):
        options = audio.AudioOptions(cuts=((4.0, 8.0),))
        self.assertEqual(options.kept_segments(12.0), [(0.0, 4.0), (8.0, 4.0)])

    def test_重なったカットはまとめる(self):
        # 別々に扱うと同じところを二度削って区間が消える。
        options = audio.AudioOptions(cuts=((4.0, 8.0), (6.0, 10.0)))
        self.assertEqual(options.kept_segments(12.0), [(0.0, 4.0), (10.0, 2.0)])

    def test_区間の外のカットは効かない(self):
        options = audio.AudioOptions(start=5.0, end=10.0, cuts=((0.0, 3.0), (6.0, 7.0)))
        self.assertEqual(options.kept_segments(12.0), [(5.0, 1.0), (7.0, 3.0)])

    def test_カットは長さを変える(self):
        self.assertTrue(audio.AudioOptions(cuts=((1.0, 2.0),)).changes_duration())
        self.assertEqual(
            audio.AudioOptions(cuts=((4.0, 8.0),)).effective_duration(12.0), 8.0
        )

    def test_カットがあれば加工なしとは見なさない(self):
        self.assertFalse(
            audio.AudioOptions(mono=False, cuts=((1.0, 2.0),)).is_noop()
        )

    def test_保存して読み直せる(self):
        self.db.set_song_edit(self.song.id, cuts=[(10.0, 20.0), (40.0, 50.0)])
        song = self.db.get_song(self.song.id)
        self.assertEqual(song.cuts, ((10.0, 20.0), (40.0, 50.0)))
        self.assertTrue(song.has_edits())
        # 一覧に出す長さもカットを引いたもの
        self.assertAlmostEqual(song.edited_duration(), FAKE_DURATION - 20.0)

    def test_区間の外へはみ出したカットは持たない(self):
        # 区間を動かしたときに「見えないところに残っているカット」が効くのは
        # 説明が付かない。
        self.db.set_song_edit(
            self.song.id, edit_start=10.0, edit_end=50.0, cuts=[(0.0, 20.0), (60.0, 70.0)]
        )
        song = self.db.get_song(self.song.id)
        self.assertEqual(song.cuts, ((10.0, 20.0),))

    def test_全部カットしようとしたら弾く(self):
        with self.assertRaises(ValueError):
            self.db.set_song_edit(
                self.song.id, edit_start=0.0, edit_end=10.0, cuts=[(0.0, 10.0)]
            )

    def test_壊れた値でも落ちない(self):
        for broken in ("", None, "{", "[[1]]", '[["a","b"]]', "[1,2]"):
            self.assertEqual(db_module.parse_cuts(broken), ())

    def test_生成にカットが渡る(self):
        self.db.set_song_edit(self.song.id, cuts=[(10.0, 20.0)])
        addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, addon, self.output_dir)

        built = [c for c in CONVERSIONS if c["destination"].parent.name == "build"]
        self.assertEqual(built[0]["options"].cuts, ((10.0, 20.0),))

    def test_カットを変えるとその曲だけ作り直す(self):
        other = self.add_song(self.addon, self.category_id, "静かな曲", "calm.mp3")
        addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, addon, self.output_dir)
        before = len([c for c in CONVERSIONS if c["destination"].parent.name == "build"])

        self.db.set_song_edit(self.song.id, cuts=[(10.0, 20.0)])
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)

        rebuilt = [c for c in CONVERSIONS if c["destination"].parent.name == "build"][before:]
        self.assertEqual(len(rebuilt), 1)
        self.assertEqual(rebuilt[0]["destination"].stem, self.song.slug)
        self.assertNotEqual(rebuilt[0]["destination"].stem, other.slug)


class SongEditPersistenceTest(ToolTestCase):
    """DB への保存と検証。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.song = self.add_song(self.addon, self.category_id, "戦闘曲A", "battle.mp3")

    def test_初期状態では編集は入っていない(self):
        self.assertFalse(self.song.has_edits())
        self.assertEqual(self.song.edit_start, 0.0)
        self.assertIsNone(self.song.edit_end)

    def test_保存して読み直すと同じ値になる(self):
        self.db.set_song_edit(self.song.id, 10.0, 40.0, 1.5, 2.5)
        song = self.db.get_song(self.song.id)
        self.assertEqual(song.edit_start, 10.0)
        self.assertEqual(song.edit_end, 40.0)
        self.assertEqual(song.fade_in, 1.5)
        self.assertEqual(song.fade_out, 2.5)
        self.assertTrue(song.has_edits())
        self.assertEqual(song.edited_duration(), 30.0)

    def test_末尾ぴったりの終了位置はNULLに畳まれる(self):
        # 「最後まで」を具体的な秒で持つと、元ファイルを差し替えたときに
        # 古い長さのまま切ってしまう。
        self.db.set_song_edit(self.song.id, 5.0, FAKE_DURATION)
        song = self.db.get_song(self.song.id)
        self.assertIsNone(song.edit_end)
        self.assertTrue(song.has_edits())

    def test_edit_endのNULLと0を取り違えていない(self):
        self.db.set_song_edit(self.song.id, 0.0, None)
        self.assertIsNone(self.db.get_song(self.song.id).edit_end)
        with self.assertRaises(ValueError):
            self.db.set_song_edit(self.song.id, 0.0, 0.0)

    def test_不正な値は弾かれる(self):
        with self.assertRaises(ValueError):
            self.db.set_song_edit(self.song.id, 40.0, 10.0)  # 開始 > 終了
        with self.assertRaises(ValueError):
            self.db.set_song_edit(self.song.id, 0.0, FAKE_DURATION + 30)  # 曲より後ろ
        with self.assertRaises(ValueError):
            self.db.set_song_edit(self.song.id, -1.0)  # 負の開始位置
        with self.assertRaises(ValueError):
            self.db.set_song_edit(self.song.id, 0.0, 10.0, fade_in=6.0, fade_out=6.0)

    def test_音量も一緒に保存できる(self):
        self.db.set_song_edit(self.song.id, 0.0, None, volume=0.4)
        self.assertAlmostEqual(self.db.get_song(self.song.id).volume, 0.4)

    def test_登録時に元ファイルの姿を控えている(self):
        self.assertIsNotNone(self.song.source_mtime)
        self.assertIsNotNone(self.song.source_size)


class BuildCacheTest(ToolTestCase):
    """差分再生成: 編集していない曲を作り直さない。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.songs = [
            self.add_song(self.addon, self.category_id, f"曲{index}", f"song{index}.mp3")
            for index in range(3)
        ]
        self.addon = self.db.load_addon(self.addon.id)

    def _generate(self):
        self.addon = self.db.load_addon(self.addon.id)
        return builder.generate(self.db, self.addon, self.output_dir)

    def _conversions_into_build(self):
        """加工済みフォルダ（build/）へ書いた回数だけ数える。"""
        return [c for c in CONVERSIONS if c["destination"].parent.name == "build"]

    def test_区間に応じた加工が生成へ渡る(self):
        self.db.set_song_edit(self.songs[0].id, 10.0, 40.0, 1.0, 2.0)
        self._generate()
        target = next(
            c for c in self._conversions_into_build() if c["destination"].stem == self.songs[0].slug
        )
        options = target["options"]
        self.assertEqual(options.start, 10.0)
        self.assertEqual(options.end, 40.0)
        self.assertEqual(options.fade_in, 1.0)
        self.assertEqual(options.fade_out, 2.0)

    def test_二度目の生成では作り直さない(self):
        self._generate()
        first = len(self._conversions_into_build())
        self.assertEqual(first, 3)

        self._generate()
        self.assertEqual(
            len(self._conversions_into_build()),
            first,
            "何も変えていないのに作り直している（差分再生成が効いていない）",
        )

    def test_編集した曲だけ作り直す(self):
        self._generate()
        before = len(self._conversions_into_build())

        self.db.set_song_edit(self.songs[1].id, 5.0, 30.0)
        self._generate()

        rebuilt = self._conversions_into_build()[before:]
        self.assertEqual(len(rebuilt), 1, "編集していない曲まで作り直している")
        self.assertEqual(rebuilt[0]["destination"].stem, self.songs[1].slug)

    def test_プロジェクト全体の設定を変えれば全曲作り直す(self):
        self._generate()
        before = len(self._conversions_into_build())
        self.db.set_audio_options(self.addon.id, normalize_loudness=True, mono=True)
        self._generate()
        self.assertEqual(len(self._conversions_into_build()) - before, 3)

    def test_名前が他の曲の一部でも理由を必ず出す(self):
        # 禁止事項 8-2: サイレントにスキップしてはならない。
        # 「戦闘」と「戦闘2」のように片方が他方の一部になっていると、
        # 警告の中身を曲名で探す実装では理由を出し損ねる。
        long_name = self.add_song(self.addon, self.category_id, "戦闘2", "b2.mp3")
        short_name = self.add_song(self.addon, self.category_id, "戦闘", "b1.mp3")
        for song in (long_name, short_name):
            Path(song.source_file_path).unlink()
            builder.managed_audio_path(self.db.load_addon(self.addon.id), song).unlink()

        result = self._generate()
        self.assertEqual(result.skipped_songs, 2)
        for name in ("「戦闘2」", "「戦闘」"):
            self.assertTrue(
                any(name in warning for warning in result.warnings),
                f"{name} のスキップ理由が出ていない（黙って落としている）",
            )

    def test_加工済みファイルを消しても作り直せる(self):
        self._generate()
        before = len(self._conversions_into_build())
        cache = builder.build_cache_path(self.addon, self.songs[0])
        self.assertTrue(cache.is_file())
        cache.unlink()

        result = self._generate()
        self.assertEqual(result.included_songs, 3)
        self.assertEqual(len(self._conversions_into_build()) - before, 1)

    def test_区間を付けた曲は長さを測り直す(self):
        self.db.set_song_edit(self.songs[0].id, 10.0, 40.0)
        self._generate()
        self.assertIsNotNone(self.db.get_song(self.songs[0].id).build_duration)
        # 長さの変わらない曲は測らない（ffprobe を無駄に呼ばない）
        self.assertIsNone(self.db.get_song(self.songs[1].id).build_duration)

    def test_編集がある曲には全体の無音カットを掛けない(self):
        # 自分で決めた開始位置より手前から削られると説明が付かない（設計書 7章）。
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=False, mono=True, trim_silence=True
        )
        self.addon = self.db.load_addon(self.addon.id)
        self.db.set_song_edit(self.songs[0].id, 10.0, 40.0)

        edited = self.db.get_song(self.songs[0].id)
        plain = self.db.get_song(self.songs[1].id)
        self.assertFalse(builder.song_audio_options(self.addon, edited).trim_silence)
        self.assertTrue(builder.song_audio_options(self.addon, plain).trim_silence)


class CleanupTest(ToolTestCase):
    """使われていない音声の掃除。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.songs = [
            self.add_song(self.addon, self.category_id, f"曲{index}", f"song{index}.mp3")
            for index in range(3)
        ]
        self.addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, self.addon, self.output_dir)

    def test_曲を消すと加工済みファイルも消える(self):
        cache = builder.build_cache_path(self.addon, self.songs[0])
        self.assertTrue(cache.is_file())

        self.assertTrue(builder.remove_build_cache(self.addon, self.songs[0]))
        self.assertFalse(cache.is_file())

    def test_保管ファイルは自動では消さない(self):
        # 元ファイルを失ったときの最後の砦なので、勝手に消してはいけない。
        managed = builder.managed_audio_path(self.addon, self.songs[0])
        builder.remove_build_cache(self.addon, self.songs[0])
        self.assertTrue(managed.is_file())

    def test_生成のたびに孤児の加工済みファイルを回収する(self):
        orphan = builder.build_cache_path(self.addon, self.songs[2])
        self.assertTrue(orphan.is_file())

        # DB からだけ消す（掃除を通さない経路を再現する）
        self.db.delete_song(self.songs[2].id)
        self.addon = self.db.load_addon(self.addon.id)
        builder.generate(self.db, self.addon, self.output_dir)
        self.assertFalse(orphan.is_file(), "削除した曲の加工済みファイルが残っている")

    def test_使っていない保管ファイルを一覧に出す(self):
        managed = builder.managed_audio_path(self.addon, self.songs[1])
        self.db.delete_song(self.songs[1].id)

        found = builder.find_unused_audio(self.db)
        paths_found = {item.path for item in found}
        self.assertIn(managed, paths_found)
        # 生きている曲のファイルは絶対に入れない
        self.assertNotIn(builder.managed_audio_path(self.addon, self.songs[0]), paths_found)

    def test_消したプロジェクトのフォルダごと拾う(self):
        managed = builder.managed_audio_path(self.addon, self.songs[0])
        self.db.delete_addon(self.addon.id)

        found = builder.find_unused_audio(self.db)
        self.assertIn(managed, {item.path for item in found})

        removed, freed, failed = builder.remove_unused_files(found)
        self.assertEqual(failed, [])
        self.assertGreaterEqual(removed, 3)
        self.assertGreater(freed, 0)
        self.assertFalse(managed.is_file())

    def test_掃除しても_projects_フォルダ自体は消さない(self):
        from bgm_tool import paths as paths_module

        self.db.delete_addon(self.addon.id)
        builder.remove_unused_files(builder.find_unused_audio(self.db))
        self.assertTrue(paths_module.projects_dir().is_dir(), "projects/ ごと消している")

    def test_整理するものが無ければ空(self):
        self.assertEqual(builder.find_unused_audio(self.db), [])


class ReloadSourceTest(ToolTestCase):
    """元ファイルの取り込み直し。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.song = self.add_song(self.addon, self.category_id, "戦闘曲A", "battle.mp3")
        self.other = self.add_song(self.addon, self.category_id, "静かな曲", "calm.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def _touch_source(self, song, size: int = 200) -> None:
        """外部のソフトで書き換えられた状態を作る。"""
        path = Path(song.source_file_path)
        path.write_bytes(b"OggS" + b"\x01" * size)
        future = time.time() + 10
        os.utime(path, (future, future))

    def test_触っていなければ更新なし(self):
        self.assertEqual(builder.source_status(self.song), builder.SOURCE_OK)
        report = builder.reload_sources(self.db, self.addon)
        self.assertEqual(report.unchanged, 2)
        self.assertEqual(report.refreshed, [])

    def test_差し替えを検出して取り込み直す(self):
        self._touch_source(self.song)
        self.assertEqual(builder.source_status(self.song), builder.SOURCE_CHANGED)

        report = builder.reload_sources(self.db, self.addon)
        self.assertEqual(report.changed_count(), 1)
        self.assertEqual(report.unchanged, 1)
        self.assertIn("戦闘曲A", report.refreshed[0])
        # 控えが更新され、次に押しても「更新なし」になる
        self.assertEqual(builder.source_status(self.db.get_song(self.song.id)), builder.SOURCE_OK)

    def test_元ファイルが無ければ警告に出す(self):
        Path(self.song.source_file_path).unlink()
        self.assertEqual(builder.source_status(self.song), builder.SOURCE_MISSING)
        report = builder.reload_sources(self.db, self.addon)
        self.assertEqual(report.refreshed, [])
        self.assertEqual(len(report.missing), 1)

    def test_取り込み直すと次の生成でその曲だけ作り直す(self):
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        before = len([c for c in CONVERSIONS if c["destination"].parent.name == "build"])

        self._touch_source(self.song)
        builder.reload_sources(self.db, self.db.load_addon(self.addon.id))
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)

        rebuilt = [c for c in CONVERSIONS if c["destination"].parent.name == "build"][before:]
        self.assertEqual(len(rebuilt), 1)
        self.assertEqual(rebuilt[0]["destination"].stem, self.song.slug)

    def test_記録の無い曲はまとめての更新では触らない(self):
        # この機能より前に登録された曲。変わったとは言い切れないので黙って触らない。
        self.db.conn.execute(
            "UPDATE songs SET source_mtime = NULL, source_size = NULL WHERE id = ?",
            (self.song.id,),
        )
        self.db.conn.commit()
        song = self.db.get_song(self.song.id)
        self.assertEqual(builder.source_status(song), builder.SOURCE_UNKNOWN)

        report = builder.reload_sources(self.db, self.db.load_addon(self.addon.id))
        self.assertEqual(report.refreshed, [])
        # 明示的に指示されたときだけ入れ直す
        report = builder.reload_sources(
            self.db, self.db.load_addon(self.addon.id), include_unknown=True
        )
        self.assertEqual(report.changed_count(), 1)

    def test_短くなった元ファイルに合わせて区間を詰め直す(self):
        self.db.set_song_edit(self.song.id, 10.0, 60.0)
        self._touch_source(self.song)

        # 取り込み直しで長さが 30 秒になったことにする
        with self._patched_duration(30.0):
            report = builder.reload_sources(self.db, self.db.load_addon(self.addon.id))

        self.assertEqual(len(report.adjusted), 1)
        song = self.db.get_song(self.song.id)
        self.assertIsNone(song.edit_end, "曲の外を指したままの終了位置が残っている")
        self.assertEqual(song.edit_start, 10.0)

    def test_開始位置ごと外に出たら編集を解除する(self):
        self.db.set_song_edit(self.song.id, 100.0, None)
        self._touch_source(self.song)

        with self._patched_duration(30.0):
            report = builder.reload_sources(self.db, self.db.load_addon(self.addon.id))

        self.assertEqual(len(report.adjusted), 1)
        self.assertFalse(self.db.get_song(self.song.id).has_edits())

    def _patched_duration(self, seconds: float):
        from unittest import mock

        return mock.patch.object(audio, "probe_duration", lambda _path: seconds)


class LoopSeamTest(ToolTestCase):
    """ループ繋ぎ目の試聴で切り出す 2 区間。ffmpeg は呼ばない。"""

    def test_終わり側と頭側を返す(self):
        (tail_start, tail_len), (head_start, head_len) = waveform.loop_seam_segments(
            10.0, 100.0, 3.0
        )
        self.assertAlmostEqual(tail_start, 97.0)
        self.assertAlmostEqual(tail_len, 3.0)
        self.assertAlmostEqual(head_start, 10.0)
        self.assertAlmostEqual(head_len, 3.0)

    def test_短い曲でも区間が食い合わない(self):
        # 4 秒の区間で前後 3 秒ずつ取ると重なってしまう。
        (tail_start, tail_len), (head_start, head_len) = waveform.loop_seam_segments(
            0.0, 4.0, 3.0
        )
        self.assertAlmostEqual(tail_len, 2.0)
        self.assertAlmostEqual(head_len, 2.0)
        self.assertGreaterEqual(tail_start, head_start + head_len - 1e-6)

    def test_区間の外へはみ出さない(self):
        (tail_start, tail_len), (head_start, head_len) = waveform.loop_seam_segments(
            30.0, 40.0, 3.0
        )
        self.assertGreaterEqual(tail_start, 30.0)
        self.assertLessEqual(tail_start + tail_len, 40.0 + 1e-6)
        self.assertGreaterEqual(head_start, 30.0)


class LoudnessTest(ToolTestCase):
    """ラウドネスの測定と「浮いている曲」の判定。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "BGM")
        self.addon = self.db.load_addon(self.addon.id)
        self.songs = [
            self.add_song(self.addon, self.category_id, f"曲{index}", f"song{index}.mp3")
            for index in range(3)
        ]
        self.addon = self.db.load_addon(self.addon.id)

    def _measure_as(self, values):
        """曲ごとに違う LUFS を返す ffmpeg の代わり。"""
        from unittest import mock

        order = iter(values)
        return mock.patch.object(audio, "measure_loudness", lambda _p: next(order))

    def test_測って保存する(self):
        with self._measure_as([-14.0, -15.0, -16.0]):
            report = builder.measure_loudness(self.db, self.addon)
        self.assertEqual(report.measured, 3)
        self.assertEqual(report.failed, [])
        self.assertAlmostEqual(self.db.get_song(self.songs[0].id).loudness_lufs, -14.0)

    def test_二度目は測り直さない(self):
        with self._measure_as([-14.0, -15.0, -16.0]):
            builder.measure_loudness(self.db, self.addon)
        addon = self.db.load_addon(self.addon.id)
        with self._measure_as([]):  # 呼ばれたら StopIteration になる
            report = builder.measure_loudness(self.db, addon)
        self.assertEqual(report.measured, 0)
        self.assertEqual(report.skipped, 3)

    def test_中央値から離れた曲を浮いていると判定する(self):
        with self._measure_as([-16.0, -16.5, -8.0]):
            report = builder.measure_loudness(self.db, self.addon)
        self.assertAlmostEqual(report.median, -16.0)
        self.assertEqual(len(report.outliers), 1)
        self.assertIn("曲2", report.outliers[0])
        self.assertAlmostEqual(report.spread, 8.5)

        addon = self.db.load_addon(self.addon.id)
        flagged = builder.addon_outlier_song_ids(addon)
        songs = {song.display_name: song for c in addon.categories for song in c.songs}
        self.assertIn(songs["曲2"].id, flagged)
        self.assertNotIn(songs["曲0"].id, flagged)

    def test_そろっていれば浮いている曲は出ない(self):
        with self._measure_as([-16.0, -16.5, -15.5]):
            report = builder.measure_loudness(self.db, self.addon)
        self.assertEqual(report.outliers, [])
        self.assertFalse(report.scattered)

    def test_二曲しかなければ浮いている判定はしない(self):
        # 中央値がちょうど真ん中に来るので、離れていれば両方が挙がってしまう。
        # 「どれが浮いているか」を知りたいのに全部挙がるのでは意味がない。
        self.db.delete_song(self.songs[2].id)
        addon = self.db.load_addon(self.addon.id)
        with self._measure_as([-16.0, -26.0]):
            report = builder.measure_loudness(self.db, addon)

        self.assertEqual(report.outliers, [], "2 曲で両方を浮いていると言っている")
        self.assertTrue(report.scattered, "ばらついている事実を伝えていない")
        self.assertAlmostEqual(report.spread, 10.0)
        self.assertEqual(builder.addon_outlier_song_ids(self.db.load_addon(addon.id)), set())

    def test_半分を超えるなら印を付けない(self):
        # 全体がばらついている状態。印を付けても選別の役に立たない。
        for index in range(3):
            self.add_song(self.addon, self.category_id, f"追加{index}", f"more{index}.mp3")
        addon = self.db.load_addon(self.addon.id)
        with self._measure_as([-8.0, -8.0, -8.0, -24.0, -24.0, -24.0]):
            report = builder.measure_loudness(self.db, addon)

        self.assertEqual(report.outliers, [])
        self.assertTrue(report.scattered)
        self.assertEqual(builder.addon_outlier_song_ids(self.db.load_addon(addon.id)), set())

    def test_測れない曲は警告にして続ける(self):
        from unittest import mock

        def flaky(path):
            if "song1" in str(path):
                raise audio.AudioError("無音に近すぎて測れません")
            return -16.0

        with mock.patch.object(audio, "measure_loudness", flaky):
            report = builder.measure_loudness(self.db, self.addon)
        self.assertEqual(report.measured, 2)
        self.assertEqual(len(report.failed), 1)

    def test_未測定の曲は浮いている判定に含めない(self):
        addon = self.db.load_addon(self.addon.id)
        self.assertIsNone(addon.categories[0].songs[0].loudness_lufs)
        self.assertEqual(builder.addon_outlier_song_ids(addon), set())
        self.assertIsNone(builder.loudness_median(addon))


class WaveformCacheTest(ToolTestCase):
    """波形 PNG のキャッシュ鍵。ffmpeg は呼ばない。"""

    def test_中身が変わればキャッシュ鍵も変わる(self):
        # 同じパスのまま差し替わることがある（取り込み直し）。パスだけを鍵にすると
        # 古い波形を出し続けることになる。
        source = self.make_audio("wave.ogg")
        first = waveform._cache_key(source, 0.0, None, 1200, 160, waveform.WAVE_COLOR)

        source.write_bytes(b"OggS" + b"\x02" * 128)
        future = time.time() + 10
        os.utime(source, (future, future))
        second = waveform._cache_key(source, 0.0, None, 1200, 160, waveform.WAVE_COLOR)
        self.assertNotEqual(first, second)

    def test_表示範囲ごとに別の鍵になる(self):
        source = self.make_audio("wave.ogg")
        whole = waveform._cache_key(source, 0.0, None, 1200, 160, waveform.WAVE_COLOR)
        part = waveform._cache_key(source, 30.0, 5.0, 1200, 160, waveform.WAVE_COLOR)
        self.assertNotEqual(whole, part)

    def test_古い波形から順に捨てる(self):
        # 残す枚数は設定から読む（`CACHE_LIMIT` は設定が読めないときの既定）。
        limit = waveform.cache_limit()
        cache = self.tmp / "wavecache"
        cache.mkdir()
        for index in range(limit + 5):
            png = cache / f"{index:03d}.png"
            png.write_bytes(b"\x89PNG")
            os.utime(png, (index, index))
        waveform._prune_cache(cache)
        self.assertEqual(len(list(cache.glob("*.png"))), limit)
        # 新しいほう（番号の大きいほう）が残る
        self.assertTrue((cache / f"{limit + 4:03d}.png").is_file())


class SilenceParseTest(ToolTestCase):
    """silencedetect のログの読み取り。ffmpeg 本体は呼ばない。"""

    def _with_stderr(self, text: str):
        from unittest import mock

        class Result:
            returncode = 0
            stderr = text.encode("utf-8")
            stdout = b""

        return mock.patch.object(audio, "_run", lambda *_a, **_k: Result())

    def test_無音区間を読み取る(self):
        log = (
            "[silencedetect @ 0x1] silence_start: 0\n"
            "[silencedetect @ 0x1] silence_end: 1.5 | silence_duration: 1.5\n"
            "[silencedetect @ 0x1] silence_start: 100.25\n"
            "[silencedetect @ 0x1] silence_end: 103 | silence_duration: 2.75\n"
        )
        with self._with_stderr(log), self._fake_ffmpeg():
            ranges = audio.detect_silence(self.make_audio("a.ogg"))
        self.assertEqual(ranges, [(0.0, 1.5), (100.25, 103.0)])

    def test_末尾で切れた無音は曲の終わりまでとして扱う(self):
        log = "[silencedetect @ 0x1] silence_start: 120.5\n"
        with self._with_stderr(log), self._fake_ffmpeg():
            ranges = audio.detect_silence(self.make_audio("a.ogg"))
        self.assertEqual(ranges, [(120.5, FAKE_DURATION)])

    def test_前後の無音だけを候補にする(self):
        log = (
            "silence_start: 0\nsilence_end: 2 | silence_duration: 2\n"
            "silence_start: 50\nsilence_end: 52 | silence_duration: 2\n"
            "silence_start: 118\nsilence_end: 123.5 | silence_duration: 5.5\n"
        )
        with self._with_stderr(log), self._fake_ffmpeg():
            begin, end = audio.suggest_trim_range(self.make_audio("a.ogg"), FAKE_DURATION)
        # 途中（50〜52秒）の無音は触らない
        self.assertEqual((begin, end), (2.0, 118.0))

    def test_全部無音なら元のままにする(self):
        log = "silence_start: 0\nsilence_end: 123.5 | silence_duration: 123.5\n"
        with self._with_stderr(log), self._fake_ffmpeg():
            begin, end = audio.suggest_trim_range(self.make_audio("a.ogg"), FAKE_DURATION)
        self.assertEqual((begin, end), (0.0, FAKE_DURATION))

    def _fake_ffmpeg(self):
        from unittest import mock

        return mock.patch.object(audio, "ffmpeg_path", lambda: Path("ffmpeg"))
