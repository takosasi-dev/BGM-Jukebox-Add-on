# -*- coding: utf-8 -*-
"""改善分の検証: 音声加工・一括追加・.mcaddon 取り込み・バックアップ・サイズ見積り。"""

from __future__ import annotations

import json
import shutil
import unittest
import zipfile
from pathlib import Path

from helpers import CONVERSIONS, IsolatedTestCase, ToolTestCase

from bgm_tool import audio, builder, bulk, mcaddon_import, paths


class AudioOptionsTest(IsolatedTestCase):
    def test_defaults_are_a_noop(self):
        self.assertTrue(audio.AudioOptions().is_noop())
        self.assertEqual(audio.AudioOptions().filter_chain(), "")

    def test_volume_becomes_a_filter(self):
        options = audio.AudioOptions(volume=0.5)
        self.assertFalse(options.is_noop())
        self.assertEqual(options.filter_chain(), "volume=0.5000")

    def test_loudnorm_targets_music_loudness(self):
        chain = audio.AudioOptions(normalize_loudness=True).filter_chain()
        self.assertIn("loudnorm", chain)
        self.assertIn("I=-16", chain, "放送向けの既定値 -24 LUFS は BGM には静かすぎる")

    def test_loudnorm_runs_before_volume(self):
        chain = audio.AudioOptions(volume=0.5, normalize_loudness=True).filter_chain()
        self.assertEqual(chain, "loudnorm=I=-16:TP=-1.5:LRA=11,volume=0.5000")

    def test_mono_uses_an_explicit_mix(self):
        """-ac 1 任せだと実装依存の係数が掛かるので、係数を明示する。"""
        options = audio.AudioOptions(mono=True)
        self.assertFalse(options.is_noop())
        self.assertEqual(options.filter_chain(2), "pan=mono|c0=0.5*c0+0.5*c1")

    def test_mono_is_skipped_for_mono_sources(self):
        self.assertEqual(audio.AudioOptions(mono=True).filter_chain(1), "")

    def test_trim_silence_removes_both_ends(self):
        """silenceremove は先頭しか扱えないので、末尾は areverse で挟んで落とす。"""
        chain = audio.AudioOptions(trim_silence=True).filter_chain()
        self.assertEqual(chain.count("silenceremove"), 2)
        self.assertEqual(chain.count("areverse"), 2)
        self.assertTrue(chain.endswith("areverse"), "反転したまま出力してはいけない")

    def test_trim_silence_runs_before_normalization(self):
        """無音を含んだまま測るとラウドネスの値がぶれる。"""
        chain = audio.AudioOptions(trim_silence=True, normalize_loudness=True).filter_chain()
        self.assertLess(chain.index("silenceremove"), chain.index("loudnorm"))

    def test_only_trimming_changes_the_duration(self):
        self.assertTrue(audio.AudioOptions(trim_silence=True).changes_duration())
        for options in (
            audio.AudioOptions(mono=True),
            audio.AudioOptions(volume=0.5),
            audio.AudioOptions(normalize_loudness=True),
            audio.AudioOptions(quality=3),
        ):
            self.assertFalse(options.changes_duration(), options)

    def test_mono_runs_before_loudness_normalization(self):
        """loudnorm には「実際に出力される音」を測らせる。"""
        chain = audio.AudioOptions(mono=True, normalize_loudness=True, volume=0.5).filter_chain(2)
        self.assertEqual(
            chain,
            "pan=mono|c0=0.5*c0+0.5*c1,loudnorm=I=-16:TP=-1.5:LRA=11,volume=0.5000",
        )


class BakedVolumeTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("音量テスト")
        self.category = self.db.add_category(self.addon.id, "カテゴリ")

    def test_catalog_always_says_volume_1(self):
        """音量は .ogg に焼き込むので、カタログに実値を書くと二重に掛かる。"""
        self.add_song(self.addon, self.category, "静かな曲", "quiet.mp3", volume=0.4)
        result = builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)

        with zipfile.ZipFile(result.mcaddon_path) as archive:
            catalog = json.loads(
                archive.read("BgmJukeboxBP/data/bgm_catalog.json").decode("utf-8")
            )
        song = catalog["categories"][0]["songs"][0]
        self.assertEqual(song["volume"], 1)

    def test_song_options_combine_song_and_project_settings(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3", volume=0.6)
        self.db.set_audio_options(self.addon.id, normalize_loudness=True, mono=True)
        addon = self.db.load_addon(self.addon.id)

        options = builder.song_audio_options(addon, song)
        self.assertAlmostEqual(options.volume, 0.6)
        self.assertTrue(options.normalize_loudness)
        self.assertTrue(options.mono)

    def test_audio_options_survive_a_reload(self):
        self.db.set_audio_options(self.addon.id, normalize_loudness=True, mono=False)
        addon = self.db.load_addon(self.addon.id)
        self.assertTrue(addon.normalize_loudness)
        self.assertFalse(addon.mono)

    def test_audio_quality_is_stored_and_applied(self):
        self.assertEqual(self.db.load_addon(self.addon.id).audio_quality, "standard")

        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=False, mono=False, audio_quality="small"
        )
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(addon.audio_quality, "small")

        options = builder.song_audio_options(addon, song)
        self.assertEqual(options.quality, 3)
        self.assertFalse(options.is_noop(), "音質を変えたら再エンコードが要る")

    def test_128kbps_quality_is_available(self):
        """素材が 128kbps の mp3 のときに、それより上げても意味が無い。"""
        self.assertEqual(audio.QUALITY_BY_KEY["medium"], 4)

        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=False, mono=False, audio_quality="medium"
        )
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(builder.song_audio_options(addon, song).quality, 4)

    def test_quality_choices_are_ordered_high_to_low(self):
        rates = [kbps for _key, _label, _q, kbps in audio.QUALITY_CHOICES]
        self.assertEqual(rates, sorted(rates, reverse=True))
        qualities = [q for _key, _label, q, _kbps in audio.QUALITY_CHOICES]
        self.assertEqual(qualities, sorted(qualities, reverse=True))
        self.assertEqual(len(set(qualities)), len(qualities), "-q:a が重複している")

    def test_invalid_audio_quality_is_rejected(self):
        with self.assertRaises(ValueError):
            self.db.set_audio_options(
                self.addon.id, normalize_loudness=False, mono=False, audio_quality="lossless"
            )

    def test_trim_silence_is_stored_and_applied(self):
        self.assertFalse(self.db.load_addon(self.addon.id).trim_silence)

        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=False, mono=False, trim_silence=True
        )
        addon = self.db.load_addon(self.addon.id)
        self.assertTrue(addon.trim_silence)
        self.assertTrue(builder.song_audio_options(addon, song).trim_silence)

    def test_other_audio_options_are_kept_when_only_quality_changes(self):
        """引数を省略した項目を既定値で踏み潰さないこと。"""
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=True, mono=True, trim_silence=True
        )
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=True, mono=True, audio_quality="small"
        )
        addon = self.db.load_addon(self.addon.id)
        self.assertTrue(addon.trim_silence, "音質だけ変えたつもりが無音カットまで戻っている")
        self.assertEqual(addon.audio_quality, "small")

    def test_packed_duration_is_remeasured_only_when_trimming(self):
        """長さが変わる加工のときだけ測り直す（毎曲 ffprobe を呼ぶと遅い）。"""
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        target = self.tmp / "packed.ogg"
        target.write_bytes(b"OggS" + b"\x00" * 64)

        self.assertIsNone(
            builder.measure_packed_duration(target, song, audio.AudioOptions(mono=True), [])
        )
        self.assertIsNotNone(
            builder.measure_packed_duration(
                target, song, audio.AudioOptions(trim_silence=True), []
            )
        )

    def test_unmeasurable_duration_falls_back_with_a_warning(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        missing = self.tmp / "missing.ogg"
        warnings = []

        result = builder.measure_packed_duration(
            missing, song, audio.AudioOptions(trim_silence=True), warnings
        )
        self.assertIsNone(result, "測れなくても生成は続ける")
        self.assertEqual(len(warnings), 1)
        self.assertIn("長さ", warnings[0])

    def test_catalog_uses_the_measured_duration(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        addon = self.db.load_addon(self.addon.id)

        catalog = builder.build_catalog_dict(addon, {song.id: song}, {song.id: 42.0})
        self.assertEqual(catalog["categories"][0]["songs"][0]["duration_seconds"], 42)

    def test_preview_applies_the_project_audio_options(self):
        """試聴で鳴らすのは加工後の音でなければ、音量を詰める役に立たない。"""
        song = self.add_song(self.addon, self.category, "曲", "a.mp3", volume=0.4)
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=True, mono=True, trim_silence=True
        )
        addon = self.db.load_addon(self.addon.id)

        target = self.tmp / "preview.ogg"
        builder.build_preview(addon, self.db.get_song(song.id), target)

        self.assertTrue(target.is_file())
        options = CONVERSIONS[-1]["options"]
        self.assertAlmostEqual(options.volume, 0.4)
        self.assertTrue(options.normalize_loudness)
        self.assertTrue(options.mono)
        self.assertTrue(options.trim_silence)

    def test_preview_reports_a_missing_source(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        addon = self.db.load_addon(self.addon.id)
        Path(song.source_file_path).unlink()
        builder.managed_audio_path(addon, song).unlink()

        with self.assertRaises(builder.GenerateError):
            builder.build_preview(addon, song, self.tmp / "preview.ogg")

    def test_default_quality_keeps_the_copy_fast_path(self):
        addon = self.db.load_addon(self.addon.id)
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        self.db.set_audio_options(addon.id, normalize_loudness=False, mono=False)
        addon = self.db.load_addon(addon.id)
        addon.mono = False  # 既定の ON を切って、加工なしの状態にする
        options = builder.song_audio_options(addon, song)
        self.assertTrue(options.is_noop())

    def test_managed_file_is_kept_unprocessed(self):
        """保管ファイルは加工なしのまま。設定を変えても効果が二重に掛からない。"""
        song = self.add_song(self.addon, self.category, "曲", "a.mp3", volume=0.5)
        addon = self.db.load_addon(self.addon.id)
        managed = builder.managed_audio_path(addon, song)
        before = managed.read_bytes()

        builder.generate(self.db, addon, self.output_dir)
        self.assertEqual(managed.read_bytes(), before, "生成で保管ファイルを書き換えない")


class BulkAddTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("一括テスト")
        self.category = self.db.add_category(self.addon.id, "カテゴリ")

    def test_adds_all_files_with_names_from_filenames(self):
        files = [self.make_audio(f"track{i}.mp3") for i in range(3)]
        added, warnings = bulk.add_songs(self.db, self.addon, self.category, files)

        self.assertEqual(len(added), 3)
        self.assertEqual(warnings, [])
        self.assertEqual([s.display_name for s in added], ["track0", "track1", "track2"])
        self.assertEqual([s.slug for s in added], ["track0", "track1", "track2"])

    def test_bad_files_are_skipped_and_reported(self):
        good = self.make_audio("good.mp3")
        broken = self.make_audio("broken.mp3", broken=True)
        wrong_format = self.make_audio("cover.png")
        missing = self.source_dir / "nope.mp3"

        added, warnings = bulk.add_songs(
            self.db, self.addon, self.category, [good, broken, wrong_format, missing]
        )
        self.assertEqual(len(added), 1)
        self.assertEqual(len(warnings), 3)
        self.assertTrue(any("cover.png" in w and "対応していない" in w for w in warnings))
        self.assertTrue(any("nope.mp3" in w and "見つかりません" in w for w in warnings))
        # 失敗した曲の行が DB に残っていないこと
        self.assertEqual(self.db.song_count_in_category(self.category), 1)

    def test_stops_at_the_song_limit(self):
        from bgm_tool.limits import MAX_SONGS_PER_CATEGORY

        for index in range(MAX_SONGS_PER_CATEGORY - 1):
            self.db.add_song(
                category_id=self.category,
                display_name=f"既存{index}",
                source_file_path="x.mp3",
                duration_seconds=10,
            )
        files = [self.make_audio(f"new{i}.mp3") for i in range(5)]
        added, warnings = bulk.add_songs(self.db, self.addon, self.category, files)

        self.assertEqual(len(added), 1, "上限まで入れて、そこで止まること")
        self.assertTrue(any("上限" in w or "最大" in w for w in warnings))
        self.assertEqual(self.db.song_count_in_category(self.category), MAX_SONGS_PER_CATEGORY)

    def test_progress_is_reported_for_every_file(self):
        files = [self.make_audio(f"t{i}.mp3") for i in range(3)]
        seen = []
        bulk.add_songs(
            self.db, self.addon, self.category, files, progress=lambda s, t, n: seen.append((s, t, n))
        )
        self.assertEqual([s for s, _, _ in seen], [1, 2, 3])
        self.assertEqual([t for _, t, _ in seen], [3, 3, 3])


class McaddonImportTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("復元テスト")
        self.category = self.db.add_category(self.addon.id, "戦闘")
        self.add_song(self.addon, self.category, "ボス戦", "boss.mp3", loop=True, volume=0.7)
        self.add_song(self.addon, self.category, "雑魚戦", "mob.mp3")
        self.result = builder.generate(
            self.db, self.db.load_addon(self.addon.id), self.output_dir
        )

    def test_reads_uuids_version_and_songs(self):
        imported = mcaddon_import.read_mcaddon(self.result.mcaddon_path)
        original = self.db.load_addon(self.addon.id)

        self.assertEqual(imported.name, "復元テスト")
        self.assertEqual(imported.version, (1, 0, 0))
        self.assertEqual(imported.bp_header_uuid, original.bp_header_uuid)
        self.assertEqual(imported.bp_script_uuid, original.bp_script_uuid)
        self.assertEqual(imported.rp_header_uuid, original.rp_header_uuid)
        self.assertEqual(len(imported.categories), 1)
        self.assertEqual(imported.categories[0].name, "戦闘")
        self.assertEqual([s.display_name for s in imported.categories[0].songs], ["ボス戦", "雑魚戦"])
        self.assertTrue(imported.categories[0].songs[0].loop)
        self.assertEqual(imported.warnings, [])

    def test_restored_project_keeps_the_same_uuids_and_bumps_patch(self):
        imported = mcaddon_import.read_mcaddon(self.result.mcaddon_path)
        original = self.db.load_addon(self.addon.id)
        self.db.delete_addon(self.addon.id)  # プロジェクト一覧を失った状況

        restored = self.db.import_addon(imported)
        self.assertEqual(restored.bp_header_uuid, original.bp_header_uuid)
        self.assertEqual(restored.rp_header_uuid, original.rp_header_uuid)
        self.assertEqual(restored.version, (1, 0, 0))
        self.assertTrue(restored.generated)
        self.assertEqual(restored.next_version(), (1, 0, 1))
        self.assertEqual(restored.song_count(), 2)
        # 内部 ID を作り直さないこと（アドオン側の「前回の曲」記憶が切れる）
        self.assertEqual(
            [s.slug for s in restored.categories[0].songs],
            [s.slug for s in original.categories[0].songs],
        )

    def test_restored_project_can_generate_again(self):
        imported = mcaddon_import.read_mcaddon(self.result.mcaddon_path)
        self.db.delete_addon(self.addon.id)
        restored = self.db.import_addon(imported)
        mcaddon_import.extract_audio(
            self.result.mcaddon_path,
            imported,
            paths.project_audio_dir(restored.id, restored.slug),
        )

        again = builder.generate(self.db, self.db.load_addon(restored.id), self.output_dir)
        self.assertEqual(again.version, (1, 0, 1))
        self.assertEqual(again.included_songs, 2)
        self.assertEqual(again.warnings, [])

    def test_duplicate_uuid_is_detectable(self):
        imported = mcaddon_import.read_mcaddon(self.result.mcaddon_path)
        self.assertIsNotNone(self.db.addon_by_bp_uuid(imported.bp_header_uuid))
        self.assertIsNone(self.db.addon_by_bp_uuid("00000000-0000-0000-0000-000000000000"))

    def test_rejects_files_that_are_not_addons(self):
        junk = self.tmp / "junk.mcaddon"
        junk.write_bytes(b"not a zip")
        with self.assertRaises(mcaddon_import.ImportError_):
            mcaddon_import.read_mcaddon(junk)

        empty = self.tmp / "empty.mcaddon"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("readme.txt", "hello")
        with self.assertRaises(mcaddon_import.ImportError_):
            mcaddon_import.read_mcaddon(empty)

    def test_missing_file_is_reported(self):
        with self.assertRaises(mcaddon_import.ImportError_):
            mcaddon_import.read_mcaddon(self.tmp / "nope.mcaddon")


class ThreadSafetyTest(ToolTestCase):
    """GUI は生成と一括追加をワーカースレッドで回すので、DB もそこから触られる。

    sqlite3 は既定で接続を作ったスレッド以外からの利用を拒否し、
    「SQLite objects created in a thread can only be used in that same thread」で
    落ちる。2026-08-02 に生成の最終段（バージョンの記録）で実際に踏み、
    .mcaddon は出来ているのに版数が上がらない、という形で表面化した。
    """

    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("スレッドテスト")
        self.category = self.db.add_category(self.addon.id, "カテゴリ")
        self.add_song(self.addon, self.category, "曲", "a.mp3")

    def _run_in_thread(self, fn):
        import threading

        box = {}

        def worker():
            try:
                box["value"] = fn()
            except BaseException as err:  # noqa: BLE001 - 何が出ても捕まえて報告する
                box["error"] = err

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=120)
        self.assertFalse(thread.is_alive(), "ワーカースレッドが終わらない")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def test_generate_from_a_worker_thread(self):
        result = self._run_in_thread(
            lambda: builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        )
        self.assertTrue(result.mcaddon_path.is_file())
        self.assertEqual(result.version, (1, 0, 0))

    def test_version_is_recorded_even_from_a_worker_thread(self):
        """ここが落ちていたせいで、再生成しても版数が上がらなかった。"""
        self._run_in_thread(
            lambda: builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        )
        after_first = self.db.load_addon(self.addon.id)
        self.assertTrue(after_first.generated, "生成済みとして記録されること")
        self.assertEqual(after_first.version, (1, 0, 0))

        self._run_in_thread(
            lambda: builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        )
        after_second = self.db.load_addon(self.addon.id)
        self.assertEqual(after_second.version, (1, 0, 1), "再生成で patch が上がること")

        self._run_in_thread(
            lambda: builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        )
        self.assertEqual(self.db.load_addon(self.addon.id).version, (1, 0, 2))

    def test_backup_works_from_a_worker_thread(self):
        backup = paths.db_path().with_suffix(paths.db_path().suffix + ".bak")
        self._run_in_thread(
            lambda: builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        )
        self.assertTrue(backup.is_file(), "バックアップが黙って失敗していないこと")

    def test_bulk_add_from_a_worker_thread(self):
        files = [self.make_audio(f"t{i}.mp3") for i in range(3)]
        added, warnings = self._run_in_thread(
            lambda: bulk.add_songs(self.db, self.addon, self.category, files)
        )
        self.assertEqual(len(added), 3)
        self.assertEqual(warnings, [])


class BackupAndSizeTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("保険テスト")
        self.category = self.db.add_category(self.addon.id, "カテゴリ")
        self.add_song(self.addon, self.category, "曲", "a.mp3")

    def test_generate_leaves_a_backup(self):
        backup = paths.db_path().with_suffix(paths.db_path().suffix + ".bak")
        self.assertFalse(backup.exists())
        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        self.assertTrue(backup.is_file())

    def test_backup_can_be_reopened_and_has_the_data(self):
        from bgm_tool.db import Database

        builder.generate(self.db, self.db.load_addon(self.addon.id), self.output_dir)
        backup = paths.db_path().with_suffix(paths.db_path().suffix + ".bak")
        restored = self.tmp / "restored.db"
        shutil.copyfile(backup, restored)
        with Database(restored) as db:
            rows = db.list_addons()
            self.assertEqual([r["name"] for r in rows], ["保険テスト"])

    def test_pack_size_grows_with_songs(self):
        before = builder.estimate_pack_size(self.db.load_addon(self.addon.id))
        self.add_song(self.addon, self.category, "曲2", "b.mp3")
        after = builder.estimate_pack_size(self.db.load_addon(self.addon.id))
        self.assertGreater(after, before)

    def test_format_size(self):
        self.assertEqual(builder.format_size(512), "1 KB")
        self.assertEqual(builder.format_size(5 * 1024 * 1024), "5.0 MB")
        self.assertEqual(builder.format_size(3 * 1024 ** 3), "3.0 GB")


if __name__ == "__main__":
    unittest.main()
