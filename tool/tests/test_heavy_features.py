# -*- coding: utf-8 -*-
"""「処理が重くてもよい」前提で入れた機能のテスト。

* 生成の並列化（結果が直列と同じで、警告の順が曲順のままか）
* 全曲の音量そろえ
* ループ継ぎ目の自動探索
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
import unittest
from array import array
from pathlib import Path
from unittest import mock

from helpers import IsolatedTestCase, ToolTestCase

from bgm_tool import audio, builder, loopfinder, waveform


class ParallelBuildTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "テスト")

    def _lose_files(self, song) -> None:
        """素材も保管ファイルも消して、「見つからない曲」を作る。

        理由が 1 件だけ出る状態にしたいので、壊れたファイルではなく
        「無い」状態にする（壊れていると変換の失敗も一緒に出る）。
        """
        addon = self.db.load_addon(self.addon.id)
        Path(song.source_file_path).unlink(missing_ok=True)
        builder.managed_audio_path(addon, song).unlink(missing_ok=True)

    def _add(self, count: int, missing=()):
        for index in range(count):
            song = self.add_song(
                self.addon, self.category, f"曲{index}", f"song{index}.ogg"
            )
            if index in missing:
                self._lose_files(song)
        return self.db.load_addon(self.addon.id)

    def test_並列でも直列と同じ結果になる(self):
        addon = self._add(6)
        songs = [song for c in addon.categories for song in c.songs]

        serial = builder.build_all_audio(self.db, addon, songs, workers=1)
        for song in songs:
            builder.build_cache_path(addon, song).unlink(missing_ok=True)
            self.db.set_song_build_state(song.id, "", None)

        addon = self.db.load_addon(self.addon.id)
        songs = [song for c in addon.categories for song in c.songs]
        parallel = builder.build_all_audio(self.db, addon, songs, workers=4)

        self.assertEqual(sorted(serial), sorted(parallel))
        for song in songs:
            self.assertIsNotNone(parallel[song.id].path, f"{song.display_name} が作れていない")

    def test_警告は完了順ではなく曲順に並ぶ(self):
        # 失敗する曲を間に挟む。並列だと終わる順が入れ替わるので、
        # 完了順に警告を積むとここで順番が崩れる。
        addon = self._add(6, missing={1, 4})
        result = builder.generate(self.db, addon, self.output_dir)

        self.assertEqual(result.included_songs, 4)
        self.assertEqual(len(result.warnings), 2)
        self.assertIn("曲1", result.warnings[0])
        self.assertIn("曲4", result.warnings[1])

    def test_理由の無いスキップを作らない(self):
        # 「曲1」と「曲11」のように名前が包含関係にあっても取り違えない（禁止事項 8-2）。
        self.add_song(self.addon, self.category, "曲1", "a.ogg")
        self._lose_files(self.add_song(self.addon, self.category, "曲11", "b.ogg"))
        addon = self.db.load_addon(self.addon.id)
        result = builder.generate(self.db, addon, self.output_dir)

        self.assertEqual(result.skipped_songs, 1)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("曲11", result.warnings[0])

    def test_同時に走らせる本数は曲数とコア数で決まる(self):
        self.assertEqual(builder.build_workers(1), 1)
        self.assertEqual(builder.build_workers(0), 1)
        self.assertLessEqual(builder.build_workers(100), builder.MAX_BUILD_WORKERS)
        self.assertLessEqual(builder.build_workers(100), os.cpu_count() or 1)

    def test_キャッシュに乗った曲は作り直さない(self):
        addon = self._add(4)
        songs = [song for c in addon.categories for song in c.songs]
        builder.build_all_audio(self.db, addon, songs, workers=4)

        addon = self.db.load_addon(self.addon.id)
        songs = [song for c in addon.categories for song in c.songs]
        again = builder.build_all_audio(self.db, addon, songs, workers=4)
        self.assertTrue(all(result.cached for result in again.values()))


class MatchLoudnessTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "テスト")

    def _song(self, name: str, lufs=None):
        song = self.add_song(self.addon, self.category, name, f"{name}.ogg")
        if lufs is not None:
            self.db.set_song_loudness(song.id, lufs, f"key-{name}")
        return song

    def test_一番静かな曲に合わせて下げる(self):
        self._song("大", -10.0)
        self._song("中", -16.0)
        self._song("小", -22.0)
        addon = self.db.load_addon(self.addon.id)

        report = builder.match_loudness(self.db, addon)

        self.assertAlmostEqual(report.target, -22.0)
        by_name = {song.display_name: song for c in self.db.load_addon(self.addon.id).categories for song in c.songs}
        # 12dB 下げる = 10^(-12/20) ≒ 0.2512
        self.assertAlmostEqual(by_name["大"].volume, round(10 ** (-12 / 20), 4), places=3)
        self.assertAlmostEqual(by_name["中"].volume, round(10 ** (-6 / 20), 4), places=3)
        # 基準そのものは触らない
        self.assertAlmostEqual(by_name["小"].volume, 1.0)
        self.assertEqual(report.already, 1)
        self.assertEqual(len(report.changed), 2)

    def test_正規化が有効なら断る(self):
        self._song("あ", -12.0)
        self.db.set_audio_options(self.addon.id, normalize_loudness=True, mono=False)
        addon = self.db.load_addon(self.addon.id)

        # 黙って何もしないのではなく、理由を言って止まる（8-2）
        with self.assertRaises(builder.GenerateError) as caught:
            builder.match_loudness(self.db, addon)
        self.assertIn("音量をそろえる", str(caught.exception))

    def test_測っていない曲は触らずに報告する(self):
        self._song("測った", -12.0)
        self._song("測ってない")
        addon = self.db.load_addon(self.addon.id)

        report = builder.match_loudness(self.db, addon)

        self.assertEqual(report.unmeasured, ["測ってない"])
        by_name = {song.display_name: song for c in self.db.load_addon(self.addon.id).categories for song in c.songs}
        self.assertAlmostEqual(by_name["測ってない"].volume, 1.0)

    def test_下げきれない曲は下限で止めて理由を出す(self):
        self._song("爆音", -5.0)
        self._song("極小", -45.0)
        addon = self.db.load_addon(self.addon.id)

        report = builder.match_loudness(self.db, addon)

        self.assertEqual(len(report.clipped), 1)
        self.assertIn("爆音", report.clipped[0])
        by_name = {song.display_name: song for c in self.db.load_addon(self.addon.id).categories for song in c.songs}
        self.assertAlmostEqual(by_name["爆音"].volume, builder.MATCH_MIN_VOLUME)

    def test_既にそろっていれば何も変えない(self):
        self._song("あ", -16.0)
        self._song("い", -16.1)
        addon = self.db.load_addon(self.addon.id)

        report = builder.match_loudness(self.db, addon)

        self.assertEqual(report.changed, [])
        self.assertEqual(report.already, 2)


class BandSampleTest(IsolatedTestCase):
    """帯域解析を「区間全体に散らした窓」で測る部分。"""

    def test_短い曲は分けない(self):
        # 分けても速くならないので、そのまま丸ごと測る
        self.assertEqual(waveform.band_sample_windows(0.0, 20.0), [(0.0, 20.0)])
        self.assertEqual(waveform.band_sample_windows(5.0, None), [(5.0, None)])

    def test_長い曲は全体へ散らす(self):
        windows = waveform.band_sample_windows(0.0, 200.0)
        self.assertEqual(len(windows), waveform.BAND_SAMPLE_COUNT)

        starts = [begin for begin, _length in windows]
        # 頭だけを見ていないこと（それが直したかった不具合そのもの）
        self.assertGreater(starts[-1], 150.0, "後半を見ていない")
        self.assertLess(starts[0], 30.0, "前半を見ていない")
        # 範囲の外へはみ出さない
        for begin, length in windows:
            self.assertGreaterEqual(begin, 0.0)
            self.assertLessEqual(begin + length, 200.0 + 1e-6)

    def test_編集の開始位置より前は見ない(self):
        windows = waveform.band_sample_windows(60.0, 120.0)
        for begin, length in windows:
            self.assertGreaterEqual(begin, 60.0)
            self.assertLessEqual(begin + length, 180.0 + 1e-6)


class BandSampleAudioTest(IsolatedTestCase):
    """実際の音声で「散らして測っても全体と同じ答えになる」ことを見る。"""

    @classmethod
    def setUpClass(cls):
        if not audio.is_available():
            raise unittest.SkipTest("ffmpeg / ffprobe が無いためスキップします")
        cls.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_band_"))
        # 前半 60 秒は低音だけ / 後半 60 秒は高音だけ、という極端な素材。
        # 均一な素材で測っても「頭だけ見る」実装との差が出ない。
        cls.song = cls.tmp / "song.ogg"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "anoisesrc=d=60:c=pink,lowpass=f=300",
             "-f", "lavfi", "-i", "anoisesrc=d=60:c=pink,highpass=f=4000",
             "-filter_complex", "[0][1]concat=n=2:v=0:a=1", "-c:a", "libvorbis",
             str(cls.song)],
            check=True, capture_output=True,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_散らして測っても全体と同じ答えになる(self):
        from bgm_tool import equalizer

        frequencies = equalizer.GRAPHIC_FREQUENCIES
        whole = waveform._measure_band_levels_once(self.song, frequencies, 0.0, 120.0)
        sampled = waveform.measure_band_levels(self.song, frequencies, 0.0, 120.0)

        for index, (a, b) in enumerate(zip(whole, sampled)):
            self.assertAlmostEqual(
                a, b, delta=1.0,
                msg=f"{frequencies[index]}Hz が全体と食い違う（{a:.1f} vs {b:.1f}）",
            )

    def test_頭だけ見ると後半を取りこぼす(self):
        """散らす作りが要る理由。これが失敗するなら素材が極端でない。"""
        from bgm_tool import equalizer

        frequencies = equalizer.GRAPHIC_FREQUENCIES
        whole = waveform._measure_band_levels_once(self.song, frequencies, 0.0, 120.0)
        head = waveform._measure_band_levels_once(self.song, frequencies, 0.0, 30.0)

        gap = max(abs(a - b) for a, b in zip(whole, head))
        self.assertGreater(gap, 10.0, "頭だけでも同じ答えになる素材では検証にならない")


class WaveformMonoTest(IsolatedTestCase):
    """波形を描く前のモノラル化。速さと「配る音に近いか」の両方が理由。"""

    @classmethod
    def setUpClass(cls):
        if not audio.is_available():
            raise unittest.SkipTest("ffmpeg / ffprobe が無いためスキップします")
        cls.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_mono_"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _tone(self, channels: int) -> Path:
        target = self.tmp / f"tone{channels}.ogg"
        if not target.is_file():
            subprocess.run(
                [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "anoisesrc=d=10:c=pink",
                 "-ac", str(channels), "-c:a", "libvorbis", str(target)],
                check=True, capture_output=True,
            )
        return target

    def test_モノラル素材では何も変わらない(self):
        """`pan` ではなく `aformat` を使う理由。

        `pan=mono|c0=0.5*c0+0.5*c1` はモノラル素材だと存在しない c1 を
        参照して失敗するので、先にチャンネル数を調べる必要が出る。
        """
        source = self._tone(1)
        cache = self.tmp / "c1"
        with_mono = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=True)
        plain = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=False)
        self.assertEqual(with_mono.read_bytes(), plain.read_bytes())

    def test_ステレオ素材は1本にまとまる(self):
        source = self._tone(2)
        cache = self.tmp / "c2"
        with_mono = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=True)
        plain = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=False)
        # 2 段に分かれた絵と 1 本の絵は別物になる
        self.assertNotEqual(with_mono.read_bytes(), plain.read_bytes())
        self.assertNotEqual(with_mono.name, plain.name, "キャッシュの鍵が同じ")

    def test_キャッシュの鍵にモノラル化が入る(self):
        # 入っていないと、切り替えても前の絵が返って「変わらない」ことになる。
        source = self._tone(2)
        cache = self.tmp / "c3"
        first = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=True)
        second = waveform.render(source, 0.0, 10.0, 400, 80, cache_dir=cache, mono=False)
        self.assertNotEqual(first, second)


class LoopFinderMathTest(IsolatedTestCase):
    """相互相関そのものの検証。ffmpeg は要らない。"""

    def _pattern(self, length: int) -> array:
        # 周期の分からない、繰り返しのある信号
        return array(
            "h",
            [int(9000 * math.sin(index * 0.31) + 4000 * math.sin(index * 0.077))
             for index in range(length)],
        )

    def test_同じ形の場所を当てる(self):
        hay = self._pattern(4000)
        offset = 1234
        ref = array("h", hay[offset : offset + 400])

        scores = loopfinder._scores(hay, ref, 1)
        best = max(scores, key=lambda item: item[1])

        self.assertEqual(best[0], offset)
        self.assertAlmostEqual(best[1], 1.0, places=5)

    def test_音量が違っても一致度は落ちない(self):
        """正規化しているので、同じ形なら大きさが違っても 1.0 になる。

        これが効かないと、音の大きい場所ばかりが候補に挙がる。
        """
        hay = self._pattern(2000)
        ref = array("h", [value // 4 for value in hay[500:900]])

        scores = loopfinder._scores(hay, ref, 1)
        best = max(scores, key=lambda item: item[1])

        self.assertEqual(best[0], 500)
        self.assertAlmostEqual(best[1], 1.0, places=3)

    def test_無音の窓は零点にして落とす(self):
        hay = array("h", [0] * 500 + list(self._pattern(500)))
        ref = array("h", self._pattern(500)[:200])

        scores = dict(loopfinder._scores(hay, ref, 1))
        self.assertEqual(scores[0], 0.0)

    def test_頭が完全な無音なら何も提案しない(self):
        hay = self._pattern(1000)
        ref = array("h", [0] * 200)
        self.assertEqual(loopfinder._scores(hay, ref, 1), [])


class LoopFinderAudioTest(IsolatedTestCase):
    """実際の音声ファイルを使う。**答えが分かっている素材**で当たりを検証する。"""

    @classmethod
    def setUpClass(cls):
        if not audio.is_available():
            raise unittest.SkipTest("ffmpeg / ffprobe が無いためスキップします")
        cls.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_loop_"))

        # 音程が細かく動く 6 秒のフレーズを 5 回並べる。正解のループ位置は 6 の倍数。
        # 持続音だとどこでも一致してしまい、当てられたかを確かめられない。
        notes = [262, 330, 392, 349, 294, 440, 247, 523, 392, 330, 294, 466,
                 349, 262, 587, 440, 311, 370, 494, 220, 415, 277, 523, 330]
        inputs = []
        for frequency in notes:
            inputs += ["-f", "lavfi", "-i", f"sine=frequency={frequency}:duration=0.25"]
        phrase = cls.tmp / "phrase.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error"]
            + inputs
            + [
                "-filter_complex",
                "".join(f"[{i}]" for i in range(len(notes)))
                + f"concat=n={len(notes)}:v=0:a=1",
                str(phrase),
            ],
            check=True, capture_output=True,
        )
        cls.song = cls.tmp / "song.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
             "-stream_loop", "4", "-i", str(phrase), str(cls.song)],
            check=True, capture_output=True,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_ずれた終了位置から正解へたどり着く(self):
        # 正解は 24.0 秒（6 秒 x 4）。1.4 秒ずらして渡す。
        found = loopfinder.find_loop_end(self.song, 0.0, 25.4)

        self.assertTrue(found, "候補が見つからない")
        best = found[0]
        self.assertAlmostEqual(best.end, 24.0, delta=0.02)
        self.assertGreaterEqual(best.score, loopfinder.GOOD_SCORE)

    def test_候補どうしは離れている(self):
        found = loopfinder.find_loop_end(self.song, 0.0, 25.4)
        ends = sorted(item.end for item in found)
        for earlier, later in zip(ends, ends[1:]):
            self.assertGreaterEqual(later - earlier, loopfinder.MIN_SEPARATION - 1e-6)

    def test_短すぎる曲は理由を言って断る(self):
        short = self.tmp / "short.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(short)],
            check=True, capture_output=True,
        )
        with self.assertRaises(waveform.WaveformError):
            loopfinder.find_loop_end(short, 0.0, 1.5)

    def test_説明文は候補が無くても壊れない(self):
        self.assertIn("見つかりません", loopfinder.describe(None))


if __name__ == "__main__":
    unittest.main()
