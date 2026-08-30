# -*- coding: utf-8 -*-
"""スペクトルアナライザーと、再生用の切り出しキャッシュ。

アナライザーは**知っている音を入れて、そこに山が立つか**で確かめる。
「それらしい絵が出た」では、周波数が 2 倍ずれていても気づけない。
"""

from __future__ import annotations

import math
import struct
import unittest
import wave
from array import array

from helpers import IsolatedTestCase, ToolTestCase

from bgm_tool import analyzer, paths, playcache, preferences

RATE = 44100


def tone(frequency: float, size: int, rate: int = RATE, amplitude: float = 0.5) -> list:
    return [amplitude * math.sin(2 * math.pi * frequency * i / rate) for i in range(size)]


def loudest_band(levels: list) -> int:
    return max(range(len(levels)), key=lambda index: levels[index])


class FftTest(IsolatedTestCase):
    def test_長さが2のべき乗でなければ弾く(self):
        with self.assertRaises(ValueError):
            analyzer.fft([0.0] * 100)

    def test_直流は0番目に出る(self):
        spectrum = analyzer.fft([1.0] * 16)
        self.assertAlmostEqual(abs(spectrum[0]), 16.0, places=6)
        self.assertLess(abs(spectrum[1]), 1e-9)

    def test_1周期の正弦波は1番目に出る(self):
        size = 64
        values = [math.sin(2 * math.pi * i / size) for i in range(size)]
        spectrum = analyzer.fft(values)
        peak = max(range(1, size // 2), key=lambda i: abs(spectrum[i]))
        self.assertEqual(peak, 1)


class LevelsTest(IsolatedTestCase):
    """**入れた音の高さに山が立つか。** ここがずれていたら絵は嘘になる。"""

    def test_1kHzを入れると1kHzの棒が最大になる(self):
        levels = analyzer.levels(tone(1000, 2048), RATE)
        edges = analyzer.band_edges(len(levels))
        low, high = edges[loudest_band(levels)]
        self.assertLessEqual(low, 1000.0)
        self.assertGreaterEqual(high, 1000.0)

    def test_100Hzと8kHzでもそれぞれの棒が立つ(self):
        for frequency in (100.0, 8000.0):
            levels = analyzer.levels(tone(frequency, 2048), RATE)
            low, high = analyzer.band_edges(len(levels))[loudest_band(levels)]
            self.assertLessEqual(low, frequency, f"{frequency}Hz")
            self.assertGreaterEqual(high, frequency, f"{frequency}Hz")

    def test_大きい音ほど値も大きい(self):
        quiet = analyzer.levels(tone(1000, 2048, amplitude=0.05), RATE)
        loud = analyzer.levels(tone(1000, 2048, amplitude=0.5), RATE)
        index = loudest_band(loud)
        self.assertGreater(loud[index], quiet[index] + 15.0)

    def test_無音は底に貼り付く(self):
        levels = analyzer.levels([0.0] * 2048, RATE)
        self.assertTrue(all(value <= analyzer.FLOOR_DB + 1e-6 for value in levels))

    def test_空でも落ちない(self):
        self.assertEqual(len(analyzer.levels([], RATE, bands=12)), 12)

    def test_棒の本数は指定どおり(self):
        for count in (8, 31, 64):
            self.assertEqual(len(analyzer.levels(tone(440, 1024), RATE, count)), count)

    def test_帯域は対数で刻む(self):
        """等間隔に刻むと下半分がぜんぶ低域になって何も読み取れない。"""
        edges = analyzer.band_edges(31)
        self.assertAlmostEqual(edges[0][0], analyzer.MIN_HZ)
        self.assertAlmostEqual(edges[-1][1], analyzer.MAX_HZ, places=3)
        # 幅が右へ行くほど広がる（等間隔なら一定になる）。
        widths = [high - low for low, high in edges]
        self.assertLess(widths[0], widths[len(widths) // 2])
        self.assertLess(widths[len(widths) // 2], widths[-1])

    def test_窓関数は使い回す(self):
        """毎フレーム作り直すと FFT より高く付く。"""
        first = analyzer.hann(1024)
        self.assertIs(analyzer.hann(1024), first)


class WavReaderTest(ToolTestCase):
    def _make_wav(self, name: str, seconds: float = 2.0, frequency: float = 440.0,
                  channels: int = 1, rate: int = RATE):
        path = self.tmp / name
        frames = int(seconds * rate)
        values = array("h")
        for i in range(frames):
            sample = int(16000 * math.sin(2 * math.pi * frequency * i / rate))
            for _ in range(channels):
                values.append(sample)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(values.tobytes())
        return path

    def test_開いて位置を指定して読める(self):
        path = self._make_wav("tone.wav")
        reader = analyzer.WavReader()
        self.addCleanup(reader.close)
        self.assertTrue(reader.open(path))
        self.assertEqual(reader.rate, RATE)

        samples = reader.read_at(1.0, 2048)
        self.assertIsNotNone(samples)
        self.assertEqual(len(samples), 2048)
        # 読んだ音がちゃんと 440Hz として測れる。
        levels = analyzer.levels(samples, reader.rate)
        low, high = analyzer.band_edges(len(levels))[loudest_band(levels)]
        self.assertLessEqual(low, 440.0)
        self.assertGreaterEqual(high, 440.0)

    def test_終わりを越えたら読まない(self):
        """足りないぶんを 0 で埋めると「急に静かになった」という嘘の絵になる。"""
        path = self._make_wav("short.wav", seconds=0.1)
        reader = analyzer.WavReader()
        self.addCleanup(reader.close)
        reader.open(path)
        self.assertIsNone(reader.read_at(0.09, 2048))

    def test_読めないファイルでも例外にしない(self):
        broken = self.tmp / "broken.wav"
        broken.write_bytes(b"not a wav")
        reader = analyzer.WavReader()
        self.assertFalse(reader.open(broken))
        self.assertFalse(reader.is_open)
        self.assertIsNone(reader.read_at(0.0, 512))

    def test_ステレオでも読める(self):
        path = self._make_wav("stereo.wav", channels=2)
        reader = analyzer.WavReader()
        self.addCleanup(reader.close)
        self.assertTrue(reader.open(path))
        samples = reader.read_at(0.5, 1024)
        self.assertEqual(len(samples), 1024)

    def test_8bitは受け付けない(self):
        """切り出しは必ず 16bit で作っている。違うものは読まずに諦める。"""
        path = self.tmp / "eight.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(1)
            handle.setframerate(RATE)
            handle.writeframes(struct.pack("<1000B", *([128] * 1000)))
        reader = analyzer.WavReader()
        self.assertFalse(reader.open(path))


class PlayCacheTest(ToolTestCase):
    """再生用に切り出した WAV のキャッシュ。"""

    def setUp(self):
        super().setUp()
        self.source = self.make_audio("song.ogg")

    def _put(self, begin: float, length: float, chain: str = "", size: int = 1024):
        path = playcache.path_for(self.source, begin, length, chain, RATE)
        path.write_bytes(b"RIFF" + b"\x00" * size)
        return path

    def test_同じ条件なら同じ名前(self):
        first = playcache.path_for(self.source, 0.0, 30.0, "", RATE)
        second = playcache.path_for(self.source, 0.0, 30.0, "", RATE)
        self.assertEqual(first, second)

    def test_条件が違えば別の名前(self):
        base = playcache.path_for(self.source, 0.0, 30.0, "", RATE)
        for other in (
            playcache.path_for(self.source, 1.0, 30.0, "", RATE),
            playcache.path_for(self.source, 0.0, 20.0, "", RATE),
            playcache.path_for(self.source, 0.0, 30.0, "highpass=f=80", RATE),
            playcache.path_for(self.source, 0.0, 30.0, "", 22050),
        ):
            self.assertNotEqual(base, other)

    def test_素材が差し替わったら別の名前(self):
        """同じパスのまま中身が変わることがある（取り込み直し）。"""
        import os
        import time as time_module

        before = playcache.path_for(self.source, 0.0, 30.0, "", RATE)
        self.source.write_bytes(b"OggS" + b"\x01" * 200)
        future = time_module.time() + 10
        os.utime(self.source, (future, future))
        self.assertNotEqual(before, playcache.path_for(self.source, 0.0, 30.0, "", RATE))

    def test_あれば見つかる(self):
        self.assertIsNone(playcache.find(self.source, 0.0, 30.0, "", RATE))
        self._put(0.0, 30.0)
        self.assertIsNotNone(playcache.find(self.source, 0.0, 30.0, "", RATE))

    def test_書きかけは使わない(self):
        """WAV ヘッダだけのファイルを鳴らすと、無音が一瞬鳴って終わる。"""
        path = playcache.path_for(self.source, 0.0, 30.0, "", RATE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"RIFF" + b"\x00" * 20)
        self.assertIsNone(playcache.find(self.source, 0.0, 30.0, "", RATE))

    def test_上限を超えたら古いものから捨てる(self):
        import os

        preferences.save({"playback_cache_mb": 20})
        paths_made = []
        for index in range(12):
            path = self._put(float(index), 30.0, size=3 * 1024 * 1024)
            os.utime(path, (index, index))
            paths_made.append(path)

        removed, freed = playcache.prune()
        self.assertGreater(removed, 0)
        self.assertGreater(freed, 0)
        self.assertLessEqual(playcache.total_size(), playcache.limit_bytes())
        # 古いほうから消える。
        self.assertFalse(paths_made[0].is_file())
        self.assertTrue(paths_made[-1].is_file())

    def test_残すよう言われたものは消さない(self):
        import os

        preferences.save({"playback_cache_mb": 20})
        keep = self._put(0.0, 30.0, size=3 * 1024 * 1024)
        os.utime(keep, (0, 0))  # いちばん古い
        for index in range(1, 12):
            path = self._put(float(index), 30.0, size=3 * 1024 * 1024)
            os.utime(path, (index, index))

        playcache.prune(keep=(keep,))
        self.assertTrue(keep.is_file(), "鳴らしている最中のものを消している")

    def test_上限に収まっていれば何もしない(self):
        preferences.save({"playback_cache_mb": 100})
        self._put(0.0, 30.0, size=1024)
        self.assertEqual(playcache.prune(), (0, 0))

    def test_キャッシュの棚卸しに出る(self):
        from bgm_tool import cachetools

        self._put(0.0, 30.0, size=5000)
        entries = {entry.key: entry for entry in cachetools.survey()}
        self.assertEqual(entries["editor"].files, 1)
        self.assertGreater(entries["editor"].size, 5000)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
