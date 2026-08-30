# -*- coding: utf-8 -*-
"""GUI のスモークテスト。

mainloop には入らず、ウィジェットの組み立てと一覧の更新だけを走らせる。
配置ミスや属性名のタイプミスは、これだけでもほぼ落ちる。
画面が無い環境（CI 等）では丸ごとスキップする。
"""

import time
import unittest
from pathlib import Path

from helpers import ToolTestCase, close_tk

try:
    import tkinter as tk
    from tkinter import ttk as ttk_module
except ImportError:  # pragma: no cover - tkinter 無しの環境
    tk = None
    ttk_module = None


class _FakeKey:
    """キーイベントの代わり。`state` のビット 0 が Shift。

    `widget` は「キーを受けたウィジェット」。数値欄なら横取りしない判定に使う。
    """

    def __init__(self, state: int = 0, widget=None):
        self.state = state
        self.widget = widget


class _FakeMouse:
    """マウスイベントの代わり。"""

    def __init__(self, x: float, y: float = 50):
        self.x = x
        self.y = y


class TkTestCase(ToolTestCase):
    """Tk を使うテストの共通の後始末（`helpers.close_tk` の説明を参照）。"""

    def _close_tk(self) -> None:
        close_tk(self, "root")


class UiSmokeTest(TkTestCase):
    def setUp(self):
        super().setUp()
        if tk is None:
            self.skipTest("tkinter が利用できません")
        # ここで Tk() を作れなければ画面が無い環境なのでスキップする。
        # 判定のためだけに import 時点で Tk を作って壊すと、
        # 後続の ttk がテーマ変更イベントを死んだウィンドウへ投げて騒がしくなる。
        try:
            self.root = tk.Tk()
        except tk.TclError as err:  # pragma: no cover - 画面が無い環境
            # **理由をそのまま出す。** 「画面が無い」と決め打ちで書いていた頃、
            # 別の原因で Tk() が落ちてもそう表示され、テストが 1 件ずつ
            # 黙って消えていることに気づけなかった（禁止事項 8-2 と同じ話）。
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        self.addCleanup(self._close_tk)

    def test_main_window_builds_and_lists_content(self):
        from bgm_tool.ui.main import MainWindow

        addon = self.make_addon("スモーク")
        battle = self.db.add_category(addon.id, "戦闘")
        self.db.add_category(addon.id, "街")
        self.add_song(addon, battle, "戦闘曲", "battle.mp3", loop=True, volume=0.5)

        window = MainWindow(self.root, self.db, self.db.load_addon(addon.id))
        self.root.update_idletasks()

        self.assertEqual(window.category_list.size(), 2)
        self.assertIn("戦闘", window.category_list.get(0))
        self.assertEqual(len(window.song_list.get_children()), 1)
        # 列は (表示名, タグ, 長さ, ループ, 音量, 編集, LUFS)。
        values = window.song_list.item(window.song_list.get_children()[0], "values")
        self.assertEqual(values[0], "戦闘曲")
        self.assertEqual(values[1], "", "タグは付けていない")
        self.assertEqual(values[3], "○")
        self.assertEqual(values[4], "0.50")
        self.assertIn("スモーク", window.title_var.get())
        self.assertIn("2 カテゴリ / 1 曲", window.title_var.get())
        self.assertRegex(window.title_var.get(), r"約 [\d.]+ (KB|MB|GB)")

    def test_audio_option_checkboxes_reflect_the_project(self):
        from bgm_tool.ui.main import MainWindow

        addon = self.make_addon("設定")
        self.db.add_category(addon.id, "カテゴリ")
        self.db.set_audio_options(addon.id, normalize_loudness=True, mono=False)

        window = MainWindow(self.root, self.db, self.db.load_addon(addon.id))
        self.root.update_idletasks()
        self.assertTrue(window.normalize_var.get())
        self.assertFalse(window.mono_var.get())

        # チェックを外したら DB にも反映される
        window.normalize_var.set(False)
        window.mono_var.set(True)
        window._save_audio_options()
        reloaded = self.db.load_addon(addon.id)
        self.assertFalse(reloaded.normalize_loudness)
        self.assertTrue(reloaded.mono)

    def test_startup_screen_is_actually_visible(self):
        """「プロセスは生きているのに画面が出ない」を捕まえるためのテスト。

        起動画面を withdraw した root の transient な Toplevel にすると、
        Tk の仕様で Toplevel 自身も withdrawn になり、何も表示されないまま
        mainloop に入ってしまう（2026-08-02 に実際に踏んだ）。
        """
        from bgm_tool.ui.main import build_startup

        self.make_addon("プロジェクトA")
        frame = build_startup(self.root, self.db, lambda _addon: None)
        self.root.deiconify()
        self.root.update()

        self.assertTrue(self.root.winfo_ismapped(), "root が表示されていない")
        self.assertTrue(frame.winfo_ismapped(), "起動画面が配置されていない")
        self.assertTrue(frame.winfo_viewable(), "起動画面が画面に出ていない")
        self.assertGreater(frame.winfo_width(), 1, "起動画面に大きさが無い")

    def test_startup_screen_lists_projects_and_reports_the_choice(self):
        from bgm_tool.ui.startup import StartupFrame

        first = self.make_addon("プロジェクトA")
        self.make_addon("プロジェクトB")

        chosen = []
        frame = StartupFrame(self.root, self.db, chosen.append)
        frame.grid()
        self.addCleanup(frame.destroy)
        self.root.update_idletasks()

        self.assertEqual(len(frame.tree.get_children()), 2)

        frame.tree.selection_set(str(first.id))
        frame._open_selected()
        self.assertEqual(len(chosen), 1)
        self.assertEqual(chosen[0].id, first.id)

    def test_startup_dialog_is_visible_over_a_shown_parent(self):
        """「別のプロジェクトを開く」側は Toplevel のままで問題ない。"""
        from bgm_tool.ui.startup import StartupDialog

        self.make_addon("プロジェクトA")
        self.root.deiconify()
        self.root.update()

        dialog = StartupDialog(self.root, self.db)
        self.addCleanup(dialog.destroy)
        self.root.update()
        self.assertTrue(dialog.winfo_viewable(), "親が表示されていればダイアログも出る")
        self.assertEqual(len(dialog.frame.tree.get_children()), 1)

    def test_song_dialog_builds(self):
        from bgm_tool.ui.song_dialog import SongDialog

        addon = self.make_addon("スモーク")
        category = self.db.add_category(addon.id, "戦闘")
        song = self.add_song(addon, category, "曲", "a.mp3")

        dialog = SongDialog(self.root, self.db, self.db.load_addon(addon.id), song=song)
        self.addCleanup(dialog.destroy)
        self.root.update_idletasks()
        self.assertEqual(dialog.name_var.get(), "曲")
        self.assertEqual(dialog.category_combo.get(), "戦闘")


class WaveformEditorSmokeTest(TkTestCase):
    """音源エディタの組み立てと、ハンドル操作 → DB 保存まで。

    波形の描画は差し替える。ここで見たいのは画面の組み立てと値の受け渡しで、
    ffmpeg が本当に PNG を吐くかは test_end_to_end.py が実物で見ている。
    """

    def setUp(self):
        super().setUp()
        if tk is None:
            self.skipTest("tkinter が利用できません")
        try:
            self.root = tk.Tk()
        except tk.TclError as err:  # pragma: no cover - 画面が無い環境
            # **理由をそのまま出す。** 「画面が無い」と決め打ちで書いていた頃、
            # 別の原因で Tk() が落ちてもそう表示され、テストが 1 件ずつ
            # 黙って消えていることに気づけなかった（禁止事項 8-2 と同じ話）。
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        self.addCleanup(self._close_tk)

        from unittest import mock

        from bgm_tool.ui import waveform_editor as module

        # 描画要求は投げさせない（スレッドと ffmpeg をテストに持ち込まない）。
        # **本物は取っておく** — 描画そのものを見たいテストが呼び直せるように。
        self.real_request_render = module.WaveformEditor._request_render
        patcher = mock.patch.object(module.WaveformEditor, "_request_render", lambda _self: None)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.addon = self.make_addon("エディタ")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def _open(self):
        return self._open_with(self.addon, self.db.get_song(self.song.id))

    def _open_with(self, addon, song):
        from bgm_tool.ui.waveform_editor import WaveformEditor

        editor = WaveformEditor(self.root, self.db, addon, song)
        self.addCleanup(editor.destroy)
        self.root.update_idletasks()
        return editor

    def test_時間の表示と読み取りが往復する(self):
        from bgm_tool.ui.waveform_editor import format_time, parse_time

        self.assertEqual(format_time(30.25), "0:30.250")
        self.assertEqual(format_time(125.5), "2:05.500")
        self.assertAlmostEqual(parse_time("2:05.500"), 125.5)
        self.assertAlmostEqual(parse_time("30.25"), 30.25)
        with self.assertRaises(ValueError):
            parse_time("あ")

    def test_開いたときは曲全体が選ばれている(self):
        editor = self._open()
        self.assertEqual(editor.start, 0.0)
        self.assertAlmostEqual(editor.end, self.song.duration_seconds)
        self.assertEqual(editor.start_var.get(), "0:00.000")

    def test_保存した編集が開き直しても残る(self):
        editor = self._open()
        editor.start_var.set("0:10.000")
        editor.end_var.set("0:40.000")
        editor.fade_out_var.set("2.0")
        editor._apply_entries()
        editor._save()

        song = self.db.get_song(self.song.id)
        self.assertAlmostEqual(song.edit_start, 10.0)
        self.assertAlmostEqual(song.edit_end, 40.0)
        self.assertAlmostEqual(song.fade_out, 2.0)

        reopened = self._open()
        self.assertAlmostEqual(reopened.start, 10.0)
        self.assertAlmostEqual(reopened.end, 40.0)

    def test_フェードが編集後の長さを超えたら詰める(self):
        # そのまま保存させると DB 側の検証で弾かれるので、その手前で収める。
        editor = self._open()
        editor.start_var.set("0:10.000")
        editor.end_var.set("0:14.000")
        editor.fade_in_var.set("3.0")
        editor.fade_out_var.set("3.0")
        editor._apply_entries()
        self.assertLessEqual(editor.fade_in + editor.fade_out, 4.0 + 1e-6)

    def test_読めない値を入れても壊れず元に戻る(self):
        editor = self._open()
        editor.start_var.set("あいうえお")
        editor._apply_entries()
        self.assertEqual(editor.start, 0.0)
        self.assertEqual(editor.start_var.get(), "0:00.000")

    def test_終了位置が開始より前なら受け付けない(self):
        editor = self._open()
        editor.start_var.set("0:40.000")
        editor.end_var.set("0:10.000")
        editor._apply_entries()
        self.assertEqual(editor.start, 0.0, "逆転した値を取り込んでいる")

    def test_編集を解除できる(self):
        self.db.set_song_edit(self.song.id, 10.0, 40.0, 1.0, 1.0)
        editor = self._open()
        self.assertAlmostEqual(editor.start, 10.0)

        editor._clear_edits()
        editor._save()
        self.assertFalse(self.db.get_song(self.song.id).has_edits())

    def test_ズームしても表示範囲が曲の外へ出ない(self):
        editor = self._open()
        editor._zoom(0.1, anchor=0.0)
        self.assertGreaterEqual(editor.view_start, 0.0)
        editor._zoom(0.1, anchor=editor.duration)
        self.assertLessEqual(editor.view_end, editor.duration + 1e-6)
        editor._zoom_all()
        self.assertEqual(editor.view_start, 0.0)

    def test_矢印キーでハンドルを細かく動かせる(self):
        # ドラッグだけだと 5 分の曲で 1px が 0.3 秒以上になり、
        # 設計書 1章の動機（1 秒だけ余分に切る）が達成できない。
        editor = self._open()
        editor._set_active_handle("start")

        editor._nudge(1, _FakeKey(state=0))
        self.assertAlmostEqual(editor.start, 0.1, places=3)
        editor._nudge(1, _FakeKey(state=1))  # Shift
        self.assertAlmostEqual(editor.start, 0.11, places=3)
        editor._nudge(-1, _FakeKey(state=0))
        self.assertAlmostEqual(editor.start, 0.01, places=3)

    def test_矢印キーの対象をTabで切り替えられる(self):
        editor = self._open()
        editor._set_active_handle("start")
        before = editor.end

        editor._on_tab(_FakeKey(state=0))
        self.assertEqual(editor._active_handle, "end")
        editor._nudge(-1, _FakeKey(state=0))
        self.assertAlmostEqual(editor.end, before - 0.1, places=3)
        self.assertEqual(editor.start, 0.0, "開始側が動いている")

    def test_ハンドルは範囲の外へ出ない(self):
        editor = self._open()
        editor._set_active_handle("start")
        for _ in range(30):
            editor._nudge(-1, _FakeKey(state=0))
        self.assertGreaterEqual(editor.start, 0.0)

        editor._set_active_handle("end")
        for _ in range(30):
            editor._nudge(1, _FakeKey(state=0))
        self.assertLessEqual(editor.end, editor.duration + 1e-6)

    def test_数値欄に入力中はキーを横取りしない(self):
        # ここを取りこぼすと、開始位置を打ち込む矢印キーでハンドルが動く。
        editor = self._open()
        entry = ttk_module.Entry(editor)
        self.addCleanup(entry.destroy)

        from_entry = _FakeKey(state=0, widget=entry)
        self.assertFalse(editor._keys_are_for_canvas(from_entry))
        self.assertIsNone(editor._nudge(1, from_entry))
        self.assertEqual(editor.start, 0.0, "数値欄の入力でハンドルが動いている")

        # 波形の側から来たキーはちゃんと効く
        from_canvas = _FakeKey(state=0, widget=editor.edit)
        self.assertTrue(editor._keys_are_for_canvas(from_canvas))
        self.assertEqual(editor._nudge(1, from_canvas), "break")

    def _fixed_width(self, editor, width=900):
        """withdraw 中は配置されず幅が 1 になるので、実ウィンドウ相当に固定する。"""
        editor.edit.winfo_width = lambda: width
        return width

    def test_ハンドルを掴んだだけでは動かない(self):
        # ズームインしていると 1px が数ミリ秒なので気づかないが、ズームアウトすると
        # 1px が 0.3 秒になり、線の近くを掴んだだけで数秒ずれていた。
        editor = self._open()
        width = self._fixed_width(editor)
        editor.start = 30.5
        editor.end = 200.0
        editor.view_start, editor.view_end = 0.0, editor.duration

        x = editor._time_to_x(editor.start, width) + 5  # 線から 5px ずれた場所を掴む
        editor._on_edit_press(_FakeMouse(x))
        self.assertEqual(editor._drag, "start", "5px ずれた場所で掴めていない")
        editor._on_edit_drag(_FakeMouse(x))  # そのまま動かさない
        editor._on_edit_release(None)

        self.assertAlmostEqual(editor.start, 30.5, places=3, msg="掴んだだけで飛んでいる")

    def test_掴んだ位置との差を保ってドラッグする(self):
        editor = self._open()
        width = self._fixed_width(editor)
        editor.start = 30.0
        editor.view_start, editor.view_end = 0.0, editor.duration

        grab_x = editor._time_to_x(editor.start, width) + 4
        editor._on_edit_press(_FakeMouse(grab_x))
        # 30px ぶん右へ動かしたら、ハンドルも 30px ぶんだけ動く
        editor._on_edit_drag(_FakeMouse(grab_x + 30))
        editor._on_edit_release(None)

        expected = 30.0 + 30 * (editor.duration / width)
        self.assertAlmostEqual(editor.start, expected, places=2)

    def test_ズームしてもハンドルの値は変わらない(self):
        editor = self._open()
        self._fixed_width(editor)
        editor.start, editor.end = 30.5, 200.0

        editor._zoom(0.05, anchor=30.0)
        editor._zoom_all()
        editor._zoom(0.5)

        self.assertAlmostEqual(editor.start, 30.5, places=6)
        self.assertAlmostEqual(editor.end, 200.0, places=6)

    def test_近いほうのハンドルを掴む(self):
        editor = self._open()
        width = self._fixed_width(editor)
        editor.start, editor.end = 30.0, 30.4  # 重なるくらい近い
        editor.view_start, editor.view_end = 0.0, editor.duration

        self.assertEqual(
            editor._grab_target(editor._time_to_x(30.0, width) - 1, width), "start"
        )
        self.assertEqual(
            editor._grab_target(editor._time_to_x(30.4, width) + 1, width), "end"
        )
        # 遠ければ掴まない（再生位置の指定になる）
        self.assertIsNone(editor._grab_target(width - 5, width))

    def test_元に戻せる(self):
        editor = self._open()
        width = self._fixed_width(editor)
        editor.view_start, editor.view_end = 0.0, editor.duration

        # ハンドルを動かす → 戻す
        grab_x = editor._time_to_x(editor.start, width)
        editor._on_edit_press(_FakeMouse(grab_x))
        editor._on_edit_drag(_FakeMouse(grab_x + 60))
        editor._on_edit_release(None)
        moved = editor.start
        self.assertGreater(moved, 0.0)

        editor._undo()
        self.assertAlmostEqual(editor.start, 0.0, places=3)

    def test_カットも元に戻せる(self):
        editor = self._open()
        editor.selection = (10.0, 20.0)
        editor._cut_selection()
        self.assertEqual(len(editor.cuts), 1)

        editor._undo()
        self.assertEqual(editor.cuts, [], "カットが戻っていない")

    def test_編集の解除も元に戻せる(self):
        editor = self._open()
        editor.start = 30.0
        editor.selection = (40.0, 50.0)
        editor._cut_selection()

        editor._clear_edits()
        self.assertEqual(editor.cuts, [])
        editor._undo()
        self.assertEqual(len(editor.cuts), 1, "解除を取り消せていない")

    def test_履歴が無ければ何も起きない(self):
        editor = self._open()
        editor._undo()
        self.assertEqual(editor.start, 0.0)

    def test_隣の曲へ移れる(self):
        editor = self._open()
        # setUp で 1 曲しかないので、隣は無い
        self.assertIsNone(editor._neighbour(1))
        self.assertIsNone(editor._neighbour(-1))

        self.add_song(self.addon, self.category, "次の曲", "next.mp3")
        addon = self.db.load_addon(self.addon.id)
        editor2 = self._open_with(addon, self.db.get_song(self.song.id))
        self.assertIsNotNone(editor2._neighbour(1))
        self.assertEqual(editor2._neighbour(1).display_name, "次の曲")
        self.assertIsNone(editor2._neighbour(-1))

    def test_次の曲へは保存してから移る(self):
        self.add_song(self.addon, self.category, "次の曲", "next.mp3")
        addon = self.db.load_addon(self.addon.id)
        editor = self._open_with(addon, self.db.get_song(self.song.id))

        editor.start_var.set("0:10.000")
        editor._apply_entries()
        editor._navigate(1)

        self.assertIsNotNone(editor.navigate_to, "移動先が決まっていない")
        self.assertAlmostEqual(self.db.get_song(self.song.id).edit_start, 10.0)

    def test_パックに入る音では正規化や音量も掛かる(self):
        editor = self._open()
        editor.volume_var.set(0.5)
        self.db.set_audio_options(self.addon.id, normalize_loudness=True, mono=True)
        editor.addon = self.db.load_addon(self.addon.id)

        editor.packed_sound_var.set(False)
        self.assertNotIn("loudnorm", editor._playback_filter_chain())

        editor.packed_sound_var.set(True)
        chain = editor._playback_filter_chain()
        self.assertIn("loudnorm", chain)
        self.assertIn("volume=", chain)
        # フェードは掛けない（窓で切り出しているので位置が当てはまらない）
        self.assertNotIn("afade", chain)

    def test_既定でパックに入る音が鳴る(self):
        # 聴いている音と配る音が違うと、モノラル化や正規化で印象が変わったことに
        # 実機まで気づけない。既定を「素の音」にしていた頃の作りへ戻さないための番。
        editor = self._open()
        self.assertTrue(editor.packed_sound_var.get())

    def test_帯域は折れ線とスペクトログラムを両方出す(self):
        editor = self._open()
        self.assertTrue(editor.spectrogram_var.get(), "スペクトログラムが既定で出ていない")
        # 折れ線の側は消えない（スライダーとの対応が付かなくなるため）
        self.assertTrue(editor.spectrum.winfo_exists())
        self.assertTrue(editor.spectrogram.winfo_exists())

        editor.spectrogram_var.set(False)
        editor._on_spectrogram_toggled()
        self.assertEqual(editor.spectrogram.winfo_manager(), "", "隠れていない")

    def test_一致度が低い候補では終了位置を動かさない(self):
        """当てられなかったときに、それらしい候補を勝手に採らない（8-2）。"""
        from unittest import mock

        from bgm_tool import loopfinder
        from bgm_tool.ui import waveform_editor as editor_module

        editor = self._open()
        editor.end = 100.0
        weak = loopfinder.SeamCandidate(end=42.0, score=0.2, shift=-58.0)

        with mock.patch.object(editor_module.messagebox, "showinfo") as info, \
                mock.patch.object(editor_module.messagebox, "askyesno") as ask:
            editor._on_seam_found([weak])

        self.assertAlmostEqual(editor.end, 100.0, msg="低い候補で動かしている")
        self.assertTrue(info.called, "見つからなかったことを伝えていない")
        self.assertFalse(ask.called, "採用するか聞いてしまっている")
        self.assertFalse(editor._seam_searching)

    def test_良い候補は確認してから採る(self):
        from unittest import mock

        from bgm_tool import loopfinder
        from bgm_tool.ui import waveform_editor as editor_module

        editor = self._open()
        editor.end = 100.0
        good = loopfinder.SeamCandidate(end=96.5, score=0.95, shift=-3.5)

        with mock.patch.object(editor_module.messagebox, "askyesno", return_value=False):
            editor._on_seam_found([good])
        self.assertAlmostEqual(editor.end, 100.0, msg="断ったのに動いている")

        with mock.patch.object(editor_module.messagebox, "askyesno", return_value=True):
            editor._on_seam_found([good])
        self.assertAlmostEqual(editor.end, 96.5)
        # 元に戻せること（押し間違えても取り返せる）
        editor._undo()
        self.assertAlmostEqual(editor.end, 100.0)

    def test_1件の例外で画面の更新が止まらない(self):
        """ここが止まると、波形もグラフも再生も**全部**動かなくなる。

        Tk は例外を握るので画面には何も出ず、「操作しても何も変わらない」
        という一番分かりにくい壊れ方をする。
        """
        editor = self._open()
        editor._queue.put(("spectrum", ("引数の数が違う",)))

        editor._poll_queue()  # 例外が出ても外へ漏らさない

        self.assertIsNotNone(editor._poll_after_id, "次のポーリングが予約されていない")
        self.assertIn("内部エラー", editor.playback_note.cget("text"))

        # 続きの結果はちゃんと処理される
        editor._queue.put(("play_error", "テスト"))
        editor._poll_queue()
        self.assertIn("テスト", editor.playback_note.cget("text"))

    def test_測っている間もそう表示する(self):
        # 数百 ms とはいえ無反応だと「効いていない」と判断される（実際その報告が来た）。
        editor = self._open()
        editor.spectrum_note.configure(text="")
        editor._schedule_spectrum()
        self.assertIn("測っています", editor.spectrum_note.cget("text"))

    def test_他のアプリと同じように最大化_最小化できる(self):
        # transient を掛けると Windows ではツールウィンドウ扱いになり、
        # 最大化・最小化のボタンが消える。数十分居座って作業する画面なので外す。
        editor = self._open()
        self.assertEqual(editor.wm_transient(), "", "transient のままでは最大化できない")
        self.assertEqual(editor.grab_current(), None, "掴んだままだと裏の窓が固まる")

    def test_表示サイズを変えても位置がずれない(self):
        """窓の大きさを変えた直後、新しい絵が届くまでの数百 ms の話。

        古い幅の絵が貼られたまま新しい幅で線を引くと、**絵と線がずれて
        「開始位置が動いた」ように見える**（実際そう報告された）。
        位置そのものは動いていないので、絵に合わせて描けばずれない。
        """
        editor = self._open()
        editor.start = 30.0
        editor.view_start, editor.view_end = 0.0, editor.duration

        # 1100px で描いた絵が貼ってある状態にする
        editor._images["edit"] = object()
        editor._image_widths["edit"] = 1100
        editor.edit.winfo_width = lambda: 1100
        before = editor._time_to_x(editor.start, editor._drawing_width("edit", editor.edit))

        # 窓を広げた直後（キャンバスは 1400px、絵はまだ 1100px のまま）
        editor.edit.winfo_width = lambda: 1400
        after = editor._time_to_x(editor.start, editor._drawing_width("edit", editor.edit))
        self.assertAlmostEqual(before, after, msg="絵と線がずれている")

        # 新しい絵が届いたら、そこで初めて新しい幅になる
        editor._image_widths["edit"] = 1400
        widened = editor._time_to_x(editor.start, editor._drawing_width("edit", editor.edit))
        self.assertGreater(widened, after, "描き直したのに広がっていない")

    def test_二重に開かせない(self):
        # grab_set を外したぶん、開いている間にもう一度押せてしまう。
        # 2 つ開くと、片方の保存をもう片方が古い値で上書きする。
        from bgm_tool.ui import waveform_editor as editor_module

        editor = self._open()
        editor_module._OPEN_EDITOR = editor
        self.addCleanup(setattr, editor_module, "_OPEN_EDITOR", None)

        saved = editor_module.edit_waveform(
            self.root, self.db, self.addon, self.db.get_song(self.song.id)
        )
        self.assertFalse(saved)
        self.assertTrue(editor.winfo_exists(), "開いていた方が閉じられている")

    def test_窓の大きさを変えても音が切れない(self):
        """描き直しと音の作り直しを混ぜない。

        キャンバスの `<Configure>` は窓の大きさを変えるたびに飛んでくる。
        そこから再生の作り直しまで走ると、**リサイズのたびに音が途切れる**
        （実際そう報告された）。
        """
        editor = self._open()
        editor._playing = True  # 鳴っている最中のつもり
        self.addCleanup(setattr, editor, "_playing", False)

        editor._schedule_spectrum()
        self.assertIsNone(
            editor._eq_restart_after_id, "描き直しだけで再生を作り直している"
        )

        # イコライザを変えたときは、ちゃんと作り直す
        editor._on_eq_changed()
        self.assertIsNotNone(
            editor._eq_restart_after_id, "EQ を変えても鳴っている音に反映されない"
        )

    def test_リサイズは描き直しだけを予約する(self):
        editor = self._open()
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)

        editor.spectrum.event_generate("<Configure>")
        editor.update_idletasks()
        self.assertIsNone(editor._eq_restart_after_id, "リサイズで音が作り直される")

    # --- 再生バーを掴んで動かす（スクラブ） ---------------------------------

    def _edit_width(self, editor, width: int = 800) -> int:
        """描画に使う幅を決め打ちする。

        テストでは窓を出していないので `winfo_width()` が 1 を返す。そのままだと
        開始・終了・再生バーが全部同じ x に潰れて、掴み分けの検証にならない。
        `_drawing_width` は「いま貼ってある絵の幅」を返すので、そこへ入れる。
        """
        # 中身は使わないが、`_draw_edit` が実際に貼るので本物の画像が要る。
        editor._images["edit"] = tk.PhotoImage(master=editor, width=1, height=1)
        editor._image_widths["edit"] = width
        return editor._drawing_width("edit", editor.edit)

    def _fake_player(self, editor, played: list, open_: bool = True):
        """`Player.is_open` は読み取り専用なので、丸ごと差し替える。"""

        class _FakePlayer:
            is_open = open_

            def play(self, begin_ms=0, end_ms=None):
                played.append(begin_ms)

            def mode(self):
                return "playing"

            def position(self):
                return None

            def stop(self):
                pass

            def close(self):
                pass

        editor._player = _FakePlayer()
        return editor._player

    def test_再生バーの上を掴むと再生バーが対象になる(self):
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 100.0
        editor.start = 0.0
        editor.end = 100.0
        editor._cursor_time = 50.0
        width = self._edit_width(editor)
        x = editor._time_to_x(50.0, width)
        self.assertEqual(editor._grab_target(x, width), "cursor")

    def test_区間のハンドルと重なったら区間のほうを掴む(self):
        """止めている間、再生バーは開始位置の上に重なっている。

        ここで再生バーを先に見ると、**開始位置を掴めなくなる**。
        切る作業のほうが主なので、重なったときは区間に譲る。
        """
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 100.0
        editor.start = 20.0
        editor._cursor_time = 20.0
        width = self._edit_width(editor)
        x = editor._time_to_x(20.0, width)
        self.assertEqual(editor._grab_target(x, width), "start")

    def test_再生バーを掴んで離すとその場所へ飛ぶ(self):
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 100.0
        editor.start = 0.0
        editor.end = 100.0
        editor._cursor_time = 50.0
        width = self._edit_width(editor)

        seeks = []
        editor._seek_to = lambda seconds: seeks.append(seconds)

        editor._on_edit_press(_FakeMouse(editor._time_to_x(50.0, width)))
        self.assertEqual(editor._drag, "cursor")
        self.assertTrue(editor._scrubbing)

        editor._on_edit_drag(_FakeMouse(editor._time_to_x(70.0, width)))
        self.assertAlmostEqual(editor._cursor_time, 70.0, delta=0.5)

        editor._on_edit_release(_FakeMouse(editor._time_to_x(70.0, width)))
        self.assertFalse(editor._scrubbing)
        self.assertEqual(len(seeks), 1)
        self.assertAlmostEqual(seeks[0], 70.0, delta=0.5)

    def test_再生バーを動かしても元に戻す履歴が汚れない(self):
        """再生バーは曲の内容ではない。Ctrl+Z の相手にしてはいけない。"""
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 100.0
        editor.start = 0.0
        editor.end = 100.0
        editor._cursor_time = 50.0
        width = self._edit_width(editor)
        before = len(editor._undo_stack)

        editor._on_edit_press(_FakeMouse(editor._time_to_x(50.0, width)))
        editor._on_edit_drag(_FakeMouse(editor._time_to_x(70.0, width)))
        editor._on_edit_release(_FakeMouse(editor._time_to_x(70.0, width)))
        self.assertEqual(len(editor._undo_stack), before)

    def test_掴んでいる最中は装置の位置で上書きしない(self):
        editor = self._open()
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._scrubbing = True
        editor._cursor_time = 70.0
        player = self._fake_player(editor, [])
        player.position = lambda: 12.0

        editor._tick_cursor()
        self.assertAlmostEqual(editor._cursor_time, 70.0, msg="手で動かした位置が戻された")

    def test_スクラブは間引かれる(self):
        """マウスを動かすと 1 秒に数十回来る。毎回シークすると音が前へ進まない。"""
        editor = self._open()
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._paused = False
        editor._play_origin = 0.0
        editor._play_limit = 30.0
        played = []
        self._fake_player(editor, played)

        editor._last_scrub_at = 0.0
        editor._scrub_to(5.0)
        editor._scrub_to(6.0)
        editor._scrub_to(7.0)
        self.assertEqual(len(played), 1, "間引かずに投げ続けている")

    def test_窓の外へのスクラブは作り直さない(self):
        editor = self._open()
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._paused = False
        editor._play_origin = 0.0
        editor._play_limit = 30.0
        played = []
        self._fake_player(editor, played)

        editor._last_scrub_at = 0.0
        editor._scrub_to(90.0)  # 窓の外
        self.assertEqual(played, [], "窓の外でも装置へ投げている")

    def test_スクラブを切ってあれば音は出さない(self):
        editor = self._open()
        editor.prefs["editor_scrub"] = False
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._paused = False
        editor._play_origin = 0.0
        editor._play_limit = 30.0
        played = []
        self._fake_player(editor, played)

        editor._last_scrub_at = 0.0
        editor._scrub_to(5.0)
        self.assertEqual(played, [])

    # --- 再生バーの追いかけ -------------------------------------------------

    def test_再生バーが右端まで来たら表示を送る(self):
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 30.0
        editor._cursor_time = 29.5
        editor._follow_playhead()
        self.assertGreater(editor.view_start, 0.0, "表示が付いてきていない")
        self.assertAlmostEqual(editor.view_end - editor.view_start, 30.0, delta=0.01)

    def test_全体表示なら送らない(self):
        editor = self._open()
        editor._zoom_all()
        before = editor.view_start
        editor._cursor_time = editor.duration - 0.1
        editor._follow_playhead()
        self.assertAlmostEqual(editor.view_start, before)

    def test_掴んでいる最中は追いかけない(self):
        """表示が動くと、掴んでいるバーが手に付いてこなくなる。"""
        editor = self._open()
        editor.view_start = 0.0
        editor.view_end = 30.0
        editor._cursor_time = 29.5
        editor._scrubbing = True
        editor._follow_playhead()
        self.assertAlmostEqual(editor.view_start, 0.0)

    def test_追いかけを切ってあれば動かない(self):
        editor = self._open()
        editor.prefs["editor_follow_cursor"] = False
        editor.view_start = 0.0
        editor.view_end = 30.0
        editor._cursor_time = 29.5
        editor._follow_playhead()
        self.assertAlmostEqual(editor.view_start, 0.0)

    # --- A/B とエディタ自身の設定 -------------------------------------------

    def test_ABは待たずにその場で切り替える(self):
        """つまみ用のまとめ（220ms）を通さない。1 回押して 1 回切り替わるもの。"""
        editor = self._open()
        restarts = []
        editor._restart_playback_for_eq = lambda: restarts.append(True)
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)

        before = editor.packed_sound_var.get()
        editor._toggle_packed_sound()
        self.assertNotEqual(editor.packed_sound_var.get(), before)
        self.assertEqual(len(restarts), 1, "その場で鳴らし直していない")
        self.assertIsNone(editor._eq_restart_after_id, "待ちの予約が残っている")

    def test_止まっていてもABは切り替わる(self):
        editor = self._open()
        editor._playing = False
        before = editor.packed_sound_var.get()
        editor._toggle_packed_sound()
        self.assertNotEqual(editor.packed_sound_var.get(), before)

    def test_閉じると窓の大きさを覚える(self):
        from bgm_tool import settings as settings_module

        editor = self._open_with(self.addon, self.db.get_song(self.song.id))
        editor.geometry("1200x820+30+20")
        editor.update_idletasks()
        editor.destroy()
        self.assertIn("1200x820", settings_module.load()["editor_geometry"])

    def test_覚えた大きさで開き直す(self):
        from bgm_tool import settings as settings_module

        settings_module.update(editor_geometry="1200x820+30+20")
        editor = self._open()
        editor.update_idletasks()
        self.assertIn("1200x820", editor.geometry())

    def test_設定の既定が画面に効く(self):
        from bgm_tool import settings as settings_module

        settings_module.update(editor_packed_sound=False, editor_spectrogram=False)
        editor = self._open()
        self.assertFalse(editor.packed_sound_var.get())
        self.assertFalse(editor.spectrogram_var.get())

    def test_自分のプリセットを保存して呼び出せる(self):
        from bgm_tool import equalizer as eq_module
        from bgm_tool import settings as settings_module

        editor = self._open()
        editor.eq = eq_module.Equalizer(
            mode=eq_module.MODE_PARAMETRIC,
            highpass=80,
            parametric=(eq_module.Band(frequency=300.0, gain=-5.0, q=2.0),),
        )
        settings_module.save_eq_preset("うちの素材", editor.eq.to_json())
        editor._reload_user_presets(select="うちの素材")
        self.assertEqual(editor.user_preset_var.get(), "うちの素材")

        # 別の設定にしてから呼び出す。**バンドごと**戻ること。
        editor.eq = eq_module.Equalizer()
        editor._pull_eq_into_widgets()
        editor._apply_user_preset()
        self.assertEqual(editor.eq.mode, eq_module.MODE_PARAMETRIC)
        self.assertEqual(editor.eq.highpass, 80)
        self.assertEqual(len(editor.eq.parametric), 1)

    def test_プリセットの呼び出しはCtrl_Zで戻せる(self):
        from bgm_tool import equalizer as eq_module
        from bgm_tool import settings as settings_module

        editor = self._open()
        settings_module.save_eq_preset(
            "強め",
            eq_module.Equalizer(mode=eq_module.MODE_GRAPHIC, highpass=120).to_json(),
        )
        editor._reload_user_presets(select="強め")
        editor._apply_user_preset()
        self.assertEqual(editor.eq.highpass, 120)

        editor._undo()
        self.assertEqual(editor.eq.highpass, 0, "呼び出す前へ戻せない")

    # --- 設定の画面 ---------------------------------------------------------

    def _open_preferences_window(self):
        from bgm_tool.ui.preferences_dialog import PreferencesWindow

        window = PreferencesWindow(self.root)
        self.addCleanup(window.destroy)
        self.root.update_idletasks()
        return window

    def test_設定の画面が表のとおりに組み上がる(self):
        """**画面は表しか見ていない**ので、項目を足したらここに出る。"""
        from bgm_tool import preferences

        window = self._open_preferences_window()
        self.assertEqual(len(window.tabs.tabs()), len(preferences.GROUPS))
        # キャッシュのタブは実物を見せる部分があるが、そこにも設定はある。
        for setting in preferences.SETTINGS:
            self.assertIn(setting.key, window._variables, setting.key)

    def test_設定の画面が今の値を出す(self):
        from bgm_tool import preferences

        preferences.save({"grab_pixels": 18, "preview_sample_rate": 48000})
        window = self._open_preferences_window()
        collected = window.collect()
        self.assertEqual(collected["grab_pixels"], 18)
        self.assertEqual(collected["preview_sample_rate"], 48000)

    def test_打ち間違えても保存できる(self):
        """1 文字打ち間違えただけで OK が押せなくなるより、丸めて見せるほうがよい。"""
        from bgm_tool import preferences

        window = self._open_preferences_window()
        _setting, variable = window._variables["play_window_seconds"]
        variable.set("あいう")
        self.assertEqual(window.collect()["play_window_seconds"], 30)

        variable.set("9999")
        self.assertEqual(
            window.collect()["play_window_seconds"],
            preferences.BY_KEY["play_window_seconds"].maximum,
        )

    def test_キャッシュの一覧に実物が出る(self):
        from bgm_tool import paths

        directory = paths.wavecache_dir()
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "a.png").write_bytes(b"x" * 300)

        window = self._open_preferences_window()
        rows = [
            window.cache_list.item(iid, "values")
            for iid in window.cache_list.get_children()
        ]
        self.assertTrue(any(row[0].startswith("波形の画像") for row in rows))
        # 保管ファイルは「消せません」と明示する。
        self.assertTrue(any("消せません" in row[0] for row in rows))

    def test_エディタの設定ボタンが設定を読み直す(self):
        from bgm_tool import preferences
        from bgm_tool.ui import waveform_editor as module

        editor = self._open()
        preferences.save({"editor_spectrogram": False})
        # 画面は出さずに、押したあとの処理だけを走らせる。
        self.addCleanup(
            setattr, module.preferences_dialog, "open_preferences",
            module.preferences_dialog.open_preferences,
        )
        module.preferences_dialog.open_preferences = lambda _master: True
        editor._open_preferences()
        self.assertFalse(editor.spectrogram_var.get(), "設定を読み直していない")

    def test_開き直しが要る設定は言う(self):
        """効かないものを黙っていると「設定したのに変わらない」になる。"""
        from bgm_tool import preferences
        from bgm_tool.ui import waveform_editor as module

        editor = self._open()
        preferences.save({"grab_pixels": 20})
        self.addCleanup(
            setattr, module.preferences_dialog, "open_preferences",
            module.preferences_dialog.open_preferences,
        )
        module.preferences_dialog.open_preferences = lambda _master: True
        editor._open_preferences()
        self.assertIn("次に開いたとき", editor.playback_note.cget("text"))

    def test_設定した値が画面の組み立てに効く(self):
        from bgm_tool import preferences

        preferences.save({"grab_pixels": 22, "undo_limit": 11, "overview_height": 120})
        editor = self._open()
        self.assertEqual(editor._grab_pixels, 22)
        self.assertEqual(editor._undo_limit, 11)
        self.assertEqual(editor._overview_height, 120)

    def test_窓を覚えない設定なら覚えない(self):
        from bgm_tool import preferences
        from bgm_tool import settings as settings_module

        preferences.save({"remember_window": False})
        settings_module.update(editor_geometry="")
        editor = self._open_with(self.addon, self.db.get_song(self.song.id))
        editor.geometry("1100x780+40+30")
        editor.update_idletasks()
        editor.destroy()
        self.assertEqual(settings_module.load()["editor_geometry"], "")

    # --- 画面の割り付け -----------------------------------------------------

    def _settle(self, editor, seconds: float = 1.0) -> None:
        """仕切りの置き直しはタイマー越しに来るので、少し回してから測る。"""
        end = time.time() + seconds
        while time.time() < end:
            editor.update()
            time.sleep(0.02)

    def test_窓が狭くても波形が潰れない(self):
        """**実際に 1px まで潰れていた。** 素の grid で縦に積んでいたころ、
        窓に入り切らないと重みの付いた行（＝波形）が真っ先に削られていた。

        仕切り（Panedwindow）にして、足りないときは
        **イコライザのほうを削る**ようにしてある。
        """
        from bgm_tool.ui import waveform_editor as module

        editor = self._open()
        for geometry in ("1280x940", "1010x740", "1180x860"):
            editor.geometry(geometry)
            self._settle(editor, 0.6)
            self.assertGreater(
                editor.edit.winfo_height(), 80,
                f"{geometry} で波形が潰れている（{editor.edit.winfo_height()}px）",
            )
            self.assertGreaterEqual(
                editor.panes.sashpos(0), module.MIN_WAVEFORM_PANE - 1, geometry
            )

    def test_横幅も窓に収まる(self):
        """1 行に並べていたころ、右端のボタンが窓からはみ出していた（実測 1,188px）。
        ペダルタブの種類が2→3に増えたぶん、しきい値も最小幅（1060）に合わせて広げてある。
        """
        editor = self._open()
        self.assertLessEqual(
            editor.winfo_reqwidth(), 1060,
            "既定の最小幅に収まらない（ボタンがはみ出す）",
        )

    def test_仕切りの位置を覚える(self):
        from bgm_tool import settings as settings_module

        editor = self._open_with(self.addon, self.db.get_song(self.song.id))
        editor.geometry("1280x940")
        self._settle(editor, 0.6)
        editor.panes.sashpos(0, 520)
        editor._remember_sash()
        self.assertEqual(settings_module.load()["editor_sash"], 520)

    # --- 「動かしたのに掛かっていない」を言う --------------------------------

    def test_使わないのままスライダーを動かしたら警告する(self):
        """報告された「アナライザーが反応しない」の正体がこれだった。

        形が「使わない」ならスライダーは音に掛からない（設計どおり）。
        小さな注記だけでは気づかれない。
        """
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        self.assertEqual(editor.eq_inactive_note.cget("text"), "")

        editor.eq_mode_var.set(eq_module.MODE_OFF)
        editor._on_eq_mode_changed()
        editor.graphic_vars[3].set(-6.0)
        editor._on_graphic_changed(3)
        self.assertIn("掛かりません", editor.eq_inactive_note.cget("text"))

        # 形を切り替えれば消える。
        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        self.assertEqual(editor.eq_inactive_note.cget("text"), "")

    def test_掛かるようにしたら音も作り直す(self):
        """警告を出すだけでなく、**掛けたときはちゃんと鳴らし直す**こと。"""
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        restarts = []
        editor._play = lambda begin, end: restarts.append((begin, end))
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._play_end = None
        editor._cursor_time = 5.0

        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        editor.graphic_vars[3].set(-6.0)
        editor._on_graphic_changed(3)
        editor._restart_playback_for_eq()

        self.assertEqual(restarts, [(5.0, None)])
        # 掛かるようになったので、再生に渡すフィルタにも出る。
        self.assertIn("equalizer=", editor._playback_filter_chain())

    # --- スペクトルアナライザーと再生用キャッシュ ---------------------------

    def _open_analyzer(self, editor):
        """アナライザーの窓を出す。**波形を潰さないよう別窓にしてある。**"""
        editor._open_analyzer_window()
        self.addCleanup(
            lambda: editor._analyzer_window and editor._analyzer_window.destroy()
        )
        self.root.update_idletasks()
        return editor._analyzer_window

    def test_アナライザーは別窓に出る(self):
        """イコライザの横へ並べたら**波形が潰れた**。縦は下段から取るしかない。"""
        editor = self._open()
        self.assertIsNone(editor._analyzer_window, "勝手に開いている")
        self.assertFalse(hasattr(editor, "analyzer"), "本体に居座っている")

        window = self._open_analyzer(editor)
        self.assertTrue(window.winfo_exists())
        self.assertIn("閉じる", editor.analyzer_button.cget("text"))

    def test_閉じると印も消える(self):
        from bgm_tool import settings as settings_module

        editor = self._open()
        editor._toggle_analyzer_window()
        self.assertTrue(settings_module.load()["analyzer_open"])
        editor._toggle_analyzer_window()
        self.assertIsNone(editor._analyzer_window)
        self.assertFalse(settings_module.load()["analyzer_open"])

    def test_止めているうちは描かない(self):
        editor = self._open()
        self._open_analyzer(editor)
        editor._playing = False
        editor._tick_analyzer()
        self.assertEqual(editor._analyzer_levels, [])
        self.assertIsNone(editor._analyzer_after_id, "止まっているのに予約している")

    def test_鳴っている音を測って棒にする(self):
        """**鳴らしているファイルそのもの**を読む。別の音を測ると絵と音が食い違う。"""
        import math
        import wave
        from array import array

        from bgm_tool import analyzer as analyzer_module

        path = self.tmp / "playing.wav"
        rate = 44100
        values = array("h")
        for i in range(rate):
            values.append(int(16000 * math.sin(2 * math.pi * 1000 * i / rate)))
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(values.tobytes())

        editor = self._open()
        self._open_analyzer(editor)
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._paused = False
        editor._play_origin = 10.0
        editor._cursor_time = 10.3
        self.assertTrue(editor._analyzer_reader.open(path))

        editor._tick_analyzer()
        levels = editor._analyzer_levels
        self.assertTrue(levels, "測れていない")
        loudest = max(range(len(levels)), key=lambda i: levels[i])
        low, high = analyzer_module.band_edges(len(levels))[loudest]
        self.assertLessEqual(low, 1000.0)
        self.assertGreaterEqual(high, 1000.0)

    def test_止めると棒を消す(self):
        editor = self._open()
        editor._analyzer_levels = [-10.0] * 31
        editor._analyzer_peaks = [-10.0] * 31
        editor._stop_playback()
        self.assertEqual(editor._analyzer_levels, [])

    def test_上がるのは即座で下がるのはゆっくり(self):
        """両方即座だと、速い曲で棒がちらついて何も読み取れない。"""
        editor = self._open()
        editor._analyzer_levels = [-60.0] * 4
        editor._analyzer_peaks = [-60.0] * 4

        editor._apply_analyzer_decay([-10.0] * 4, 0.05)
        self.assertAlmostEqual(editor._analyzer_levels[0], -10.0, msg="上がりが遅い")

        editor._apply_analyzer_decay([-60.0] * 4, 0.05)
        self.assertGreater(editor._analyzer_levels[0], -60.0, "一気に落ちている")
        self.assertGreater(editor._analyzer_peaks[0], editor._analyzer_levels[0])

    def test_測れないフレームは落とすだけ(self):
        """一時停止や窓の切り替わりで 0 に落とすと「音が消えた」という嘘になる。"""
        editor = self._open()
        editor._analyzer_levels = [-10.0] * 4
        editor._analyzer_peaks = [-10.0] * 4
        editor._apply_analyzer_decay(None, 0.05)
        self.assertLess(editor._analyzer_levels[0], -10.0)
        self.assertGreater(editor._analyzer_levels[0], -60.0)

    def test_閉じれば予約しない(self):
        editor = self._open()
        editor._playing = True
        self.addCleanup(setattr, editor, "_playing", False)
        editor._open_analyzer_window()
        editor._toggle_analyzer_window()  # 閉じる
        self.assertIsNone(editor._analyzer_after_id)

    def test_棒の値が窓へ届く(self):
        editor = self._open()
        window = self._open_analyzer(editor)
        editor._analyzer_levels = [-20.0] * 31
        editor._analyzer_peaks = [-10.0] * 31
        editor._draw_analyzer()
        self.assertEqual(len(window._levels), 31)

    def test_周波数の目盛りは棒の外に書く(self):
        """棒の上に重ねていたころは、明るい棒に暗い字が乗って読めなかった。"""
        editor = self._open()
        window = self._open_analyzer(editor)
        window.geometry("640x340")
        window.update_idletasks()
        editor._analyzer_levels = [-6.0] * 31
        editor._analyzer_peaks = [-6.0] * 31
        editor._draw_analyzer()

        height = window.canvas.winfo_height()
        from bgm_tool.ui import analyzer_window as module

        axis_top = height - module.BOTTOM_MARGIN
        labels = [
            item for item in window.canvas.find_all()
            if window.canvas.type(item) == "text"
        ]
        frequency_labels = [
            item for item in labels
            if window.canvas.itemcget(item, "text") in ("1k", "4k", "16k")
        ]
        self.assertTrue(frequency_labels, "周波数の目盛りが出ていない")
        for item in frequency_labels:
            _x, y = window.canvas.coords(item)
            self.assertGreater(y, axis_top, "棒の上に重なっている")

    def test_同じ窓は切り出し直さない(self):
        """A/B の切り替えと頭出しの繰り返しで、同じ窓を何度も切っていた。"""
        from unittest import mock

        from bgm_tool import playcache, waveform

        editor = self._open()
        editor._play_end = None
        chain = editor._playback_filter_chain()
        length = editor._window_length(0.0)
        target, cached = editor._playback_key(0.0, length, chain)
        self.assertIsNone(cached)

        # 1 回目は切り出す。
        calls = []
        with mock.patch.object(
            waveform, "extract_wav",
            lambda *a, **k: (calls.append(a), a[1].write_bytes(b"RIFF" + b"\x00" * 999))[0],
        ):
            editor._request_window(0.0, editor._play_generation, play_now=False)
            end = time.time() + 5
            while not calls and time.time() < end:
                time.sleep(0.01)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(editor._playback_key(0.0, length, chain)[1])

        # 2 回目は ffmpeg を起こさない。
        calls.clear()
        editor._request_window(0.0, editor._play_generation, play_now=False)
        time.sleep(0.15)
        self.assertEqual(calls, [], "切り出し直している")

    def test_開いた時点で頭を用意する(self):
        from unittest import mock

        from bgm_tool import waveform
        from bgm_tool.ui import waveform_editor as module

        calls = []
        with mock.patch.object(waveform, "extract_wav",
                               lambda *a, **k: calls.append(a)):
            editor = self._open()
            end = time.time() + 5
            while not calls and time.time() < end:
                time.sleep(0.01)
        if module.HAS_WINSOUND:
            self.assertTrue(calls, "開始位置の窓を先に用意していない")
        else:  # pragma: no cover - Windows 以外
            self.assertEqual(calls, [])

    # --- 先読み -------------------------------------------------------------

    def test_描く幅を控える(self):
        """幅はキャッシュの鍵。控えないと先読みが当てずっぽうの幅で描くことになる。"""
        from unittest import mock

        from bgm_tool import settings as settings_module
        from bgm_tool import waveform
        from bgm_tool.ui import waveform_editor as module

        settings_module.update(editor_overview_width=0)
        editor = self._open()
        # setUp が `_request_render` を潰しているので、ここだけ本物を呼ぶ。
        with mock.patch.object(module.WaveformEditor, "_request_render",
                               self.real_request_render):
            with mock.patch.object(waveform, "render", lambda *a, **k: None):
                editor._request_render()
        self.assertGreater(settings_module.load()["editor_overview_width"], 0)

    def test_描いている間は先読みを止める(self):
        """先読みは急がない仕事。手を動かしている人の描画に道を譲る。

        **描いている最中に止まっていること**を見る。前後で pause/resume が
        呼ばれた回数を数えるだけだと、順番が入れ替わっていても通ってしまう。
        """
        import time
        from unittest import mock

        from bgm_tool import prefetch, waveform
        from bgm_tool.ui import waveform_editor as module

        editor = self._open()
        self.addCleanup(prefetch.shutdown)
        prefetcher = prefetch.shared()
        prefetcher.resume()
        during = []

        def fake_render(*_args, **_kwargs):
            # 先読みが止まっているか（`_paused` は set = 動いてよい）。
            during.append(prefetcher._paused.is_set())
            return None

        with mock.patch.object(module.WaveformEditor, "_request_render",
                               self.real_request_render):
            with mock.patch.object(waveform, "render", fake_render):
                editor._request_render()
                end = time.monotonic() + 5.0
                while len(during) < 2 and time.monotonic() < end:
                    time.sleep(0.01)

        self.assertTrue(during, "描画が走っていない")
        self.assertFalse(any(during), "描いている最中に先読みが止まっていない")
        self.assertTrue(prefetcher._paused.is_set(), "描き終わっても止めたままになっている")

    def test_波形とイコライザが同じ画面にある(self):
        from bgm_tool import equalizer as eq_module

        # 切る作業と音を作る作業は行き来するので、タブで分けない。
        editor = self._open()
        self.assertTrue(editor.edit.winfo_exists())
        self.assertTrue(editor.spectrum.winfo_exists())
        self.assertEqual(len(editor.graphic_vars), len(eq_module.GRAPHIC_FREQUENCIES))
        self.assertEqual(editor.eq_mode_var.get(), eq_module.MODE_OFF)
        self.assertFalse(hasattr(editor, "tabs"), "タブが残っている")

    def test_再生中にEQを変えると鳴らし直す(self):
        from bgm_tool import equalizer as eq_module

        # winsound は鳴っている音にフィルタを掛け直せないので、
        # 作り直して掛け直すしかない。止めるまで反映されないと耳で詰められない。
        editor = self._open()
        restarts = []
        editor._play = lambda begin, end: restarts.append((begin, end))

        editor._playing = True
        editor._play_end = None
        editor._cursor_time = 12.0
        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        editor._restart_playback_for_eq()  # 待ちを飛ばして即実行

        self.assertEqual(restarts, [(12.0, None)], "いまの位置から鳴らし直していない")

    def test_止まっているときは鳴らし直さない(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        restarts = []
        editor._play = lambda begin, end: restarts.append((begin, end))

        editor._playing = False
        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        editor._restart_playback_for_eq()
        self.assertEqual(restarts, [], "止まっているのに鳴らし始めている")

    def test_再生は窓に区切って繋ぐ(self):
        # 5 分を丸ごと作り直すと 1.1 秒かかる。20 秒窓なら 0.13 秒で済む。
        from bgm_tool.ui import waveform_editor as module

        editor = self._open()
        editor._play_end = None
        self.assertEqual(
            editor._window_length(0.0), module.PLAY_WINDOW_SECONDS, "窓に区切っていない"
        )
        # 終わりが近ければ残りぶんだけ
        editor._play_end = 10.0
        self.assertAlmostEqual(editor._window_length(4.0), 6.0)
        # 終わりまで来たら None
        self.assertIsNone(editor._window_length(10.0))

    def test_古い窓は鳴らさない(self):
        # 作り直しの途中で条件が変わったぶんが後から鳴ると、EQ が戻って聞こえる。
        editor = self._open()
        editor._playing = True
        started = []
        editor._start_window = lambda path, begin, length: started.append(begin)

        editor._play_generation = 5
        editor._on_window_ready(4, Path("old.wav"), 0.0, 20.0, True)
        self.assertEqual(started, [], "古い窓を鳴らしている")
        editor._on_window_ready(5, Path("new.wav"), 3.0, 20.0, True)
        self.assertEqual(started, [3.0])

    def test_EQを触ると波形も描き直す(self):
        from bgm_tool import equalizer as eq_module

        # 波形は EQ を掛けた結果を出しているので、片方だけ更新すると食い違う。
        editor = self._open()
        redraws = []
        editor._schedule_render = lambda: redraws.append(1)

        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        self.assertTrue(redraws, "EQ を変えても波形を描き直していない")

    def test_スライダーを動かすとEQに反映される(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        editor.graphic_vars[1].set(-6.0)
        editor._on_graphic_changed(1)

        self.assertIn("f=62", editor._eq_filter_chain())
        self.assertIn("g=-6.00", editor._eq_filter_chain())

    def test_低域カットは使わないモードでも効く(self):
        editor = self._open()
        editor.highpass_var.set("80Hz")
        editor._on_highpass_changed()
        self.assertEqual(editor._eq_filter_chain(), "highpass=f=80")

    def test_保存したEQが開き直しても残る(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        editor.eq_mode_var.set(eq_module.MODE_GRAPHIC)
        editor._on_eq_mode_changed()
        editor.graphic_vars[8].set(-4.0)
        editor._on_graphic_changed(8)
        editor._save()

        song = self.db.get_song(self.song.id)
        self.assertTrue(song.has_equalizer())

        reopened = self._open()
        self.assertAlmostEqual(reopened.graphic_vars[8].get(), -4.0, places=2)
        self.assertEqual(reopened.eq_mode_var.get(), eq_module.MODE_GRAPHIC)

    def test_プリセットはパラメトリックのバンドを消さない(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        editor.eq = editor.eq.with_band_added(eq_module.Band(800, -4.0, 1.4))
        editor._apply_preset(eq_module.PRESETS[0][2])

        self.assertEqual(len(editor.eq.parametric), 1, "プリセットでバンドが消えた")
        self.assertEqual(editor.eq.highpass, eq_module.PRESETS[0][2].highpass)

    def test_平らに戻すのは今のモードだけ(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        editor.eq = eq_module.Equalizer(
            mode=eq_module.MODE_GRAPHIC,
            graphic=(0.0, -3.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            parametric=(eq_module.Band(800, -4.0, 1.4),),
        )
        editor._flatten_eq()
        self.assertTrue(all(abs(g) < 0.05 for g in editor.eq.graphic))
        self.assertEqual(len(editor.eq.parametric), 1, "触っていない側まで消している")

    def test_編集を解除するとEQも戻る(self):
        from bgm_tool import equalizer as eq_module

        editor = self._open()
        editor.eq = eq_module.Equalizer(mode=eq_module.MODE_GRAPHIC, highpass=120)
        editor.start_var.set("0:10.000")
        editor._apply_entries()

        editor._clear_edits()
        self.assertEqual(editor.start, 0.0)
        self.assertFalse(editor.eq.is_active(), "EQ だけ残っている")

    def test_一覧に編集済みの印と編集後の長さが出る(self):
        from bgm_tool.ui.main import MainWindow

        self.db.set_song_edit(self.song.id, 10.0, 40.0)
        window = MainWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()

        values = window.song_list.item(window.song_list.get_children()[0], "values")
        self.assertEqual(values[5], "✂")
        self.assertEqual(values[2], "0:30", "編集後の長さが出ていない")

    def test_一覧にラウドネスが出て浮いている曲に印が付く(self):
        from bgm_tool import builder
        from bgm_tool.ui.main import MainWindow

        # 3 曲以上ないと「浮いている」の判定は始まらない（2 曲だと両方が挙がるため）。
        normal = self.add_song(self.addon, self.category, "普通の曲", "normal.mp3")
        quiet = self.add_song(self.addon, self.category, "静かな曲", "quiet.mp3")
        addon = self.db.load_addon(self.addon.id)
        self.db.set_song_loudness(
            self.song.id, -16.0, builder.loudness_key(addon, self.song)
        )
        self.db.set_song_loudness(normal.id, -16.5, builder.loudness_key(addon, normal))
        self.db.set_song_loudness(quiet.id, -26.0, builder.loudness_key(addon, quiet))

        window = MainWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()

        rows = {
            window.song_list.item(iid, "values")[0]: iid
            for iid in window.song_list.get_children()
        }
        self.assertEqual(window.song_list.item(rows["戦闘曲"], "values")[6], "-16.0")
        self.assertEqual(window.song_list.item(rows["静かな曲"], "values")[6], "-26.0")
        # 中央値から離れているほうにだけ印が付く
        self.assertIn("loud_outlier", window.song_list.item(rows["静かな曲"], "tags"))
        self.assertNotIn("loud_outlier", window.song_list.item(rows["戦闘曲"], "tags"))

    def test_未測定の曲はダッシュで出る(self):
        from bgm_tool.ui.main import MainWindow

        window = MainWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()
        values = window.song_list.item(window.song_list.get_children()[0], "values")
        self.assertEqual(values[6], "－")


if __name__ == "__main__":
    unittest.main()
