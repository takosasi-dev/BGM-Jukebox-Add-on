# -*- coding: utf-8 -*-
"""音源エディタに足した道具（エフェクト・曲選び・コピペ・書き出し）。

画面の組み立てと値の受け渡しだけを見る。ffmpeg は呼ばせない
（掛かるフィルタが正しいかは `test_effects.py` が実物で見ている）。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from helpers import ToolTestCase, close_tk

from bgm_tool import audio, effects, equalizer, settings as settings_module

try:
    import tkinter as tk
except ImportError:  # pragma: no cover - tkinter 無しの環境
    tk = None


class EditorToolsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        if tk is None:
            self.skipTest("tkinter が利用できません")
        try:
            self.root = tk.Tk()
        except tk.TclError as err:  # pragma: no cover - 画面が無い環境
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        self.addCleanup(self._close_tk)

        from bgm_tool.ui import waveform_editor as module

        self.module = module
        patcher = mock.patch.object(module.WaveformEditor, "_request_render", lambda _self: None)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.addon = self.make_addon("道具")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.other_category = self.db.add_category(self.addon.id, "街")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        self.second = self.add_song(self.addon, self.category, "探索曲", "explore.mp3")
        self.third = self.add_song(self.addon, self.other_category, "村", "town.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def _close_tk(self) -> None:
        close_tk(self, "editor", "root")

    def _open(self, song=None):
        song = song or self.db.get_song(self.song.id)
        self.editor = self.module.WaveformEditor(
            self.root, self.db, self.db.load_addon(self.addon.id), song
        )
        self.root.update_idletasks()
        return self.editor

    # --- エフェクト ---------------------------------------------------------

    def test_エフェクトのタブがある(self):
        editor = self._open()
        self.assertEqual(
            [editor.sound_tabs.tab(index, "text") for index in range(2)],
            ["イコライザ", "エフェクト"],
        )

    def test_掛かっていればタブに印が付く(self):
        editor = self._open()
        self.assertEqual(editor.sound_tabs.tab(1, "text"), "エフェクト")
        editor.fx = effects.Effects(speed=1.5)
        editor._refresh_effects_tab_title()
        # 閉じたタブの中で音が変わっていると気づけないので、名前で分かるようにする。
        self.assertEqual(editor.sound_tabs.tab(1, "text"), "エフェクト ●")

    def test_つまみを動かすと値が入る(self):
        editor = self._open()
        editor.fx_vars["speed"][0].set(1.5)
        editor._on_fx_slider("speed")
        self.assertAlmostEqual(editor.fx.speed, 1.5)
        self.assertIn("速さ", editor.fx_summary.cget("text"))

    def test_書き戻しでつまみが暴れない(self):
        # DoubleVar を set すると Scale の command が呼ばれる。素直に処理すると
        # 「書き戻す → 呼ばれる → 書き戻す」で回り続ける。
        editor = self._open()
        editor.fx = effects.Effects(speed=1.5, pitch=4)
        editor._pull_effects_into_widgets()
        self.assertAlmostEqual(editor.fx.speed, 1.5)
        self.assertAlmostEqual(editor.fx_vars["speed"][0].get(), 1.5)
        self.assertEqual(editor.fx_vars["pitch"][3].cget("text"), "4.0半音")

    def test_ペダルタブがある(self):
        editor = self._open()
        self.assertEqual(editor.sound_tabs.tab(2, "text"), "ペダル")

    def test_ペダルだけ掛けるとペダルタブだけに印がつく(self):
        editor = self._open()
        editor.fx = effects.Effects().add_node("distortion", amount=40)
        editor._refresh_effects_tab_title()
        self.assertEqual(editor.sound_tabs.tab(1, "text"), "エフェクト")  # 速さ・高さは無関係
        self.assertEqual(editor.sound_tabs.tab(2, "text"), "ペダル ●")

    def _select_pedal_node(self, editor, kind: str, **params):
        """ボードに箱を1個足して選ぶ（プロパティ編集の準備）。"""
        editor.fx = editor.fx.add_node(kind, **params)
        editor.routing_canvas.set_chain(editor.fx.effective_board())
        node_id = editor.fx.effective_board()[-1][-1].id
        editor.routing_canvas._set_selection(node_id)
        editor._render_pedal_properties()
        return node_id

    def test_ペダルのつまみを動かすと値が入る(self):
        editor = self._open()
        self._select_pedal_node(editor, "distortion", amount=0)
        editor._pedal_prop_vars["amount"][0].set(40.0)
        editor._on_pedal_slider("amount")
        node = editor._find_selected_pedal_node()
        self.assertAlmostEqual(node.params["amount"], 40.0)
        self.assertIn("歪み", editor.fx_summary.cget("text"))

    def test_ペダルの種類を切り替えられる(self):
        editor = self._open()
        self._select_pedal_node(editor, "chorus", amount=30, variant=effects.CHORUS_LIGHT)
        editor._on_pedal_param_changed("variant", effects.CHORUS_DEEP)
        node = editor._find_selected_pedal_node()
        self.assertEqual(node.params["variant"], effects.CHORUS_DEEP)
        self.assertAlmostEqual(node.params["amount"], 30.0)  # 種類を変えても量は保たれる

    def test_ペダルを無効にすると鳴らないが選択は保たれる(self):
        editor = self._open()
        node_id = self._select_pedal_node(editor, "compress", amount=50)
        editor._pedal_enabled_var.set(False)
        editor._on_pedal_enabled_toggle()
        node = editor._find_selected_pedal_node()
        self.assertFalse(node.enabled)
        self.assertFalse(editor.fx.has_pedal_effects())
        self.assertEqual(editor.routing_canvas.get_selected_id(), node_id)

    def test_ボードから外すとプロパティ欄が空に戻る(self):
        editor = self._open()
        self._select_pedal_node(editor, "compress", amount=50)
        editor._remove_selected_pedal()
        self.assertIsNone(editor.routing_canvas.get_selected_id())
        self.assertEqual(editor.fx.effective_board(), ())

    def test_繋ぎ替えタブがある(self):
        editor = self._open()
        self.assertEqual(editor.sound_tabs.tab(3, "text"), "繋ぎ替え")

    def test_ボード上の箱をクリックすると選ばれてタブに印が付く(self):
        editor = self._open()
        # クリックでの選択はボード上の箱にしか効かない（パレットの箱はドラッグ
        # して挿すもので、クリックは何もしない）。
        editor.fx = editor.fx.add_node("compress", amount=50)
        editor._pull_effects_into_widgets()
        node_id = editor.fx.effective_board()[0][0].id
        x1, y1, _x2, _y2 = editor.routing_canvas._boxes[("board", node_id)]
        editor.routing_canvas._on_press(mock.Mock(x=x1 + 5, y=y1 + 5), ("board", node_id))
        editor.routing_canvas._on_release(mock.Mock(x=x1 + 5, y=y1 + 5))
        self.assertEqual(editor.routing_canvas.get_selected_id(), node_id)
        self.assertIsNotNone(editor.fx.board)
        self.assertEqual(editor.sound_tabs.tab(3, "text"), "繋ぎ替え ●")

    def test_既定へ戻すボタンで板がNoneに戻る(self):
        editor = self._open()
        board = ((effects.replace(effects.new_node("compress"), enabled=False),) + tuple(
            effects.new_node(k) for k in effects.BOARD_KINDS if k != "compress"
        ),)
        editor.fx = effects.Effects(board=board)
        editor._pull_effects_into_widgets()
        editor._reset_routing()
        self.assertIsNone(editor.fx.board)
        self.assertEqual(editor.routing_canvas.get_chain(), effects.DEFAULT_CHAIN)

    def test_保存したエフェクトが開き直しても残る(self):
        editor = self._open()
        editor.fx = effects.Effects().add_node("reverb", variant=effects.REVERB_HALL, amount=30)
        editor._save(close=False)
        saved_kinds = {
            n.kind for branch in self.db.get_song(self.song.id).effects.effective_board() for n in branch
        }
        self.assertIn("reverb", saved_kinds)
        editor.destroy()
        reopened = self._open()
        reverb_node = next(
            n for branch in reopened.fx.effective_board() for n in branch if n.kind == "reverb"
        )
        self.assertAlmostEqual(reverb_node.params["amount"], 30.0)

    def test_編集を解除するとエフェクトも外れる(self):
        editor = self._open()
        editor.fx = effects.Effects().add_node("compress", amount=80)
        editor._clear_edits()
        self.assertFalse(editor.fx.is_active())

    def test_元に戻すでエフェクトも戻る(self):
        editor = self._open()
        editor._apply_effects_preset(effects.PRESETS[0][2])
        self.assertTrue(editor.fx.is_active())
        editor._undo()
        self.assertFalse(editor.fx.is_active())

    def test_速さを変えると長さの表示も変わる(self):
        editor = self._open()
        before = editor.length_var.get()
        editor.fx = effects.Effects(speed=2.0)
        editor._update_length_label()
        self.assertNotEqual(before, editor.length_var.get())
        self.assertIn("速さ×2.00", editor.length_var.get())

    def test_描画には時間軸のフィルタを入れない(self):
        # 波形の横軸は「元の曲の何秒目か」。速さを掛けて描かせると絵だけが縮み、
        # 掴んだ位置と切れる位置がずれる。
        editor = self._open()
        editor.fx = effects.Effects(speed=1.5).add_node("compress", amount=50)
        chain = editor._analysis_filter_chain()
        self.assertNotIn("atempo", chain)
        self.assertIn("acompressor", chain)

    def test_再生には時間軸のフィルタも入れる(self):
        editor = self._open()
        editor.fx = effects.Effects(speed=1.5)
        editor.packed_sound_var.set(False)
        self.assertIn("atempo", editor._playback_filter_chain())
        editor.packed_sound_var.set(True)
        self.assertIn("atempo", editor._playback_filter_chain())

    def test_速さを変えたら再生位置の倍率も変わる(self):
        editor = self._open()
        self.assertAlmostEqual(editor._time_scale(), 1.0)
        editor.fx = effects.Effects(speed=2.0)
        # ファイルの 1 秒に元の 2 秒ぶんが入っている。
        self.assertAlmostEqual(editor._time_scale(), 2.0)

    # --- 曲を選ぶ -----------------------------------------------------------

    def test_曲の一覧はカテゴリを跨いで並ぶ(self):
        editor = self._open()
        labels = list(editor.song_combo.cget("values"))
        self.assertEqual(len(labels), 3)
        self.assertTrue(labels[0].startswith("BGM / 戦闘曲"))
        self.assertTrue(labels[2].startswith("街 / 村"))
        self.assertEqual(editor.song_choice_var.get(), labels[0])

    def test_編集してある曲には印が付く(self):
        self.db.set_song_effects(self.second.id, effects.Effects().add_node("compress", amount=40))
        editor = self._open()
        labels = list(editor.song_combo.cget("values"))
        self.assertTrue(labels[1].endswith("●"), labels[1])
        self.assertFalse(labels[0].endswith("●"))

    def test_選ぶと保存してその曲へ移る(self):
        editor = self._open()
        editor.start_var.set("0:05.000")
        editor._apply_entries()
        editor.song_choice_var.set(list(editor.song_combo.cget("values"))[2])
        editor._on_song_selected()
        # 移る前に保存する（選び直した拍子に編集が消えない）。
        self.assertAlmostEqual(self.db.get_song(self.song.id).edit_start, 5.0)
        self.assertEqual(editor.navigate_to, self.third.id)

    def test_同じ曲を選んでも何も起きない(self):
        editor = self._open()
        editor._on_song_selected()
        self.assertIsNone(editor.navigate_to)

    # --- コピーと貼り付け ---------------------------------------------------

    def test_コピーした音づくりを別の曲へ貼れる(self):
        editor = self._open()
        editor.eq = equalizer.Equalizer(highpass=80)
        editor.fx = effects.Effects().add_node("reverb", variant=effects.REVERB_ROOM, amount=35)
        editor.volume_var.set(0.3)
        editor._copy_settings()
        editor.destroy()

        editor = self._open(self.db.get_song(self.second.id))
        editor._paste_settings()
        self.assertEqual(editor.eq.highpass, 80)
        reverb_kinds = {
            n.params.get("variant") for branch in editor.fx.effective_board()
            for n in branch if n.kind == "reverb"
        }
        self.assertIn(effects.REVERB_ROOM, reverb_kinds)
        self.assertAlmostEqual(editor.volume_var.get(), 0.3)

    def test_貼り付けは区間を持ち込まない(self):
        editor = self._open()
        # **数値欄から入れる。** `_copy_settings` は控える前に数値欄を読み直すので、
        # 属性へ直に入れても控えられるのは欄のほうの値になる。
        editor.start_var.set("0:20.000")
        editor.end_var.set("1:00.000")
        editor._apply_entries()
        editor._copy_settings()
        editor.destroy()

        # 元ファイルが違うので、区間は訊かずに落とす。
        editor = self._open(self.db.get_song(self.second.id))
        editor._paste_settings()
        self.assertAlmostEqual(editor.start, 0.0)

    def test_元ファイルが同じときだけ区間も訊く(self):
        editor = self._open()
        editor.start_var.set("0:20.000")
        editor.end_var.set("1:00.000")
        editor._apply_entries()
        editor._copy_settings()
        editor.destroy()

        with mock.patch.object(self.module.messagebox, "askyesno", return_value=True) as asked:
            editor = self._open()
            editor._paste_settings()
        self.assertTrue(asked.called)
        self.assertAlmostEqual(editor.start, 20.0)
        self.assertAlmostEqual(editor.end, 60.0)

    def test_貼り付けたフェードは貼り先に収まる(self):
        editor = self._open()
        editor.fade_in = 60.0
        editor.fade_out = 40.0
        editor._copy_settings()
        editor.destroy()

        editor = self._open(self.db.get_song(self.second.id))
        editor.start = 0.0
        editor.end = 20.0
        editor._paste_settings()
        self.assertLessEqual(editor.fade_in + editor.fade_out, 20.0 + 1e-6)

    def test_コピーはアプリを閉じても残る(self):
        editor = self._open()
        editor.fx = effects.Effects().add_node("compress", amount=50)
        editor._copy_settings()
        clip = settings_module.load().get("edit_clipboard")
        self.assertEqual(clip["song"], "戦闘曲")
        self.assertIn("compress", clip["fx"])

    def test_コピーしていなければ貼り付けは押せない(self):
        settings_module.update(edit_clipboard={})
        editor = self._open()
        self.assertIn("disabled", editor.paste_button.state())

    # --- 複製 ---------------------------------------------------------------

    def test_複製すると複製したほうを開き直す(self):
        editor = self._open()
        with mock.patch.object(
            self.module.simpledialog, "askstring", return_value="短い版"
        ):
            editor._duplicate_song()
        created = [
            song
            for category in self.db.load_addon(self.addon.id).categories
            for song in category.songs
            if song.display_name == "短い版"
        ]
        self.assertEqual(len(created), 1)
        self.assertEqual(editor.navigate_to, created[0].id)

    def test_名前を決めなければ複製しない(self):
        editor = self._open()
        with mock.patch.object(self.module.simpledialog, "askstring", return_value=None):
            editor._duplicate_song()
        self.assertIsNone(editor.navigate_to)

    # --- 書き出し -----------------------------------------------------------

    def test_書き出しは画面の編集内容をそのまま渡す(self):
        editor = self._open()
        # 書き出しも数値欄を読み直してから作るので、欄から入れる。
        editor.start_var.set("0:10.000")
        editor.end_var.set("0:40.000")
        editor.fade_in_var.set("1.5")
        editor._apply_entries()
        editor.fx = effects.Effects(speed=1.25)
        editor.eq = equalizer.Equalizer(highpass=80)
        editor.volume_var.set(0.7)

        target = self.tmp / "書き出し.ogg"
        calls = []
        with mock.patch.object(
            self.module.filedialog, "asksaveasfilename", return_value=str(target)
        ), mock.patch.object(
            audio, "export_audio", lambda *args: calls.append(args)
        ):
            editor._export_song()
            # ワーカースレッドの中で呼ぶので、終わるまで待つ。
            for _ in range(200):
                if calls:
                    break
                import time

                time.sleep(0.01)

        self.assertEqual(len(calls), 1, "書き出しが呼ばれていない")
        _source, destination, options = calls[0]
        self.assertEqual(Path(destination), target)
        self.assertAlmostEqual(options.start, 10.0)
        self.assertAlmostEqual(options.end, 40.0)
        self.assertAlmostEqual(options.fade_in, 1.5)
        self.assertAlmostEqual(options.volume, 0.7)
        self.assertEqual(options.equalizer.highpass, 80)
        self.assertAlmostEqual(options.effects.speed, 1.25)
        # 区間を自分で決めてあるので、全体の無音カットは掛けない。
        self.assertFalse(options.trim_silence)

    def test_知らない拡張子は書き出さない(self):
        editor = self._open()
        with mock.patch.object(
            self.module.filedialog, "asksaveasfilename", return_value=str(self.tmp / "a.mp4")
        ), mock.patch.object(self.module.messagebox, "showerror") as shown, mock.patch.object(
            audio, "export_audio"
        ) as export:
            editor._export_song()
        self.assertTrue(shown.called)
        self.assertFalse(export.called)

    def test_選ばなければ何もしない(self):
        editor = self._open()
        with mock.patch.object(
            self.module.filedialog, "asksaveasfilename", return_value=""
        ), mock.patch.object(audio, "export_audio") as export:
            editor._export_song()
        self.assertFalse(export.called)

    def test_書き出し先は次も覚えている(self):
        editor = self._open()
        target = self.tmp / "出力" / "曲.wav"
        target.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(
            self.module.filedialog, "asksaveasfilename", return_value=str(target)
        ), mock.patch.object(audio, "export_audio"):
            editor._export_song()
        state = settings_module.load()
        self.assertEqual(Path(state["export_dir"]), target.parent)
        self.assertEqual(state["export_format"], ".wav")

    # --- 窓の位置（マルチモニタ） -------------------------------------------

    def test_副モニタに置いた窓は主モニタへ戻さない(self):
        """**これが直したかった挙動。**

        「次の曲へ」は窓を作り直すので、開くたびに覚えた位置へ戻している。
        その判定を主モニタの大きさで行っていたため、副モニタへ持っていった窓が
        毎回主モニタへ引き戻されていた。
        """
        from bgm_tool.ui import screens

        settings_module.update(editor_geometry="1280x940+2400+120", editor_zoomed=False)
        with mock.patch.object(
            screens, "_windows_bounds", lambda: (-1280, 0, 5120, 1080)
        ):
            editor = self._open()
            self.root.update_idletasks()
            self.assertTrue(editor._is_on_screen())
        self.assertIn("+2400+120", editor.geometry())

    def test_どのモニタにも無い位置なら既定へ戻す(self):
        from bgm_tool.ui import screens

        settings_module.update(editor_geometry="1280x940+9000+120", editor_zoomed=False)
        with mock.patch.object(
            screens, "_windows_bounds", lambda: (-1280, 0, 5120, 1080)
        ):
            editor = self._open()
            self.root.update_idletasks()
            self.assertNotIn("+9000+", editor.geometry())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
