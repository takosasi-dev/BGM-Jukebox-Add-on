# -*- coding: utf-8 -*-
"""エフェクトの繋ぎ替え（ペダルボード式）を描く Canvas。

`effects.py` の板（`Chain` = 並列の段 × 直列の並び、中身は `Node`）を、
上段の**パレット**（挿せる種類の一覧）と下段の**ボード**（挿してある箱）の
2段で描く。**パレットは「買える種類のカタログ」で、挿しても減らない**
— 同じ種類を何個でもドラッグして重ねがけできる（実機のペダルボードで
同じペダルを2台繋ぐのと同じ）。ボードの箱はさらにドラッグで並べ替え・
別の段（並列）へ移動でき、**クリックで選ぶと `on_select` が呼ばれる**
（呼び出し側がその箱のプロパティ編集欄を開く）。パレットの高さまで
ドラッグで戻せば板から外れる。

**値（量・種類・つまみ）はここでは持たない。** 箱は `Node` そのもの
（`effects.py` が正規化・既定値を管理）を保持するだけで、ここが決めるのは
「挿してあるか」「順番」「直列か並列か」「どれが選ばれているか」だけ。

掴んだ位置との差を保ったまま追従させる（`waveform_editor` のハンドルや
再生バーで踏んだ「掴んだ瞬間にクリック位置へワープする」問題と同じ罠）。
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Dict, List, Optional, Tuple

from .. import effects as effects_module

#: 箱の見た目。
BOX_W = 108
BOX_H = 40
GAP_X = 24
GAP_Y = 22
MARGIN = 16
#: パレットとボードの間の余白（見出しの文字ぶん）。
SECTION_GAP = 34

BACKGROUND_COLOR = "#101418"
ENABLED_FILL = "#1e3a5f"
ENABLED_OUTLINE = "#4aa3ff"
ENABLED_TEXT = "#e5e7eb"
DISABLED_FILL = "#1a1f26"
DISABLED_OUTLINE = "#374151"
DISABLED_TEXT = "#64748b"
#: 選ばれている箱の強調輪郭（プロパティを編集中と分かるように）。
SELECTED_OUTLINE = "#facc15"
#: パレット（未接続）の見た目。ボード上の箱と一目で区別できるよう、
#: 塗りを持たない輪郭だけの箱にしてある。
PALETTE_OUTLINE = "#4b5563"
PALETTE_TEXT = "#9ca3af"
LINE_COLOR = "#475569"
LABEL_COLOR = "#6b7280"

#: 表示名は `effects.py` の一箇所にまとめてある（ここで別に持つと
#: 種類を増やしたときに更新漏れが起きるため）。
KIND_LABELS: Dict[str, str] = effects_module.BOARD_KIND_LABELS

#: ドラッグと見なす最小の移動量（px）。これ未満ならクリック＝選択。
_DRAG_THRESHOLD = 4

#: 箱を指す鍵。パレットは種類だけ、ボードは実体の id で区別する。
_BoxKey = Tuple[str, str]  # ("palette", kind) | ("board", node_id)


class PedalboardCanvas(tk.Canvas):
    """`effects.Chain` を編集する Canvas。

    `get_chain()` / `set_chain()` で `effects.py` の型とやり取りする。
    並べ替え・挿抜が起きるたびに `on_change` を呼ぶ（呼び出し側が
    `Effects.board` へ書き戻す）。クリックで箱を選ぶと `on_select(node_id)`
    が呼ばれる（`None` は選択解除）。
    """

    def __init__(
        self, parent, chain: effects_module.Chain, on_change: Callable[[], None],
        on_select: Optional[Callable[[Optional[str]], None]] = None, **kwargs,
    ):
        kwargs.setdefault("background", BACKGROUND_COLOR)
        kwargs.setdefault("highlightthickness", 1)
        kwargs.setdefault("highlightbackground", "#2a3138")
        super().__init__(parent, **kwargs)
        self._on_change = on_change
        self._on_select = on_select
        # 内部表現: ボードに挿してある段(並列)ごとの id の並びと、id → 実体。
        self._lanes: List[List[str]] = []
        self._nodes: Dict[str, effects_module.Node] = {}
        self._selected_id: Optional[str] = None
        self._boxes: Dict[_BoxKey, tuple] = {}
        self._drag_key: Optional[_BoxKey] = None
        self._drag_offset = (0, 0)
        self._drag_start = (0, 0)
        self._drag_moved = False

        self.set_chain(chain)
        self.bind("<Configure>", lambda _e: self._draw())

    # --- 外部とのやり取り ----------------------------------------------------

    def set_chain(self, chain: effects_module.Chain) -> None:
        """`Effects.board`（無ければ `effective_board()`）から画面を作る。"""
        self._lanes = [[node.id for node in branch] for branch in chain]
        self._nodes = {node.id: node for branch in chain for node in branch}
        if self._selected_id not in self._nodes:
            self._set_selection(None, notify=False)
        self._draw()

    def get_chain(self) -> effects_module.Chain:
        return tuple(
            tuple(self._nodes[node_id] for node_id in lane if node_id in self._nodes)
            for lane in self._lanes
            if lane
        )

    def get_selected_id(self) -> Optional[str]:
        return self._selected_id

    def clear_selection(self) -> None:
        self._set_selection(None)

    def _set_selection(self, node_id: Optional[str], notify: bool = True) -> None:
        if node_id == self._selected_id:
            return
        self._selected_id = node_id
        if notify and self._on_select is not None:
            self._on_select(node_id)

    def _palette_kinds(self) -> List[str]:
        return list(effects_module.BOARD_KINDS)

    def _palette_columns(self) -> int:
        """パレットが1行に並べられる箱の数。"""
        width = self.winfo_width()
        if width <= 1:
            width = self.winfo_reqwidth()
        return max(1, (width - MARGIN) // (BOX_W + GAP_X))

    def _palette_rows(self) -> int:
        count = len(self._palette_kinds())
        if count == 0:
            return 1
        columns = self._palette_columns()
        return -(-count // columns)  # 切り上げ

    def _board_top(self) -> int:
        rows = self._palette_rows()
        return MARGIN + rows * BOX_H + (rows - 1) * GAP_Y + SECTION_GAP

    # --- 描画 -----------------------------------------------------------------

    def _draw(self) -> None:
        self.delete("all")
        self._boxes = {}

        # --- パレット（挿せる種類のカタログ。挿しても減らない）。 ---
        self.create_text(
            MARGIN, MARGIN - 10, text="パレット（ドラッグしてボードへ挿す・重ねがけ可）",
            fill=LABEL_COLOR, anchor="sw", font=("", 8),
        )
        columns = self._palette_columns()
        x = MARGIN
        y = MARGIN
        col = 0
        for kind in self._palette_kinds():
            if col >= columns:
                col = 0
                x = MARGIN
                y += BOX_H + GAP_Y
            x2, y2 = x + BOX_W, y + BOX_H
            key: _BoxKey = ("palette", kind)
            self._draw_box(key, KIND_LABELS.get(kind, kind), x, y, x2, y2, style="palette")
            self._boxes[key] = (x, y, x2, y2)
            x = x2 + GAP_X
            col += 1

        # --- ボード（挿してある箱）。段ごとに直列で並べる。 ---
        board_top = self._board_top()
        self.create_text(
            MARGIN, board_top - 10, text="ボード（クリックで選ぶ・並べ替え・段を分けると並列）",
            fill=LABEL_COLOR, anchor="sw", font=("", 8),
        )
        y = board_top
        lane_ranges = []
        for lane in self._lanes:
            x = MARGIN
            prev_center = None
            for node_id in lane:
                node = self._nodes.get(node_id)
                if node is None:
                    continue
                x2, y2 = x + BOX_W, y + BOX_H
                if prev_center is not None:
                    self.create_line(
                        prev_center, y + BOX_H / 2, x, y + BOX_H / 2, fill=LINE_COLOR, width=2
                    )
                key = ("board", node_id)
                style = "enabled" if node.enabled else "disabled"
                self._draw_box(key, KIND_LABELS.get(node.kind, node.kind), x, y, x2, y2, style=style)
                self._boxes[key] = (x, y, x2, y2)
                prev_center = x2
                x = x2 + GAP_X
            lane_ranges.append((y, y + BOX_H))
            y = y + BOX_H + GAP_Y

        if not lane_ranges:
            self.create_text(
                MARGIN, board_top + BOX_H / 2, text="（空。パレットの箱をここへドラッグ）",
                fill=DISABLED_TEXT, anchor="w", font=("", 9),
            )

        if len(lane_ranges) > 1:
            # 並列であることが分かるよう、段の左に縦線を1本添える。
            top = lane_ranges[0][0]
            bottom = lane_ranges[-1][1]
            bar_x = MARGIN - 10
            self.create_line(bar_x, top, bar_x, bottom, fill=ENABLED_OUTLINE, width=2)
            for lane_top, lane_bottom in lane_ranges:
                mid = (lane_top + lane_bottom) / 2
                self.create_line(bar_x, mid, MARGIN, mid, fill=ENABLED_OUTLINE, width=2)

        widest = max((len(lane) for lane in self._lanes), default=0)
        # パレットは折り返すので、横幅に効くのは総数ではなく1行あたりの列数。
        widest = max(widest, min(columns, len(self._palette_kinds())))
        total_w = max(widest * (BOX_W + GAP_X) + MARGIN, 1)
        total_h = max(y + MARGIN, board_top + BOX_H + MARGIN)
        self.configure(scrollregion=(0, 0, total_w, total_h))

    def _draw_box(self, key: _BoxKey, label: str, x: int, y: int, x2: int, y2: int, style: str) -> None:
        if style == "palette":
            fill = BACKGROUND_COLOR
            outline = PALETTE_OUTLINE
            text_color = PALETTE_TEXT
            dash = (3, 2)
            width = 2
        else:
            fill = ENABLED_FILL if style == "enabled" else DISABLED_FILL
            text_color = ENABLED_TEXT if style == "enabled" else DISABLED_TEXT
            dash = ()
            if key == ("board", self._selected_id):
                outline = SELECTED_OUTLINE
                width = 3
            else:
                outline = ENABLED_OUTLINE if style == "enabled" else DISABLED_OUTLINE
                width = 2
        rect = self.create_rectangle(x, y, x2, y2, fill=fill, outline=outline, width=width, dash=dash)
        text = self.create_text((x + x2) / 2, (y + y2) / 2, text=label, fill=text_color)
        for item in (rect, text):
            self.tag_bind(item, "<ButtonPress-1>", lambda e, k=key: self._on_press(e, k))

    # --- ドラッグ ------------------------------------------------------------

    def _on_press(self, event, key: _BoxKey) -> None:
        self._drag_key = key
        x1, y1, _x2, _y2 = self._boxes[key]
        # **掴んだ位置との差を保つ。** そのまま座標を貼り替えると、
        # 箱の隅を掴んだだけでクリック位置へワープして見える
        # （波形編集のハンドル・再生バーで踏んだのと同じ罠）。
        self._drag_offset = (event.x - x1, event.y - y1)
        self._drag_start = (event.x, event.y)
        self._drag_moved = False
        self.bind("<B1-Motion>", self._on_motion)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _on_motion(self, event) -> None:
        if not self._drag_moved:
            dx = event.x - self._drag_start[0]
            dy = event.y - self._drag_start[1]
            if abs(dx) < _DRAG_THRESHOLD and abs(dy) < _DRAG_THRESHOLD:
                return
            self._drag_moved = True
        # ドラッグ中は簡略化のため箱を作り直さず、選ばれた箱の外枠だけ
        # 目安として動かす（毎フレーム全体を再レイアウトすると重くなる曲は
        # 無いはずだが、線の張り直しが煩雑なので離した瞬間に確定でよい）。
        self.delete("drag_ghost")
        x = event.x - self._drag_offset[0]
        y = event.y - self._drag_offset[1]
        self.create_rectangle(
            x, y, x + BOX_W, y + BOX_H, outline=ENABLED_OUTLINE, width=2, dash=(4, 2), tags="drag_ghost"
        )

    def _on_release(self, event) -> None:
        self.unbind("<B1-Motion>")
        self.unbind("<ButtonRelease-1>")
        self.delete("drag_ghost")
        key = self._drag_key
        self._drag_key = None
        if key is None:
            return
        if not self._drag_moved:
            # クリックのみ。パレットの箱は繋がっていないので触っても意味が無い
            # （ボードへ入れるにはドラッグする）。ボード上の箱は選んでプロパティを開く。
            if key[0] == "board":
                self._set_selection(key[1])
                self._draw()
            return
        self._drop(key, event.x, event.y)
        self._draw()
        self._on_change()

    def _drop(self, key: _BoxKey, x: int, y: int) -> None:
        origin, ident = key
        for lane in self._lanes:
            if ident in lane and origin == "board":
                lane.remove(ident)
        self._lanes = [lane for lane in self._lanes if lane]  # 空になった段は畳む

        removed_to_palette = y < self._board_top() - GAP_Y / 2
        if origin == "palette":
            if removed_to_palette:
                return  # パレット内で動かしただけ。何も起きない。
            node = effects_module.new_node(ident)
            self._nodes[node.id] = node
            node_id = node.id
        else:
            if removed_to_palette:
                # ボードから外す（パレットへ戻す）。
                self._nodes.pop(ident, None)
                if self._selected_id == ident:
                    self._set_selection(None)
                return
            node_id = ident

        lane_index = round((y - self._board_top()) / (BOX_H + GAP_Y))
        lane_index = max(0, min(len(self._lanes), lane_index))
        if lane_index >= len(self._lanes):
            self._lanes.append([])
            lane_index = len(self._lanes) - 1
        lane = self._lanes[lane_index]

        insert_at = len(lane)
        cursor_x = MARGIN
        for i in range(len(lane)):
            box_center = cursor_x + BOX_W / 2
            if x < box_center:
                insert_at = i
                break
            cursor_x += BOX_W + GAP_X
        lane.insert(insert_at, node_id)
