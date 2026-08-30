# -*- coding: utf-8 -*-
"""波形の事前読み込み（先読み）。

**ここで一番大事なのは「先読みした鍵と、実際に描くときの鍵が同じ」こと。**
ずれると、先読みしたのに開いたら描き直しになり、遅くなったうえに
キャッシュの枠だけ食う — しかも**動いているように見える**ので気づけない。
"""

from __future__ import annotations

import threading
import time
import unittest
from unittest import mock

from helpers import ToolTestCase

from bgm_tool import prefetch, preferences, waveform


class _CountingRender:
    """`waveform.render` の代わり。呼ばれた回数と引数を数える。"""

    def __init__(self, cache_dir, fail_for=()):
        self.calls = []
        self.cache_dir = cache_dir
        self.fail_for = set(fail_for)
        self.lock = threading.Lock()

    def __call__(self, source, start=0.0, duration=None, width=1200, height=160,
                 color=waveform.WAVE_COLOR, cache_dir=None, filter_chain="", mono=True):
        with self.lock:
            self.calls.append((str(source), start, duration, width, height, filter_chain))
        if str(source) in self.fail_for:
            raise waveform.WaveformError("描けません")
        directory, target, _chain = waveform._cache_target(
            source, start, duration, width, height, color, cache_dir, filter_chain, mono
        )
        directory.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG")
        return target


class PrefetchPlanTest(ToolTestCase):
    """何を描くかを決めるところ。ffmpeg は呼ばない。"""

    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "戦闘")
        self.songs = [
            self.add_song(self.addon, self.category, f"曲{i}", f"song{i}.ogg")
            for i in range(1, 6)
        ]
        self.addon = self.db.load_addon(self.addon.id)

    def test_描いてあるものは投げない(self):
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        self.assertEqual(len(jobs), 5)
        self.assertEqual(len(prefetch.plan(jobs)), 5)

        # 1 枚だけ先に用意しておく。
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            jobs[0].run()
        self.assertEqual(len(prefetch.plan(jobs)), 4, "描いてあるものを投げ直している")

    def test_キャッシュの枠を超えては投げない(self):
        """枠より多く投げると、先に描いたものから押し出されて意味がなくなる。"""
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        # 枠 = 10 なら、余白 6 を引いて 4 本まで。
        self.assertEqual(len(prefetch.plan(jobs, limit=10)), 4)

    def test_選んでいる曲から先に描く(self):
        focus = self.songs[3]
        order = prefetch.order_songs(self.addon, focus.id)
        self.assertEqual(order[0].id, focus.id)
        self.assertEqual(len(order), 5)

    def test_他のカテゴリは後回し(self):
        other = self.db.add_category(self.addon.id, "街")
        self.add_song(self.addon, other, "街の曲", "town.ogg")
        addon = self.db.load_addon(self.addon.id)

        order = prefetch.order_songs(addon, self.songs[0].id)
        names = [song.display_name for song in order]
        self.assertEqual(names[0], "曲1")
        self.assertEqual(names[-1], "街の曲", "他のカテゴリが先に来ている")

    def test_曲数の上限が効く(self):
        preferences.save({"prefetch_songs": 2})
        self.assertEqual(len(prefetch.jobs_for(self.addon, 1200, 70)), 2)
        preferences.save({"prefetch_songs": 0})
        self.assertEqual(len(prefetch.jobs_for(self.addon, 1200, 70)), 5)

    def test_音声の無い曲は投げない(self):
        import bgm_tool.builder as builder

        builder.managed_audio_path(self.addon, self.songs[0]).unlink()
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        self.assertEqual(len(jobs), 4)

    def test_曲のイコライザが鍵に入る(self):
        """EQ の掛かった曲を EQ 抜きで先読みしても 1 枚も当たらない。"""
        from bgm_tool import equalizer as eq_module

        self.db.set_song_equalizer(
            self.songs[0].id, eq_module.Equalizer(highpass=80)
        )
        addon = self.db.load_addon(self.addon.id)
        jobs = {job.source.stem: job for job in prefetch.jobs_for(addon, 1200, 70)}
        self.assertIn("highpass=f=80", jobs["song1"].filter_chain)
        self.assertEqual(jobs["song2"].filter_chain, "")


class PrefetchKeyTest(ToolTestCase):
    """**先読みの鍵と、実際に描くときの鍵が同じか。** ここがこの機能の生命線。"""

    def test_先読みしたものはそのまま使われる(self):
        addon = self.make_addon()
        category = self.db.add_category(addon.id, "戦闘")
        song = self.add_song(addon, category, "曲", "song.ogg")
        addon = self.db.load_addon(addon.id)

        job = prefetch.overview_job(addon, song, 1234, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            job.run()
            self.assertEqual(len(render.calls), 1)

            # エディタが上段を描くときと同じ呼び方（`_request_render` を参照）。
            import bgm_tool.builder as builder

            source = builder.managed_audio_path(addon, song)
            found = waveform.cached_png(
                source, 0.0, float(song.duration_seconds), 1234, 70, filter_chain=""
            )
        self.assertIsNotNone(found, "先読みした絵が見つからない＝鍵がずれている")
        self.assertTrue(job.is_ready())

    def test_幅が違えば別物として扱う(self):
        """幅は鍵に入っている。当てずっぽうの幅で先読みしても 1 枚も当たらない。"""
        addon = self.make_addon()
        category = self.db.add_category(addon.id, "戦闘")
        song = self.add_song(addon, category, "曲", "song.ogg")
        addon = self.db.load_addon(addon.id)

        job = prefetch.overview_job(addon, song, 1200, 70)
        other = prefetch.overview_job(addon, song, 1400, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            job.run()
        self.assertTrue(job.is_ready())
        self.assertFalse(other.is_ready())


class PrefetcherTest(ToolTestCase):
    """走らせるところ。"""

    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "戦闘")
        for index in range(1, 5):
            self.add_song(self.addon, self.category, f"曲{index}", f"song{index}.ogg")
        self.addon = self.db.load_addon(self.addon.id)
        self.prefetcher = prefetch.Prefetcher(workers=2)
        self.addCleanup(self.prefetcher.close)

    def _wait(self, timeout: float = 10.0) -> prefetch.Progress:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            progress = self.prefetcher.progress
            if progress.total and progress.finished:
                return progress
            time.sleep(0.01)
        return self.prefetcher.progress

    def test_全部描き終わる(self):
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            self.assertEqual(self.prefetcher.submit(jobs), 4)
            progress = self._wait()
        self.assertEqual(progress.done, 4)
        self.assertEqual(progress.failed, 0)
        self.assertTrue(all(job.is_ready() for job in jobs))

    def test_1枚描けなくても残りは描く(self):
        """壊れたファイルが 1 つ混ざっていても、先読みごと止まってはいけない。"""
        import bgm_tool.builder as builder

        songs = self.db.load_addon(self.addon.id).categories[0].songs
        broken = str(builder.managed_audio_path(self.addon, songs[0]))
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        render = _CountingRender(None, fail_for=[broken])
        with mock.patch.object(waveform, "render", render):
            self.prefetcher.submit(jobs)
            progress = self._wait()
        self.assertEqual(progress.failed, 1)
        self.assertEqual(progress.done, 3)

    def test_新しい依頼が来たら古いぶんは捨てる(self):
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            self.prefetcher.pause()  # 走らせずに積む
            self.prefetcher.submit(jobs)
            self.prefetcher.submit(prefetch.jobs_for(self.addon, 1300, 70))
            self.prefetcher.resume()
            progress = self._wait()
        # 2 回目のぶんだけが数えられている（1 回目は世代で落ちる）。
        self.assertEqual(progress.total, 4)
        self.assertLessEqual(progress.done, 4)
        widths = {call[3] for call in render.calls}
        self.assertNotIn(1200, widths, "捨てたはずの依頼を描いている")

    def test_止めれば次へ進まない(self):
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            self.prefetcher.pause()
            self.prefetcher.submit(jobs)
            time.sleep(0.2)
            self.assertEqual(len(render.calls), 0, "止めているのに描いている")
            self.prefetcher.resume()
            self._wait()
        self.assertEqual(len(render.calls), 4)

    def test_取り消せば数えない(self):
        jobs = prefetch.jobs_for(self.addon, 1200, 70)
        render = _CountingRender(None)
        with mock.patch.object(waveform, "render", render):
            self.prefetcher.pause()
            self.prefetcher.submit(jobs)
            self.prefetcher.cancel()
            self.prefetcher.resume()
            time.sleep(0.2)
        self.assertEqual(len(render.calls), 0)

    def test_描くものが無ければその場で終わる(self):
        finished = []
        self.assertEqual(self.prefetcher.submit([], on_done=finished.append), 0)
        self.assertEqual(len(finished), 1)


class SharedPrefetcherTest(ToolTestCase):
    def test_同じものが返る(self):
        self.addCleanup(prefetch.shutdown)
        self.assertIs(prefetch.shared(), prefetch.shared())

    def test_閉じたあとは作り直す(self):
        first = prefetch.shared()
        prefetch.shutdown()
        second = prefetch.shared()
        self.addCleanup(prefetch.shutdown)
        self.assertIsNot(first, second)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
