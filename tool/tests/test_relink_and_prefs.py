# -*- coding: utf-8 -*-
"""元ファイルの付け替え・サイズの見積り・エディタ自身の設定。

どれも「50 曲を相手にすると手作業では回らない」ところを埋めるもの。
"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from helpers import IsolatedTestCase, ToolTestCase

from bgm_tool import (
    audio,
    builder,
    cachetools,
    paths,
    preferences,
    relink,
    settings as settings_module,
)


class RelinkTest(ToolTestCase):
    """素材フォルダを動かしたあとの付け替え。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "戦闘")
        self.songs = [
            self.add_song(self.addon, self.category_id, f"曲{index}", f"song{index}.ogg")
            for index in range(1, 4)
        ]
        self.addon = self.db.load_addon(self.addon.id)

    def _move_sources(self, target_name: str = "moved") -> Path:
        """素材フォルダごと別の場所へ動かす（引っ越しの再現）。"""
        moved = self.tmp / target_name
        shutil.move(str(self.source_dir), str(moved))
        self.source_dir.mkdir(exist_ok=True)
        return moved

    def test_missing_songs_finds_them_all(self):
        self.assertEqual(relink.missing_songs(self.addon), [])
        self._move_sources()
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(len(relink.missing_songs(addon)), 3)

    def test_plan_matches_by_name_and_apply_writes_new_paths(self):
        moved = self._move_sources()
        addon = self.db.load_addon(self.addon.id)

        matches = relink.plan(addon, moved)
        self.assertEqual(len(matches), 3)
        self.assertTrue(all(match.found for match in matches))
        # 動かしただけなのでサイズは一致する。長さを測り直す必要がない。
        self.assertTrue(all(match.same_size for match in matches))

        report = relink.apply(self.db, matches)
        self.assertEqual(report.relinked, 3)
        self.assertEqual(report.failed, [])

        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(relink.missing_songs(addon), [])
        for song in addon.categories[0].songs:
            self.assertEqual(Path(song.source_file_path).parent, moved)

    def test_plan_reports_songs_it_cannot_find(self):
        moved = self._move_sources()
        # 1 つだけ消してしまう。
        (moved / "song2.ogg").unlink()
        addon = self.db.load_addon(self.addon.id)

        matches = relink.plan(addon, moved)
        lost = [match for match in matches if not match.found]
        self.assertEqual([match.display_name for match in lost], ["曲2"])

        # 見つかったぶんだけ付け替える。見つからないものは触らない。
        report = relink.apply(self.db, [m for m in matches if m.found])
        self.assertEqual(report.relinked, 2)
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(
            [song.display_name for song in relink.missing_songs(addon)], ["曲2"]
        )

    def test_same_name_in_two_folders_prefers_the_matching_tail(self):
        """`戦闘/theme.ogg` を探しているなら `新素材/戦闘/theme.ogg` を採る。"""
        nested = self.source_dir / "戦闘"
        nested.mkdir()
        original = nested / "theme.ogg"
        original.write_bytes(b"OggS" + b"\x00" * 64)
        song = self.db.add_song(
            category_id=self.category_id,
            display_name="テーマ",
            source_file_path=str(original),
            duration_seconds=100.0,
        )
        self.assertTrue(song.id)

        moved = self.tmp / "新素材"
        (moved / "戦闘").mkdir(parents=True)
        (moved / "街").mkdir(parents=True)
        for folder in ("戦闘", "街"):
            (moved / folder / "theme.ogg").write_bytes(b"OggS" + b"\x00" * 64)
        original.unlink()

        addon = self.db.load_addon(self.addon.id)
        matches = {m.display_name: m for m in relink.plan(addon, moved)}
        picked = matches["テーマ"]
        self.assertEqual(picked.new_path, moved / "戦闘" / "theme.ogg")
        # 同名が複数あったことは画面に出せるようにしておく。
        self.assertTrue(picked.ambiguous)

    def test_shorter_replacement_trims_the_edit_range(self):
        """差し替えで曲が短くなったら区間を詰める。

        放っておくと、次に音源エディタで保存しようとしたときに
        「終了位置が曲の長さを超えています」で弾かれて直せなくなる。
        """
        song = self.songs[0]
        self.db.set_song_edit(song.id, edit_start=10.0, edit_end=100.0)

        moved = self._move_sources()
        # 中身を変えてサイズを変える（＝長さを測り直す経路に入る）。
        (moved / "song1.ogg").write_bytes(b"OggS" + b"\x00" * 8)

        addon = self.db.load_addon(self.addon.id)
        matches = [m for m in relink.plan(addon, moved) if m.display_name == "曲1"]
        self.assertFalse(matches[0].same_size)

        # 測り直した長さを 30 秒にする（helpers の既定は 123.5 秒）。
        import unittest.mock as mock

        with mock.patch.object(audio, "probe_duration", lambda _p: 30.0):
            report = relink.apply(self.db, matches)

        self.assertEqual(report.relinked, 1)
        self.assertEqual(len(report.changed), 1)
        updated = self.db.get_song(song.id)
        self.assertAlmostEqual(updated.duration_seconds, 30.0)
        self.assertIsNone(updated.edit_end)  # 末尾ちょうどは「最後まで」に畳まれる

    def test_scan_ignores_files_that_are_not_audio(self):
        (self.source_dir / "メモ.txt").write_text("これは音声ではない", encoding="utf-8")
        found = relink.scan_folder(self.source_dir)
        self.assertIn("song1.ogg", found)
        self.assertNotIn("メモ.txt", found)


class SizeEstimateTest(ToolTestCase):
    """出来上がるパックの大きさの見積り。"""

    def setUp(self) -> None:
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "街")
        self.song = self.add_song(self.addon, self.category_id, "曲", "song.ogg")
        self.addon = self.db.load_addon(self.addon.id)

    def test_unbuilt_songs_are_predicted_from_length(self):
        estimate = builder.estimate_pack(self.addon)
        self.assertEqual(estimate.predicted_songs, 1)
        self.assertFalse(estimate.is_exact)
        # 123.5 秒 × 86kbps（標準・モノラル）はおおよそ 1.3MB。
        expected = 123.5 * audio.quality_kbps("standard", mono=True) * 1000 / 8
        self.assertAlmostEqual(estimate.predicted, int(expected), delta=2)

    def test_lowering_the_quality_lowers_the_estimate(self):
        """**ここが本題。** 下げた結果が次の生成まで出てこないと、
        何 MB 減るのかを見て決められない。"""
        before = builder.estimate_pack(self.addon).total
        self.db.set_audio_options(self.addon.id, False, True, audio_quality="small")
        after = builder.estimate_pack(self.db.load_addon(self.addon.id)).total
        self.assertLess(after, before)

    def test_mono_is_estimated_smaller_than_stereo(self):
        self.db.set_audio_options(self.addon.id, False, False)
        stereo = builder.estimate_pack(self.db.load_addon(self.addon.id)).total
        self.db.set_audio_options(self.addon.id, False, True)
        mono = builder.estimate_pack(self.db.load_addon(self.addon.id)).total
        self.assertLess(mono, stereo)

    def test_built_songs_are_counted_as_measured(self):
        cached = builder.build_cache_path(self.addon, self.song)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(b"x" * 4096)
        self.db.set_song_build_state(
            self.song.id, builder.build_key(self.addon, self.song), 100.0
        )
        estimate = builder.estimate_pack(self.db.load_addon(self.addon.id))
        self.assertEqual(estimate.predicted_songs, 0)
        self.assertTrue(estimate.is_exact)
        self.assertEqual(estimate.measured, 4096)

    def test_stale_cache_falls_back_to_the_prediction(self):
        """加工済みファイルはあるが、そのあと設定を変えた場合。

        古いファイルの大きさをそのまま出すと、変えた設定が反映されない。
        """
        cached = builder.build_cache_path(self.addon, self.song)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(b"x" * 4096)
        self.db.set_song_build_state(
            self.song.id, builder.build_key(self.addon, self.song), 100.0
        )
        self.db.set_audio_options(self.addon.id, False, True, audio_quality="high")
        estimate = builder.estimate_pack(self.db.load_addon(self.addon.id))
        self.assertEqual(estimate.predicted_songs, 1)
        self.assertEqual(estimate.measured, 0)

    def test_size_helper_still_returns_the_total(self):
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(
            builder.estimate_pack_size(addon), builder.estimate_pack(addon).total
        )


class QualityKbpsTest(IsolatedTestCase):
    def test_mono_is_smaller_than_stereo_for_every_quality(self):
        for key, _label, _q, _kbps in audio.QUALITY_CHOICES:
            self.assertLess(
                audio.quality_kbps(key, mono=True), audio.quality_kbps(key, mono=False)
            )

    def test_mono_is_not_simply_half(self):
        """ステレオの Vorbis は左右の相関を使って詰めるので、半分にはならない。

        実測（2026-08-12）では 0.49〜0.61 倍だった。ここが 0.5 ちょうどに
        直されていたら、その根拠が失われている。
        """
        ratio = audio.quality_kbps("standard", mono=True) / audio.quality_kbps("standard")
        self.assertGreater(ratio, 0.45)
        self.assertLess(ratio, 0.7)

    def test_unknown_key_falls_back_to_standard(self):
        self.assertEqual(audio.quality_kbps("なにこれ"), audio.quality_kbps("standard"))
        self.assertEqual(
            audio.quality_kbps("なにこれ", mono=True), audio.quality_kbps("standard", mono=True)
        )


class EditorSettingsTest(ToolTestCase):
    """エディタ自身の設定と、自分で作った EQ プリセット。"""

    def test_defaults_are_present(self):
        loaded = preferences.load()
        self.assertTrue(loaded["editor_packed_sound"])
        self.assertTrue(loaded["editor_follow_cursor"])
        self.assertTrue(loaded["editor_scrub"])
        # 窓の姿は「設定」ではなく「状態」なので settings.json 側。
        self.assertEqual(settings_module.load()["editor_geometry"], "")

    def test_update_only_touches_the_given_keys(self):
        settings_module.update(output_dir="C:/どこか")
        settings_module.update(editor_geometry="1400x900+10+10")
        loaded = settings_module.load()
        self.assertEqual(loaded["output_dir"], "C:/どこか")
        self.assertEqual(loaded["editor_geometry"], "1400x900+10+10")

    def test_presets_round_trip(self):
        from bgm_tool import equalizer

        eq = equalizer.Equalizer(
            mode=equalizer.MODE_PARAMETRIC,
            highpass=80,
            parametric=(equalizer.Band(frequency=250.0, gain=-4.0, q=1.2),),
        )
        settings_module.save_eq_preset("うちの素材用", eq.to_json())
        presets = settings_module.load_eq_presets()
        self.assertEqual([name for name, _ in presets], ["うちの素材用"])

        restored = equalizer.Equalizer.from_json(presets[0][1])
        # **バンドごと戻ること。** ここが落ちると、保存する意味がほぼ無い。
        self.assertEqual(restored.mode, equalizer.MODE_PARAMETRIC)
        self.assertEqual(restored.highpass, 80)
        self.assertEqual(len(restored.parametric), 1)
        self.assertAlmostEqual(restored.parametric[0].frequency, 250.0)

    def test_same_name_overwrites_instead_of_piling_up(self):
        settings_module.save_eq_preset("同じ名前", '{"mode": "off"}')
        settings_module.save_eq_preset("同じ名前", '{"mode": "graphic"}')
        presets = settings_module.load_eq_presets()
        self.assertEqual(len(presets), 1)
        self.assertIn("graphic", presets[0][1])

    def test_empty_name_is_refused(self):
        with self.assertRaises(ValueError):
            settings_module.save_eq_preset("   ", "{}")

    def test_delete_removes_only_that_one(self):
        settings_module.save_eq_preset("A", "{}")
        settings_module.save_eq_preset("B", "{}")
        settings_module.delete_eq_preset("A")
        self.assertEqual([name for name, _ in settings_module.load_eq_presets()], ["B"])

    def test_the_oldest_falls_off_at_the_limit(self):
        for index in range(settings_module.MAX_USER_PRESETS + 5):
            settings_module.save_eq_preset(f"P{index}", "{}")
        presets = settings_module.load_eq_presets()
        self.assertEqual(len(presets), settings_module.MAX_USER_PRESETS)
        self.assertNotIn("P0", [name for name, _ in presets])
        self.assertIn(f"P{settings_module.MAX_USER_PRESETS + 4}", [n for n, _ in presets])

    def test_broken_entries_are_skipped_not_fatal(self):
        """設定ファイルに妙な値が 1 つ入っただけで開けなくなっては困る。"""
        path = paths.data_dir() / "settings.json"
        path.write_text(
            json.dumps(
                {"eq_presets": [{"name": "良い", "eq": "{}"}, "壊れている", {"eq": "名前が無い"}]},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.assertEqual([name for name, _ in settings_module.load_eq_presets()], ["良い"])


class PreferencesTest(ToolTestCase):
    """設定の表そのもの。**画面はこの表しか見ない**ので、ここが正しければ画面も正しい。"""

    def test_every_setting_has_a_tab_that_exists(self):
        for setting in preferences.SETTINGS:
            self.assertIn(setting.group, preferences.GROUPS, setting.key)

    def test_every_group_has_at_least_one_setting(self):
        """空のタブが出ると「壊れている」ようにしか見えない。"""
        for group in preferences.GROUPS:
            self.assertTrue(preferences.in_group(group), group)

    def test_defaults_survive_a_round_trip(self):
        loaded = preferences.load()
        for setting in preferences.SETTINGS:
            self.assertEqual(loaded[setting.key], setting.default, setting.key)

    def test_values_out_of_range_are_clamped_not_refused(self):
        """設定ファイルに妙な値が 1 つ入っただけで画面が開かないのは割に合わない。"""
        preferences.save({"build_workers": 999, "grab_pixels": -5})
        loaded = preferences.load()
        self.assertEqual(loaded["build_workers"], preferences.BY_KEY["build_workers"].maximum)
        self.assertEqual(loaded["grab_pixels"], preferences.BY_KEY["grab_pixels"].minimum)

    def test_garbage_falls_back_to_the_default(self):
        settings_module.update(play_window_seconds="あ", editor_scrub="はい")
        loaded = preferences.load()
        self.assertEqual(loaded["play_window_seconds"], 30)
        # bool は Python の真偽で見るので、空でない文字列は True。
        self.assertTrue(loaded["editor_scrub"])

    def test_unknown_choice_falls_back(self):
        preferences.save({"preview_sample_rate": 12345})
        self.assertEqual(preferences.get("preview_sample_rate"), 44100)

    def test_reset_can_target_a_single_tab(self):
        preferences.save({"grab_pixels": 20, "build_workers": 4})
        preferences.reset("表示と操作")
        self.assertEqual(preferences.get("grab_pixels"), 10)
        self.assertEqual(preferences.get("build_workers"), 4, "他のタブまで戻している")

    def test_reset_without_a_group_restores_everything(self):
        preferences.save({"grab_pixels": 20, "build_workers": 4})
        preferences.reset()
        self.assertEqual(preferences.get("grab_pixels"), 10)
        self.assertEqual(preferences.get("build_workers"), 0)

    def test_unknown_key_is_a_mistake_not_a_default(self):
        with self.assertRaises(KeyError):
            preferences.get("そんな設定はない")

    def test_saving_settings_does_not_clobber_state(self):
        """設定と状態は同じファイルに同居している。片方が片方を消してはいけない。"""
        settings_module.update(editor_geometry="1200x800+0+0", output_dir="C:/出力")
        preferences.save({"grab_pixels": 12})
        state = settings_module.load()
        self.assertEqual(state["editor_geometry"], "1200x800+0+0")
        self.assertEqual(state["output_dir"], "C:/出力")


class PreferencesTakeEffectTest(ToolTestCase):
    """設定した値が**実際に使われている**か。表にあるだけでは意味がない。"""

    def test_build_workers_follows_the_setting(self):
        preferences.save({"build_workers": 3})
        self.assertEqual(builder.build_workers(50), 3)
        # 曲数より多くは立てない（3 曲しかないのに 3 本でよい）。
        self.assertEqual(builder.build_workers(2), 2)

    def test_build_workers_zero_means_automatic(self):
        preferences.save({"build_workers": 0})
        self.assertLessEqual(builder.build_workers(50), builder.MAX_BUILD_WORKERS)
        self.assertGreaterEqual(builder.build_workers(50), 1)

    def test_wavecache_limit_follows_the_setting(self):
        from bgm_tool import waveform

        preferences.save({"wavecache_limit": 120})
        self.assertEqual(waveform.cache_limit(), 120)

    def test_band_windows_follow_the_setting(self):
        from bgm_tool import waveform

        preferences.save({"band_sample_count": 3, "band_sample_seconds": 4.0})
        windows = waveform.band_sample_windows(0.0, 600.0)
        self.assertEqual(len(windows), 3)
        self.assertTrue(all(abs(length - 4.0) < 1e-6 for _begin, length in windows))

    def test_seam_threshold_follows_the_setting(self):
        from bgm_tool import loopfinder

        preferences.save({"seam_good_score": 85})
        self.assertAlmostEqual(loopfinder.good_score(), 0.85)


class CacheToolsTest(ToolTestCase):
    """キャッシュの棚卸しと掃除。"""

    def _fill(self, directory, count: int, size: int = 100) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for index in range(count):
            (directory / f"f{index}.bin").write_bytes(b"x" * size)

    def test_survey_counts_what_is_there(self):
        self._fill(paths.wavecache_dir(), 3, 200)
        entries = {entry.key: entry for entry in cachetools.survey()}
        self.assertEqual(entries["wavecache"].files, 3)
        self.assertEqual(entries["wavecache"].size, 600)

    def test_clear_empties_a_rebuildable_place(self):
        self._fill(paths.editor_temp_dir(), 4, 50)
        removed, freed = cachetools.clear("editor")
        self.assertEqual(removed, 4)
        self.assertEqual(freed, 200)
        entries = {entry.key: entry for entry in cachetools.survey()}
        self.assertEqual(entries["editor"].files, 0)
        # **フォルダそのものは残す。** 消す範囲を広げるほど事故の幅が広がる。
        self.assertTrue(paths.editor_temp_dir().is_dir())

    def test_the_stored_audio_cannot_be_cleared_from_here(self):
        """元ファイルを失ったときの最後の砦。ボタン 1 つで消せてはいけない。"""
        entries = {entry.key: entry for entry in cachetools.survey()}
        self.assertFalse(entries["audio"].rebuildable)
        with self.assertRaises(ValueError):
            cachetools.clear("audio")

    def test_build_cache_is_gathered_across_projects(self):
        addon = self.make_addon()
        category = self.db.add_category(addon.id, "街")
        song = self.add_song(addon, category, "曲", "song.ogg")
        addon = self.db.load_addon(addon.id)
        cached = builder.build_cache_path(addon, song)
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(b"x" * 1024)

        entries = {entry.key: entry for entry in cachetools.survey()}
        self.assertEqual(entries["build"].files, 1)
        self.assertEqual(entries["build"].size, 1024)

        removed, freed = cachetools.clear("build")
        self.assertEqual((removed, freed), (1, 1024))
        # 保管ファイルには触っていない。
        self.assertTrue(builder.managed_audio_path(addon, song).is_file())

    def test_unknown_place_is_a_mistake(self):
        with self.assertRaises(KeyError):
            cachetools.clear("どこそれ")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
