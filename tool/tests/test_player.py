# -*- coding: utf-8 -*-
"""MCI プレイヤー。**実際に音を鳴らして**確かめる。

`winsound` から乗り換えた理由がここで満たされているかを見る:
一時停止・途中から再生・**推定でない再生位置**。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from helpers import IsolatedTestCase, ToolTestCase, close_tk  # noqa: F401 - sys.path を通すために要る

from bgm_tool import audio, player


@unittest.skipUnless(player.AVAILABLE, "Windows 以外では鳴らせません")
class PlayerTest(IsolatedTestCase):
    @classmethod
    def setUpClass(cls):
        if not audio.is_available():
            raise unittest.SkipTest("ffmpeg が無いためスキップします")
        # **空白と全角を含むフォルダ名で試す。** 実際の置き場は
        # `%LOCALAPPDATA%` の下（ユーザ名が入る）なので、囲み忘れると
        # ここでしか出ない形で「ファイルが見つからない」になる。
        cls.tmp = Path(tempfile.mkdtemp(prefix="bgmjb_player_")) / "音源 テスト"
        cls.tmp.mkdir(parents=True)
        cls.wav = cls.tmp / "調べる 音.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=20",
             "-ar", "44100", "-ac", "1", str(cls.wav)],
            check=True, capture_output=True,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp.parent, ignore_errors=True)

    def _player(self) -> player.Player:
        instance = player.Player()
        self.addCleanup(instance.close)
        return instance

    def test_空白と全角を含むパスでも開ける(self):
        instance = self._player()
        instance.open(self.wav)
        self.assertTrue(instance.is_open)
        self.assertAlmostEqual(instance.length_ms(), 20000, delta=200)

    def test_途中から鳴らせる(self):
        # winsound には無かった機能。「ここから再生」がこれで作れる。
        instance = self._player()
        instance.open(self.wav)
        instance.play(15000)
        time.sleep(0.4)
        position = instance.position_ms()
        self.assertGreaterEqual(position, 15000)
        self.assertLess(position, 17000, "頭から鳴っている")

    def test_一時停止すると位置が止まり_再開すると続く(self):
        instance = self._player()
        instance.open(self.wav)
        instance.play(5000)
        time.sleep(0.3)
        instance.pause()
        self.assertTrue(instance.is_paused())

        first = instance.position_ms()
        time.sleep(0.5)
        second = instance.position_ms()
        self.assertEqual(first, second, "止めたのに位置が進んでいる")

        instance.resume()
        time.sleep(0.3)
        self.assertGreater(instance.position_ms(), second, "再開しても進まない")
        self.assertTrue(instance.is_playing())

    def test_再生位置は推定ではなく実測(self):
        """経過時間から計算した値ではないことを、一時停止を挟んで確かめる。

        推定だと止めている間も進んでしまうので、上のテストと合わせて
        「本当に装置に聞いている」ことが担保される。
        """
        instance = self._player()
        instance.open(self.wav, origin=30.0)
        instance.play(2000)
        time.sleep(0.3)
        # origin を足した「曲全体の中での位置」を返す
        self.assertGreater(instance.position(), 32.0)
        self.assertLess(instance.position(), 34.0)

    def test_終わりを指定するとそこで止まる(self):
        instance = self._player()
        instance.open(self.wav)
        instance.play(0, 500)
        time.sleep(1.2)
        self.assertNotEqual(instance.mode(), "playing", "指定した終わりで止まっていない")

    def test_開き直すと前のものは閉じる(self):
        instance = self._player()
        instance.open(self.wav)
        first = instance._alias
        instance.open(self.wav)
        self.assertNotEqual(instance._alias, first, "別名を使い回している")
        self.assertTrue(instance.is_open)

    def test_開いていなければ何をしても落ちない(self):
        instance = player.Player()
        instance.play(0)
        instance.pause()
        instance.resume()
        instance.stop()
        instance.close()
        self.assertIsNone(instance.position_ms())
        self.assertIsNone(instance.mode())
        self.assertFalse(instance.is_open)

    def test_無いファイルは理由を言って断る(self):
        instance = self._player()
        with self.assertRaises(player.PlayerError):
            instance.open(self.tmp / "ありません.wav")


@unittest.skipUnless(player.AVAILABLE, "Windows 以外では鳴らせません")
class EditorPlaybackTest(ToolTestCase):
    """音源エディタの再生を**実際に鳴らして**確かめる。

    ここが壊れると「押しても鳴らない / カーソルだけ動く」という形で出るが、
    ウィジェットを組み立てるだけのテストでは捕まらない。
    """

    def setUp(self):
        super().setUp()
        if not audio.is_available():
            self.skipTest("ffmpeg が無いためスキップします")
        try:
            import tkinter as tk
        except ImportError:  # pragma: no cover
            self.skipTest("tkinter が利用できません")
        try:
            self.root = tk.Tk()
        except Exception as err:  # pragma: no cover - 画面が無い環境
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        # 壊すだけでは回収されず、あとでワーカースレッドの GC に拾われる
        # （`helpers.close_tk` の説明を参照）。子から順に渡す。
        self.addCleanup(close_tk, self, "editor", "root")

        from bgm_tool import builder
        from bgm_tool.ui.waveform_editor import WaveformEditor

        source = self.source_dir / "tone.wav"
        subprocess.run(
            [str(audio.ffmpeg_path()), "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=120", "-ac", "2",
             str(source)],
            check=True, capture_output=True,
        )
        addon = self.db.create_addon("再生")
        category = self.db.add_category(addon.id, "テスト")
        song = self.db.add_song(
            category_id=category, display_name="曲",
            source_file_path=str(source), duration_seconds=120.0,
        )
        addon = self.db.load_addon(addon.id)
        builder.import_song_audio(addon, song.slug, source)

        self.editor = WaveformEditor(
            self.root, self.db, addon, self.db.get_song(song.id)
        )
        # 破棄は上の close_tk がまとめて面倒を見る（参照も外す）。

    def _pump(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.02)

    def test_開始位置から鳴らすと本当にそこから鳴る(self):
        self.editor.start = 40.0
        self.editor._sync_entries()
        self.editor._play_from_start()
        self._pump(3.0)

        self.assertEqual(self.editor._player.mode(), "playing")
        self.assertGreaterEqual(self.editor._cursor_time, 40.0)
        self.assertLess(self.editor._cursor_time, 45.0, "頭から鳴っている")

    def test_一時停止でカーソルが止まり_再開で進む(self):
        self.editor._play_from_cursor()
        self._pump(2.0)
        self.editor._toggle_pause()
        self._pump(0.3)

        before = self.editor._cursor_time
        self._pump(1.0)
        self.assertAlmostEqual(
            before, self.editor._cursor_time, delta=0.05,
            msg="止めたのにカーソルが進んでいる（位置を推定していないか）",
        )
        self.assertIn("一時停止", self.editor.playback_note.cget("text"))

        self.editor._toggle_pause()
        self._pump(1.0)
        self.assertGreater(self.editor._cursor_time, before + 0.3, "再開しても進まない")

    def test_窓の外へも飛べる(self):
        self.editor._play_from_cursor()
        self._pump(2.0)
        self.editor._seek_to(100.0)
        self._pump(2.5)

        self.assertGreaterEqual(self.editor._cursor_time, 100.0)
        self.assertEqual(self.editor._player.mode(), "playing")

    def test_止めると装置も閉じる(self):
        # 閉じ忘れると再生用 WAV を掴み続け、次に同じ名前で書き出せなくなる。
        self.editor._play_from_cursor()
        self._pump(1.5)
        self.editor._stop_playback()

        self.assertFalse(self.editor._playing)
        self.assertIsNone(self.editor._player.mode())


if __name__ == "__main__":
    unittest.main()
