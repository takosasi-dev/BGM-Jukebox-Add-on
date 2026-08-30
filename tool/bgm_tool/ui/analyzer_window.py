# -*- coding: utf-8 -*-
"""スペクトルアナライザーの窓（いま鳴っている音の帯域）。

**別の窓に出す。** 最初はイコライザの横へ並べたが、**波形が潰れた** —
縦の長さは有限で、足したぶんは下段の編集領域から取るしかない。切る作業の主役は
波形なので、そちらを削るのは順序が逆だった。別窓なら好きな大きさにできるし、
要らないときは閉じておける。

**目盛りは絵の外に出す。** 棒の上に周波数を重ねて書いていたときは、明るい棒に
暗い字が乗って読めなかった（実際そう報告された）。左に dB、下に周波数の帯を
それぞれ確保して、**棒とは別の場所**に書く。

測るところは `analyzer.py`。ここは出し方だけを持つ。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import analyzer, preferences, settings as settings_module, waveform
from . import screens

#: 左に取る余白（dB の数字を書く）。
LEFT_MARGIN = 34

#: 下に取る余白（周波数を書く）。
BOTTOM_MARGIN = 22

#: 上に取る余白（棒が天井に貼り付いても頭が見えるように）。
TOP_MARGIN = 8

#: 目盛りを引く dB。
DB_TICKS = (0, -12, -24, -36, -48, -60)

#: 周波数の目盛り（Hz）。**キリのいい値を選ぶ。** 棒の中心を機械的に間引くと
#: 「1.3k」のような読みにくい数字が並ぶ。
HZ_TICKS = ((31, "31"), (63, "63"), (125, "125"), (250, "250"), (500, "500"),
            (1000, "1k"), (2000, "2k"), (4000, "4k"), (8000, "8k"), (16000, "16k"))


class AnalyzerWindow(tk.Toplevel):
    """棒グラフを出すだけの窓。値は音源エディタが `update_levels` で流し込む。"""

    def __init__(self, master: tk.Misc, on_close=None):
        super().__init__(master)
        self.title("いま鳴っている音")
        self.geometry(
            str(settings_module.load().get("analyzer_geometry") or "640x340")
        )
        self.minsize(360, 220)
        # 覚えた位置が画面の外（モニタを外した等）なら既定へ。**判定は
        # 全モニタを囲む長方形で行う**（`screens.py`）。主モニタの大きさで
        # 見ると、副モニタへ置いた窓まで引き戻してしまう。
        screens.keep_on_screen(self, "640x340")
        self._on_close = on_close
        self._levels: list = []
        self._peaks: list = []
        self._note = "再生すると出ます"

        outer = ttk.Frame(self, padding=8)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            outer, background=waveform.BACKGROUND_COLOR, highlightthickness=0
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _e: self.redraw())

        footer = ttk.Frame(outer)
        footer.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.note = ttk.Label(footer, text=self._note, foreground="#666")
        self.note.grid(row=0, column=0, sticky="w")
        ttk.Label(
            footer,
            text="※ 鳴らしている音そのものを測っています（設定 → 解析 で細かさを変えられます）",
            foreground="#666",
        ).grid(row=0, column=1, sticky="e", padx=(16, 0))
        footer.columnconfigure(1, weight=1)

        self.protocol("WM_DELETE_WINDOW", self.close)

    # --- 値を受け取る -------------------------------------------------------

    def update_levels(self, levels, peaks) -> None:
        self._levels = levels
        self._peaks = peaks
        self.redraw()

    def set_note(self, text: str) -> None:
        self._note = text
        if self.note.winfo_exists():
            self.note.configure(text=text)

    # --- 描く ---------------------------------------------------------------

    def redraw(self) -> None:
        canvas = self.canvas
        if not canvas.winfo_exists():
            return
        canvas.delete("all")
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        plot_left = LEFT_MARGIN
        plot_right = max(plot_left + 1, width - 4)
        plot_top = TOP_MARGIN
        plot_bottom = max(plot_top + 1, height - BOTTOM_MARGIN)
        floor = analyzer.FLOOR_DB

        def to_y(value: float) -> float:
            ratio = (value - floor) / (0.0 - floor)
            ratio = max(0.0, min(1.0, ratio))
            return plot_bottom - ratio * (plot_bottom - plot_top)

        # --- dB の目盛り（左の余白に書く。棒には重ねない） ---
        for db in DB_TICKS:
            if db < floor:
                continue
            y = to_y(db)
            canvas.create_line(plot_left, y, plot_right, y, fill="#243040")
            canvas.create_text(
                plot_left - 5, y, text=f"{db}", fill="#94a3b8", anchor="e", font=("", 8)
            )

        levels = self._levels
        if not levels:
            canvas.create_text(
                (plot_left + plot_right) / 2,
                (plot_top + plot_bottom) / 2,
                text=self._note,
                fill="#475569",
            )
            self._draw_frequency_axis(canvas, plot_left, plot_right, plot_bottom, height)
            return

        span = plot_right - plot_left
        slot = span / len(levels)
        for index, value in enumerate(levels):
            left = plot_left + index * slot + 1
            right = left + slot - 2
            if right <= left:
                right = left + 1
            y = to_y(value)
            ratio = (value - floor) / (0.0 - floor)
            color = "#f87171" if ratio > 0.85 else ("#fbbf24" if ratio > 0.6 else "#4aa3ff")
            canvas.create_rectangle(left, y, right, plot_bottom, fill=color, outline="")
            peak = self._peaks[index] if index < len(self._peaks) else value
            peak_y = to_y(peak)
            canvas.create_line(left, peak_y, right, peak_y, fill="#e2e8f0")

        self._draw_frequency_axis(canvas, plot_left, plot_right, plot_bottom, height)

    def _draw_frequency_axis(self, canvas, left, right, bottom, height) -> None:
        """下の帯に周波数を書く。**棒の上には重ねない。**

        重ねていたころは、明るい棒に暗い字が乗って読めなかった。
        位置は対数（棒の並びと同じ計算）なので、目盛りと棒がずれることもない。
        """
        canvas.create_rectangle(0, bottom, canvas.winfo_width(), height, fill="#0b0f14", outline="")
        canvas.create_line(left, bottom, right, bottom, fill="#334155")

        import math

        span = right - left
        low = analyzer.MIN_HZ
        octaves = math.log(analyzer.MAX_HZ / low)
        for hz, label in HZ_TICKS:
            ratio = math.log(hz / low) / octaves
            x = left + ratio * span
            if not left <= x <= right:
                continue
            canvas.create_line(x, bottom, x, bottom + 4, fill="#475569")
            canvas.create_text(
                x, bottom + 12, text=label, fill="#cbd5e1", anchor="center", font=("", 8)
            )
        canvas.create_text(
            right, bottom + 12, text="Hz", fill="#64748b", anchor="e", font=("", 8)
        )

    # --- 閉じる -------------------------------------------------------------

    def close(self) -> None:
        try:
            settings_module.update(analyzer_geometry=self.geometry())
        except tk.TclError:  # pragma: no cover - 既に壊れている
            pass
        callback, self._on_close = self._on_close, None
        self.destroy()
        if callback is not None:
            callback()

    def destroy(self) -> None:
        self._on_close = None
        super().destroy()
