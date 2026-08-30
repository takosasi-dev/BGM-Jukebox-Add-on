# -*- coding: utf-8 -*-
"""繋ぎ替え（ペダルボード式）の Canvas。画面の組み立てとドラッグ・クリックの
判定だけを見る。ffmpeg は呼ばせない（掛かるフィルタの正しさは
`test_effects.py` の BoardTest / EffectsThroughFfmpegTest が見ている）。

**パレットは挿しても減らない。** 同じ種類を何個でもドラッグして重ねがけ
できる。ボード上の箱は id で区別する（`("board", node_id)`）。クリックは
選ぶだけ（`on_select` が呼ばれる）— バイパスはプロパティ側のチェックボックス
に移った（`waveform_editor` 側のテストが見る）。
"""

from __future__ import annotations

import types
import unittest

from helpers import ToolTestCase, close_tk

from bgm_tool import effects

try:
    import tkinter as tk
except ImportError:  # pragma: no cover - tkinter 無しの環境
    tk = None


def _ev(x: int, y: int):
    return types.SimpleNamespace(x=x, y=y)


#: テスト用の「ボードに全部乗った」状態。並べ替えのテストで使う。
def _full_chain():
    return (tuple(effects.new_node(k) for k in effects.BOARD_KINDS),)


class PedalboardCanvasTest(ToolTestCase):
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

        from bgm_tool.ui import pedalboard_canvas as module

        self.module = module
        self.changes = []
        self.selections = []
        self.canvas = module.PedalboardCanvas(
            self.root, chain=effects.DEFAULT_CHAIN,
            on_change=lambda: self.changes.append(1),
            on_select=lambda node_id: self.selections.append(node_id),
        )
        self.root.update_idletasks()

    def _close_tk(self) -> None:
        close_tk(self, "canvas", "root")

    def _palette_box(self, kind: str):
        return self.canvas._boxes[("palette", kind)]

    def _board_box(self, node_id: str):
        return self.canvas._boxes[("board", node_id)]

    def _drop_from_palette(self, kind: str, target_x: int, target_y: int) -> None:
        x1, y1, _x2, _y2 = self._palette_box(kind)
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("palette", kind))
        self.canvas._on_motion(_ev(target_x, target_y))
        self.canvas._on_release(_ev(target_x, target_y))

    def test_既定の板は空(self):
        self.assertEqual(self.canvas.get_chain(), ())
        self.assertEqual(self.canvas.get_chain(), effects.DEFAULT_CHAIN)

    def test_既定では全種類がパレットにある(self):
        self.assertEqual(set(self.canvas._palette_kinds()), set(effects.BOARD_KINDS))
        for kind in effects.BOARD_KINDS:
            self.assertIn(("palette", kind), self.canvas._boxes)

    def test_パレットからボードへドラッグすると挿さる(self):
        board_y = self.canvas._board_top() + 5
        self._drop_from_palette("compress", 20, board_y)

        chain = self.canvas.get_chain()
        kinds = [n.kind for branch in chain for n in branch]
        self.assertEqual(kinds, ["compress"])
        self.assertEqual(self.changes, [1])

    def test_パレットは挿しても減らない(self):
        board_y = self.canvas._board_top() + 5
        self._drop_from_palette("compress", 20, board_y)
        self.assertIn("compress", self.canvas._palette_kinds())
        self.assertEqual(set(self.canvas._palette_kinds()), set(effects.BOARD_KINDS))

    def test_同じ種類を2回ドラッグすると重ねがけできる(self):
        board_y = self.canvas._board_top() + 5
        self._drop_from_palette("distortion", 20, board_y)
        self._drop_from_palette("distortion", 20 + 140, board_y)

        chain = self.canvas.get_chain()
        kinds = [n.kind for branch in chain for n in branch]
        self.assertEqual(kinds, ["distortion", "distortion"])
        ids = [n.id for branch in chain for n in branch]
        self.assertEqual(len(set(ids)), 2, "id は別々のはず")

    def test_パレットの箱をクリックしても何も起きない(self):
        x1, y1, _x2, _y2 = self._palette_box("compress")
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("palette", "compress"))
        self.canvas._on_release(_ev(x1 + 5, y1 + 5))  # 動かさずに離す＝クリック
        self.assertEqual(self.canvas.get_chain(), ())
        self.assertEqual(self.changes, [], "パレットのクリックは板を変えない")
        self.assertEqual(self.selections, [], "パレットのクリックは選ばない")

    def test_ボードからパレットへ戻すと外れる(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "compress")
        x1, y1, _x2, _y2 = self._board_box(node_id)
        # パレットの高さまで引き上げる。
        palette_y = self.module.MARGIN + 5
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", node_id))
        self.canvas._on_motion(_ev(x1 + 5, palette_y))
        self.canvas._on_release(_ev(x1 + 5, palette_y))

        kinds = {n.kind for branch in self.canvas.get_chain() for n in branch}
        self.assertNotIn("compress", kinds)

    def test_ボードから外すと選択も解除される(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "compress")
        self.canvas._set_selection(node_id)
        x1, y1, _x2, _y2 = self._board_box(node_id)
        palette_y = self.module.MARGIN + 5
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", node_id))
        self.canvas._on_motion(_ev(x1 + 5, palette_y))
        self.canvas._on_release(_ev(x1 + 5, palette_y))
        self.assertIsNone(self.canvas.get_selected_id())

    def test_ボードの箱をクリックすると選ばれる(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "compress")
        x1, y1, _x2, _y2 = self._board_box(node_id)
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", node_id))
        self.canvas._on_release(_ev(x1 + 5, y1 + 5))  # 動かさずに離す＝クリック

        self.assertEqual(self.canvas.get_selected_id(), node_id)
        self.assertEqual(self.selections, [node_id])
        self.assertEqual(self.changes, [], "選ぶだけでは on_change は呼ばれない")

    def test_もう一度別の箱をクリックすると選び直す(self):
        self.canvas.set_chain(_full_chain())
        chain = self.canvas.get_chain()
        compress_id = next(n.id for branch in chain for n in branch if n.kind == "compress")
        reverb_id = next(n.id for branch in chain for n in branch if n.kind == "reverb")
        self.canvas._set_selection(compress_id)
        x1, y1, _x2, _y2 = self._board_box(reverb_id)
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", reverb_id))
        self.canvas._on_release(_ev(x1 + 5, y1 + 5))
        self.assertEqual(self.canvas.get_selected_id(), reverb_id)

    def test_わずかな移動はクリック扱いになる(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "reverb")
        x1, y1, _x2, _y2 = self._board_box(node_id)
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", node_id))
        self.canvas._on_motion(_ev(x1 + 6, y1 + 5))  # しきい値未満
        self.canvas._on_release(_ev(x1 + 6, y1 + 5))
        self.assertEqual(self.canvas.get_selected_id(), node_id, "しきい値未満の移動はクリック＝選択のはず")

    def test_ドラッグで先頭へ並べ替えられる(self):
        self.canvas.set_chain(_full_chain())
        chain = self.canvas.get_chain()
        first_id = chain[0][0].id
        tremolo_id = next(n.id for branch in chain for n in branch if n.kind == "tremolo")
        fx1, fy1, _fx2, _fy2 = self._board_box(first_id)
        tx1, ty1, _tx2, _ty2 = self._board_box(tremolo_id)
        self.canvas._on_press(_ev(tx1 + 5, ty1 + 5), ("board", tremolo_id))
        self.canvas._on_motion(_ev(fx1 - 20, fy1 + 5))  # 先頭の箱より左まで動かす
        self.canvas._on_release(_ev(fx1 - 20, fy1 + 5))

        new_chain = self.canvas.get_chain()
        self.assertEqual(len(new_chain), 1, "同じ段の中の移動なので枝は増えない")
        kinds = [n.kind for n in new_chain[0]]
        self.assertEqual(kinds[0], "tremolo")
        self.assertEqual(set(kinds), set(effects.BOARD_KINDS), "種類が欠けたり増えたりしていない")

    def test_下へドラッグすると並列の段が増える(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "reverb")
        x1, y1, _x2, _y2 = self._board_box(node_id)
        self.canvas._on_press(_ev(x1 + 5, y1 + 5), ("board", node_id))
        self.canvas._on_motion(_ev(x1 + 5, y1 + 200))  # 既存の段よりずっと下
        self.canvas._on_release(_ev(x1 + 5, y1 + 200))

        chain = self.canvas.get_chain()
        self.assertGreater(len(chain), 1, "新しい段（並列）ができているはず")
        all_kinds = [n.kind for branch in chain for n in branch]
        self.assertEqual(set(all_kinds), set(effects.BOARD_KINDS))
        self.assertEqual(len(all_kinds), len(effects.BOARD_KINDS), "重複していない")

    def test_setchainで外から板を入れ替えられる(self):
        disabled_reverb = effects.replace(effects.new_node("reverb"), enabled=False)
        custom = ((disabled_reverb,),) + tuple(
            (effects.new_node(k),) for k in effects.BOARD_KINDS if k != "reverb"
        )
        self.canvas.set_chain(custom)
        self.assertEqual(self.canvas.get_chain(), custom)
        # パレットは常に全種類（挿しても減らない）。
        self.assertEqual(set(self.canvas._palette_kinds()), set(effects.BOARD_KINDS))

    def test_setchainで選ばれていたidが消えれば選択も外れる(self):
        self.canvas.set_chain(_full_chain())
        node_id = next(n.id for branch in self.canvas.get_chain() for n in branch if n.kind == "compress")
        self.canvas._set_selection(node_id)
        self.canvas.set_chain(effects.DEFAULT_CHAIN)
        self.assertIsNone(self.canvas.get_selected_id())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
