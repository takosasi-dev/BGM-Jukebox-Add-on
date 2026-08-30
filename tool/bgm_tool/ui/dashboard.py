# -*- coding: utf-8 -*-
"""プロジェクト全体を見渡す窓（ラウドネスの分布と、サイズの内訳）。

数えるのは `analytics.py`。ここは出し方だけを持つ（`analyzer_window.py` と同じ分け方）。

**別窓にする。** メインウィンドウへ足すと、曲の一覧か操作ボタンのどちらかを
削ることになる（音源エディタで一度それをやって波形を潰した）。見渡すのは
「ときどき開いて眺める」種類の操作なので、常設する必要がない。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import analytics, builder
from . import screens

#: 棒の色。ラウドネスは「中央値からの離れ具合」で塗り分ける。
BAR_COLOR = "#38bdf8"
BAR_OUTLIER_COLOR = "#f59e0b"
MEDIAN_COLOR = "#22c55e"
GRID_COLOR = "#334155"
TEXT_COLOR = "#cbd5e1"
BACKGROUND = "#0f172a"

#: 目盛りのために取る余白。
LEFT_MARGIN = 40
BOTTOM_MARGIN = 26
TOP_MARGIN = 14
RIGHT_MARGIN = 12


class DashboardWindow(tk.Toplevel):
    """タブ 2 枚（ラウドネスの分布 / サイズの内訳）。"""

    def __init__(self, master: tk.Misc, db, addon, on_close=None):
        super().__init__(master)
        self.db = db
        self.addon = addon
        self._on_close = on_close
        self.title(f"全体を見渡す: {addon.name}")
        self.geometry("900x620")
        self.minsize(640, 460)
        screens.keep_on_screen(self, "900x620")

        outer = ttk.Frame(self, padding=10)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.tabs = ttk.Notebook(outer)
        self.tabs.grid(row=0, column=0, sticky="nsew")
        self._build_loudness_tab(self.tabs)
        self._build_size_tab(self.tabs)

        footer = ttk.Frame(outer)
        footer.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(footer, text="読み直す", command=self.refresh).grid(row=0, column=0)
        ttk.Button(footer, text="閉じる", command=self.close).grid(row=0, column=1, padx=(8, 0))
        self.note = ttk.Label(footer, text="", foreground="#666")
        self.note.grid(row=0, column=2, sticky="w", padx=(16, 0))
        footer.columnconfigure(2, weight=1)

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    # --- ラウドネス ---------------------------------------------------------

    def _build_loudness_tab(self, parent) -> None:
        tab = ttk.Frame(parent, padding=8)
        parent.add(tab, text="音量の分布")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        self.loudness_summary = ttk.Label(tab, text="", foreground="#0a6")
        self.loudness_summary.grid(row=0, column=0, sticky="w")

        self.loudness_canvas = tk.Canvas(
            tab, height=220, background=BACKGROUND, highlightthickness=0
        )
        self.loudness_canvas.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        self.loudness_canvas.bind("<Configure>", lambda _e: self._draw_loudness())

        self.loudness_note = ttk.Label(tab, text="", foreground="#666", justify="left")
        self.loudness_note.grid(row=2, column=0, sticky="w", pady=(8, 0))

    def _draw_loudness(self) -> None:
        canvas = self.loudness_canvas
        canvas.delete("all")
        distribution = getattr(self, "_distribution", None)
        if distribution is None or not distribution.bins:
            canvas.create_text(
                max(10, canvas.winfo_width() // 2),
                max(10, canvas.winfo_height() // 2),
                text="まだ測っていません（「音量を測る」を押してください）",
                fill=TEXT_COLOR,
            )
            return

        width = max(200, canvas.winfo_width())
        height = max(120, canvas.winfo_height())
        plot_left = LEFT_MARGIN
        plot_right = width - RIGHT_MARGIN
        plot_top = TOP_MARGIN
        plot_bottom = height - BOTTOM_MARGIN
        plot_width = max(1, plot_right - plot_left)
        plot_height = max(1, plot_bottom - plot_top)

        peak = max(1, distribution.peak_count)
        # 縦の目盛り（曲数）。1 本しか無いときに 0/1 だけ引いても読めるようにする。
        steps = min(5, peak)
        for index in range(steps + 1):
            count = round(peak * index / steps)
            y = plot_bottom - plot_height * (count / peak)
            canvas.create_line(plot_left, y, plot_right, y, fill=GRID_COLOR)
            canvas.create_text(
                plot_left - 6, y, text=str(count), fill=TEXT_COLOR, anchor="e", font=("", 8)
            )

        slot = plot_width / len(distribution.bins)
        median = distribution.median
        for index, item in enumerate(distribution.bins):
            x0 = plot_left + slot * index + slot * 0.15
            x1 = plot_left + slot * (index + 1) - slot * 0.15
            bar_height = plot_height * (item.count / peak)
            y0 = plot_bottom - bar_height
            # 中央値から 3dB 以上離れた桶は色を変える（そこが「浮いている」側）。
            far = median is not None and abs((item.low + item.high) / 2 - median) >= 3.0
            if item.count > 0:
                canvas.create_rectangle(
                    x0, y0, x1, plot_bottom,
                    fill=BAR_OUTLIER_COLOR if far else BAR_COLOR,
                    outline="",
                )
                canvas.create_text(
                    (x0 + x1) / 2, y0 - 7, text=str(item.count), fill=TEXT_COLOR, font=("", 8)
                )
            # 横軸の目盛りは 2 本に 1 つだけ書く（全部書くと重なって読めない）。
            if index % 2 == 0:
                canvas.create_text(
                    (x0 + x1) / 2,
                    plot_bottom + 12,
                    text=f"{item.low:.0f}",
                    fill=TEXT_COLOR,
                    font=("", 8),
                )

        if median is not None:
            ratio = (median - analytics.LOUDNESS_MIN_DB) / (
                analytics.LOUDNESS_MAX_DB - analytics.LOUDNESS_MIN_DB
            )
            ratio = max(0.0, min(1.0, ratio))
            x = plot_left + plot_width * ratio
            canvas.create_line(x, plot_top, x, plot_bottom, fill=MEDIAN_COLOR, dash=(4, 3))
            canvas.create_text(
                x, plot_top + 6, text=f"中央値 {median:.1f}", fill=MEDIAN_COLOR, font=("", 8)
            )

        canvas.create_text(
            plot_right, plot_bottom + 12, text="LUFS", fill=TEXT_COLOR, anchor="e", font=("", 8)
        )

    # --- サイズ -------------------------------------------------------------

    def _build_size_tab(self, parent) -> None:
        tab = ttk.Frame(parent, padding=8)
        parent.add(tab, text="サイズの内訳")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        self.size_summary = ttk.Label(tab, text="", foreground="#0a6")
        self.size_summary.grid(row=0, column=0, sticky="w")

        columns = ("name", "category", "size", "share", "length", "kind")
        self.size_list = ttk.Treeview(tab, columns=columns, show="headings", height=14)
        for column, heading, width, anchor in (
            ("name", "曲", 220, "w"),
            ("category", "カテゴリ", 120, "w"),
            ("size", "サイズ", 90, "e"),
            ("share", "割合", 70, "e"),
            ("length", "長さ", 70, "e"),
            ("kind", "根拠", 70, "center"),
        ):
            self.size_list.heading(column, text=heading)
            self.size_list.column(column, width=width, anchor=anchor)
        self.size_list.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        # 大きい曲ほど目に付くようにする（削る候補を探すための画面なので）。
        self.size_list.tag_configure("heavy", foreground="#b45309")

        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=self.size_list.yview)
        scrollbar.grid(row=1, column=1, sticky="ns", pady=(8, 0))
        self.size_list.configure(yscrollcommand=scrollbar.set)

        self.size_note = ttk.Label(tab, text="", foreground="#666", justify="left")
        self.size_note.grid(row=2, column=0, sticky="w", pady=(8, 0))

    # --- 読み直し -----------------------------------------------------------

    def refresh(self) -> None:
        """DB から読み直して両方のタブを描き直す。"""
        try:
            self.addon = self.db.load_addon(self.addon.id)
        except Exception:  # noqa: BLE001 - プロジェクトが消えていても窓は閉じない
            self.note.configure(text="プロジェクトを読み直せませんでした。")
            return

        self._distribution = analytics.loudness_distribution(self.addon)
        self._breakdown = analytics.size_breakdown(self.addon)
        self._refresh_loudness_labels()
        self._refresh_size_rows()
        self._draw_loudness()

    def _refresh_loudness_labels(self) -> None:
        distribution = self._distribution
        if distribution.measured == 0:
            self.loudness_summary.configure(
                text=f"測ってある曲: 0 / {distribution.total} 曲"
            )
            self.loudness_note.configure(
                text="※ メイン画面の「音量を測る」で測ると、ここに分布が出ます。"
            )
            return

        self.loudness_summary.configure(
            text=(
                f"測ってある曲: {distribution.measured} / {distribution.total} 曲　"
                f"中央値 {distribution.median:.1f} LUFS　"
                f"ばらつき ±{distribution.spread:.1f} dB"
            )
        )
        lines = []
        if distribution.quietest is not None:
            lines.append(
                f"一番静か: {distribution.quietest.display_name}"
                f"（{distribution.quietest.loudness_lufs:.1f}）"
            )
        if distribution.loudest is not None:
            lines.append(
                f"一番大きい: {distribution.loudest.display_name}"
                f"（{distribution.loudest.loudness_lufs:.1f}）"
            )
        if distribution.unmeasured > 0:
            lines.append(f"※ {distribution.unmeasured} 曲はまだ測っていません。")
        # **ばらつきの読み方を添える。** 数字だけ出しても、何 dB なら直すべきか
        # 分からないと動けない。3dB は「言われれば分かる」差の目安。
        if distribution.spread >= 3.0:
            lines.append(
                "※ ばらつきが大きめです。"
                "「曲の音量を自動でそろえる」を ON にすると生成時にそろいます。"
            )
        else:
            lines.append("※ ばらつきは小さめです。そろえ直さなくても気にならないはずです。")
        self.loudness_note.configure(text="\n".join(lines))

    def _refresh_size_rows(self) -> None:
        breakdown = self._breakdown
        self.size_list.delete(*self.size_list.get_children())
        for row in breakdown.rows:
            share = breakdown.share(row)
            seconds = int(round(row.seconds))
            self.size_list.insert(
                "",
                "end",
                iid=str(row.song.id),
                values=(
                    row.song.display_name,
                    row.category_name,
                    builder.format_size(row.size),
                    f"{share * 100:.1f}%",
                    f"{seconds // 60}:{seconds % 60:02d}",
                    "実測" if row.measured else "見込み",
                ),
                # 全体の 5% を超える曲は、削ればはっきり効く。
                tags=("heavy",) if share >= 0.05 else (),
            )

        top = breakdown.top(3)
        top_text = " / ".join(
            f"{row.song.display_name} {builder.format_size(row.size)}" for row in top
        )
        self.size_summary.configure(
            text=(
                f"合計 {builder.format_size(breakdown.total)}"
                f"（曲 {builder.format_size(breakdown.songs_total)}"
                f" + パックの中身 {builder.format_size(breakdown.overhead)}）"
            )
        )
        predicted = sum(1 for row in breakdown.rows if not row.measured)
        note = []
        if top_text:
            note.append(f"大きい順: {top_text}")
        if predicted:
            note.append(
                f"※ {predicted} 曲は「見込み」です（まだ今の設定で作っていないので、"
                "長さ × ビットレートで見積もっています）。"
            )
        note.append("※ 減らしたいときは、上に出ている長い曲を切るか、音質を下げるのが早いです。")
        self.size_note.configure(text="\n".join(note))

    def close(self) -> None:
        if self._on_close:
            self._on_close()
        self.destroy()
