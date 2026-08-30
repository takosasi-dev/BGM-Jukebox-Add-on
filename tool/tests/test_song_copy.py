# -*- coding: utf-8 -*-
"""曲の複製と、音づくりの配り（エフェクトを含む）。"""

from __future__ import annotations

import unittest

from helpers import ToolTestCase

from bgm_tool import effects, equalizer
from bgm_tool.limits import MAX_SONGS_PER_CATEGORY, LimitError


class SongEffectsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("エフェクト")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")

    def test_保存したエフェクトが読み直しても残る(self):
        fx = effects.Effects(speed=1.25).add_node("reverb", variant=effects.REVERB_HALL, amount=40)
        self.db.set_song_effects(self.song.id, fx)
        self.assertEqual(self.db.get_song(self.song.id).effects, fx.normalized())

    def test_掛けていなければ列は空のまま(self):
        self.db.set_song_effects(self.song.id, effects.Effects())
        song = self.db.get_song(self.song.id)
        self.assertFalse(song.has_effects())
        self.assertFalse(song.has_any_edit())

    def test_エフェクトだけでも編集済みの印が付く(self):
        self.db.set_song_effects(self.song.id, effects.Effects().add_node("compress", amount=50))
        self.assertTrue(self.db.get_song(self.song.id).has_any_edit())

    def test_速さを変えると見込みの長さも変わる(self):
        self.db.set_song_effects(self.song.id, effects.Effects(speed=2.0))
        song = self.db.get_song(self.song.id)
        self.assertAlmostEqual(song.edited_duration(), song.duration_seconds / 2, places=3)

    def test_速さを変えるとフェードの上限も縮む(self):
        self.db.set_song_effects(self.song.id, effects.Effects(speed=2.0))
        song = self.db.get_song(self.song.id)
        # 元は 123.5 秒。2 倍速なら 61.75 秒しか無いので、80 秒のフェードは弾く。
        with self.assertRaises(ValueError):
            self.db.set_song_edit(song.id, fade_in=80.0)
        self.db.set_song_edit(song.id, fade_in=30.0)

    def test_エフェクトを変えると作り直しの鍵も変わる(self):
        from bgm_tool import builder

        addon = self.db.load_addon(self.addon.id)
        before = builder.build_key(addon, self.db.get_song(self.song.id))
        self.db.set_song_effects(self.song.id, effects.Effects(pitch=-2))
        addon = self.db.load_addon(self.addon.id)
        after = builder.build_key(addon, self.db.get_song(self.song.id))
        self.assertNotEqual(before, after)


class DuplicateSongTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("複製")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3", loop=True)
        self.db.set_song_edit(
            self.song.id, edit_start=10.0, edit_end=40.0, fade_in=1.0, fade_out=2.0,
            volume=0.4, cuts=[(20.0, 25.0)],
        )
        self.db.set_song_equalizer(self.song.id, equalizer.Equalizer(highpass=80))
        self.db.set_song_effects(self.song.id, effects.Effects().add_node("compress", amount=60))

    def test_編集の中身をそのまま引き継ぐ(self):
        copy = self.db.duplicate_song(self.song.id)
        self.assertAlmostEqual(copy.edit_start, 10.0)
        self.assertAlmostEqual(copy.edit_end, 40.0)
        self.assertAlmostEqual(copy.fade_in, 1.0)
        self.assertAlmostEqual(copy.volume, 0.4)
        self.assertEqual(copy.cuts, ((20.0, 25.0),))
        self.assertEqual(copy.equalizer.highpass, 80)
        compress_amounts = [
            n.params["amount"] for branch in copy.effects.effective_board()
            for n in branch if n.kind == "compress"
        ]
        self.assertEqual(compress_amounts, [60.0])
        self.assertTrue(copy.loop)

    def test_名前は指定できて既定はコピー(self):
        self.assertTrue(self.db.duplicate_song(self.song.id).display_name.endswith("のコピー"))
        self.assertEqual(
            self.db.duplicate_song(self.song.id, "短い版").display_name, "短い版"
        )

    def test_slugとイベント名は新しく採る(self):
        copy = self.db.duplicate_song(self.song.id)
        original = self.db.get_song(self.song.id)
        self.assertNotEqual(copy.slug, original.slug)
        self.assertNotEqual(copy.sound_event_id, original.sound_event_id)
        self.assertTrue(copy.sound_event_id.startswith("bgmjb."))

    def test_保管済みの音声ファイルも複製されて開ける(self):
        # slug ごとの置き場なので、新しい slug を採る複製はコピーしないと
        # 波形エディタが「保管済みの音声ファイルが見つかりません」で開けなくなる。
        from bgm_tool import builder

        copy = self.db.duplicate_song(self.song.id)
        addon = self.db.load_addon(self.addon.id)
        original_path = builder.managed_audio_path(addon, self.song)
        copy_path = builder.managed_audio_path(addon, copy)
        self.assertTrue(original_path.is_file())
        self.assertTrue(copy_path.is_file())
        self.assertNotEqual(original_path, copy_path)

    def test_元ファイルは共有する(self):
        copy = self.db.duplicate_song(self.song.id)
        self.assertEqual(copy.source_file_path, self.db.get_song(self.song.id).source_file_path)

    def test_作り直しの控えは引き継がない(self):
        # 加工済み .ogg は slug ごとに置くので、複製したぶんはまだ無い。
        # 引き継ぐと「作ってあることになっているのに無い」状態になる。
        self.db.conn.execute(
            "UPDATE songs SET build_key = 'あ', build_duration = 9 WHERE id = ?",
            (self.song.id,),
        )
        copy = self.db.duplicate_song(self.song.id)
        self.assertEqual(copy.build_key, "")
        self.assertIsNone(copy.build_duration)

    def test_同じカテゴリの末尾に入る(self):
        copy = self.db.duplicate_song(self.song.id)
        addon = self.db.load_addon(self.addon.id)
        songs = addon.categories[0].songs
        self.assertEqual(copy.category_id, self.category)
        self.assertEqual(songs[-1].id, copy.id)

    def test_曲数の上限は複製でも守る(self):
        for index in range(MAX_SONGS_PER_CATEGORY - 1):
            self.add_song(self.addon, self.category, f"詰め物{index}", f"x{index}.mp3")
        with self.assertRaises(LimitError):
            self.db.duplicate_song(self.song.id)


class CopySettingsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("配る")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.source = self.add_song(self.addon, self.category, "元", "a.mp3")
        self.target = self.add_song(self.addon, self.category, "先", "b.mp3")
        self.db.set_song_effects(self.source.id, effects.Effects().add_node("reverb", variant=effects.REVERB_ROOM))
        self.db.set_song_equalizer(self.source.id, equalizer.Equalizer(highpass=40))
        self.db.set_song_edit(self.source.id, edit_start=5.0, fade_in=3.0, volume=0.6)

    def test_エフェクトも一緒に配る(self):
        self.db.copy_song_settings(self.source.id, [self.target.id])
        target = self.db.get_song(self.target.id)
        reverb_variants = [
            n.params["variant"] for branch in target.effects.effective_board()
            for n in branch if n.kind == "reverb"
        ]
        self.assertEqual(reverb_variants, [effects.REVERB_ROOM])
        self.assertEqual(target.equalizer.highpass, 40)
        self.assertAlmostEqual(target.fade_in, 3.0)
        self.assertAlmostEqual(target.volume, 0.6)

    def test_区間とカットは配らない(self):
        self.db.copy_song_settings(self.source.id, [self.target.id])
        self.assertAlmostEqual(self.db.get_song(self.target.id).edit_start, 0.0)

    def test_速さを配ると貼り先のフェードもそれに合わせて詰まる(self):
        # 貼り先を短く切っておき、そこへ「2 倍速 + 長いフェード」を配る。
        self.db.set_song_edit(self.target.id, edit_start=0.0, edit_end=20.0)
        self.db.set_song_effects(self.source.id, effects.Effects(speed=2.0))
        self.db.set_song_edit(self.source.id, edit_start=0.0, fade_in=30.0)
        self.db.copy_song_settings(self.source.id, [self.target.id])
        target = self.db.get_song(self.target.id)
        # 20 秒を 2 倍速にすると 10 秒。フェードもそこまでしか入らない。
        self.assertLessEqual(target.fade_in, 10.0 + 1e-6)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
