# -*- coding: utf-8 -*-
"""足した画面の組み立て（絞り込み・見渡す・通し聴き・履歴・雛形）。

見るのは「組み上がるか」と「値が画面へ届くか」まで。数え方そのものは
`test_tags_and_analytics.py` が見ている。
"""

from __future__ import annotations

import unittest
from unittest import mock

from helpers import ToolTestCase, close_tk

from bgm_tool import effects, snapshots, templates_store

try:
    import tkinter as tk
except ImportError:  # pragma: no cover - tkinter 無しの環境
    tk = None


class NewWindowsTest(ToolTestCase):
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

        self.addon = self.make_addon("窓")
        self.battle = self.db.add_category(self.addon.id, "戦闘")
        self.town = self.db.add_category(self.addon.id, "街")
        self.song = self.add_song(self.addon, self.battle, "戦闘曲", "battle.mp3")
        self.quiet = self.add_song(self.addon, self.town, "静かな曲", "quiet.mp3")
        self.db.set_song_tags(self.song.id, ["戦闘", "ループ向き"])
        self.addon = self.db.load_addon(self.addon.id)

    def _close_tk(self) -> None:
        close_tk(self, "window", "root")

    def _main(self):
        from bgm_tool.ui.main import MainWindow

        self.window = MainWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.root.update_idletasks()
        return self.window

    # --- 絞り込み -----------------------------------------------------------

    def test_一覧にタグの列が出る(self):
        window = self._main()
        values = window.song_list.item(window.song_list.get_children()[0], "values")
        self.assertEqual(values[1], "戦闘 ループ向き")

    def test_名前で絞ると一致しない曲が消える(self):
        window = self._main()
        self.assertEqual(len(window.song_list.get_children()), 1)
        window.filter_var.set("見つからない名前")
        self.root.update_idletasks()
        self.assertEqual(len(window.song_list.get_children()), 0)
        # **隠していることを必ず数で伝える**（黙って空になると曲が消えたように見える）。
        self.assertIn("隠しています", window.filter_note.cget("text"))

    def test_タグでも名前でも引っかかる(self):
        window = self._main()
        window.filter_var.set("ループ向き")  # タグのほうに一致する
        self.root.update_idletasks()
        self.assertEqual(len(window.song_list.get_children()), 1)

    def test_タグの候補は多い順に並ぶ(self):
        self.db.set_song_tags(self.quiet.id, ["戦闘"])
        window = self._main()
        values = list(window.tag_filter.cget("values"))
        self.assertEqual(values[0], "（すべて）")
        self.assertEqual(values[1], "戦闘 (2)")

    def test_タグで絞れる(self):
        window = self._main()
        window.tag_filter_var.set("ループ向き (1)")
        window._reload_songs()
        self.root.update_idletasks()
        self.assertEqual(len(window.song_list.get_children()), 1)

        # 街カテゴリを選ぶと、そのタグの曲は無いので 0 件になる。
        window.category_list.selection_clear(0, "end")
        window.category_list.selection_set(1)
        window._reload_songs()
        self.assertEqual(len(window.song_list.get_children()), 0)

    def test_解除で戻る(self):
        window = self._main()
        window.filter_var.set("見つからない名前")
        window._clear_filter()
        self.root.update_idletasks()
        self.assertEqual(len(window.song_list.get_children()), 1)
        self.assertEqual(window.filter_note.cget("text"), "")

    def test_選んだ曲へまとめてタグを付けられる(self):
        window = self._main()
        window.song_list.selection_set(str(self.song.id))
        with mock.patch(
            "bgm_tool.ui.main.simpledialog.askstring", return_value="夜,静か"
        ):
            window._edit_song_tags()
        self.assertEqual(self.db.get_song(self.song.id).tags, ("夜", "静か"))

    def test_タグを付けずに閉じたら何もしない(self):
        window = self._main()
        window.song_list.selection_set(str(self.song.id))
        with mock.patch("bgm_tool.ui.main.simpledialog.askstring", return_value=None):
            window._edit_song_tags()
        self.assertEqual(self.db.get_song(self.song.id).tags, ("戦闘", "ループ向き"))

    # --- 見渡す -------------------------------------------------------------

    def test_ダッシュボードが組み上がる(self):
        from bgm_tool.ui import dashboard

        window = dashboard.DashboardWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()

        self.assertEqual(
            [window.tabs.tab(index, "text") for index in range(2)],
            ["音量の分布", "サイズの内訳"],
        )
        # 曲が 2 つあるので、サイズの内訳も 2 行出る。
        self.assertEqual(len(window.size_list.get_children()), 2)
        self.assertIn("合計", window.size_summary.cget("text"))

    def test_測っていなければ測るよう促す(self):
        from bgm_tool.ui import dashboard

        window = dashboard.DashboardWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()
        self.assertIn("0 / 2 曲", window.loudness_summary.cget("text"))
        self.assertIn("音量を測る", window.loudness_note.cget("text"))

    def test_測ってあれば中央値が出る(self):
        from bgm_tool.ui import dashboard

        self.db.set_song_loudness(self.song.id, -16.0, "key")
        self.db.set_song_loudness(self.quiet.id, -20.0, "key")
        window = dashboard.DashboardWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.addCleanup(window.destroy)
        self.root.update_idletasks()
        self.assertIn("中央値 -18.0", window.loudness_summary.cget("text"))
        self.assertIn("一番静か", window.loudness_note.cget("text"))

    def test_ダッシュボードは二重に開かない(self):
        window = self._main()
        window._open_dashboard()
        first = window._dashboard
        self.addCleanup(lambda: first.winfo_exists() and first.destroy())
        window._open_dashboard()
        self.assertIs(window._dashboard, first)

    # --- 通し聴き -----------------------------------------------------------

    def test_通し聴きの窓が組み上がる(self):
        from bgm_tool.ui import album_preview

        window = album_preview.AlbumPreviewWindow(
            self.root, self.db, self.db.load_addon(self.addon.id)
        )
        self.addCleanup(window.destroy)
        self.root.update_idletasks()
        # カテゴリを跨いで全曲が並ぶ。
        self.assertEqual(len(window.song_list.get_children()), 2)
        self.assertEqual(window.now_var.get(), "停止中")

    def test_対象はカテゴリとタグで絞れる(self):
        from bgm_tool.ui import album_preview

        window = album_preview.AlbumPreviewWindow(
            self.root, self.db, self.db.load_addon(self.addon.id)
        )
        self.addCleanup(window.destroy)
        values = list(window.scope_combo.cget("values"))
        self.assertEqual(values[0], "すべての曲")
        self.assertIn("カテゴリ: 戦闘", values)
        self.assertIn("タグ: 戦闘", values)

        window.scope_var.set("タグ: ループ向き")
        window._reload_songs()
        self.root.update_idletasks()
        self.assertEqual(len(window.song_list.get_children()), 1)

    def test_曲が無ければ鳴らそうとしない(self):
        from bgm_tool.ui import album_preview

        empty = self.make_addon("空")
        self.db.add_category(empty.id, "からっぽ")
        window = album_preview.AlbumPreviewWindow(self.root, self.db, self.db.load_addon(empty.id))
        self.addCleanup(window.destroy)
        with mock.patch.object(album_preview.messagebox, "showinfo") as shown:
            window._play_from_start()
        self.assertTrue(shown.called)

    # --- 変更履歴 -----------------------------------------------------------

    def test_履歴の窓が控えを並べ_差分を出す(self):
        from bgm_tool.ui import history_dialog

        snapshots.save(self.db.load_addon(self.addon.id), "テスト")
        # 控えたあとで音づくりを変える。その差が画面へ出るはず。
        self.db.set_song_effects(self.song.id, effects.Effects().add_node("compress", amount=40))

        # `wait_window` は本物だと閉じるまで戻らないので止める。
        with mock.patch.object(self.root, "wait_window"):
            dialog = history_dialog.open_history(
                self.root, self.db, self.db.load_addon(self.addon.id)
            )
        self.addCleanup(dialog.destroy)

        self.assertEqual(len(dialog.listing.get_children()), 1)
        self.assertEqual(dialog.listing.item("0", "values")[1], "テスト")
        text = dialog.detail.get("1.0", "end")
        self.assertIn("戦闘曲", text)
        self.assertIn("エフェクト", text)

    def test_控えが無ければそう伝える(self):
        from bgm_tool.ui import history_dialog

        with mock.patch.object(self.root, "wait_window"):
            dialog = history_dialog.open_history(
                self.root, self.db, self.db.load_addon(self.addon.id)
            )
        self.addCleanup(dialog.destroy)
        self.assertEqual(len(dialog.listing.get_children()), 0)
        self.assertIn("控えがまだありません", dialog.detail.get("1.0", "end"))

    def test_控えを取ってから変えると差分が出る(self):
        addon = self.db.load_addon(self.addon.id)
        snapshots.save(addon, "前")
        self.db.set_song_effects(self.song.id, effects.Effects().add_node("compress", amount=40))
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertFalse(diff.is_empty)
        self.assertEqual(diff.changed[0].name, "戦闘曲")

    # --- 雛形 ---------------------------------------------------------------

    def test_雛形の窓が組み上がる(self):
        from bgm_tool.ui import template_dialog

        templates_store.save(
            templates_store.from_addon(self.db.load_addon(self.addon.id), "うちの構成")
        )
        with mock.patch.object(self.root, "wait_window"):
            applied = template_dialog.open_templates(
                self.root, self.db, self.db.load_addon(self.addon.id)
            )
        # 何も押していないので適用はされていない。
        self.assertFalse(applied)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
