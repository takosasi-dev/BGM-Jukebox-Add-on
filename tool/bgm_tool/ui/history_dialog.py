# -*- coding: utf-8 -*-
"""変更履歴（控えの一覧と、そこからの差分）。

数えるのは `snapshots.py`。ここは出し方だけを持つ。

**バックアップの画面とは別。** あちらは「壊したときに戻す」ためのもので、
押すと今の状態が置き換わる。こちらは**読むだけ**で、何も変えない。
危険度がまったく違うので、同じ画面に並べない。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .. import snapshots
from . import screens


def open_history(master, db, addon):
    """履歴の窓を出す。閉じるまで戻らない（読むだけなのでモーダルでよい）。

    **窓そのものを返す。** 呼び出し側は使わないが、テストが中身
    （控えの並びと差分の文面）を確かめられるようにしておく。
    """
    dialog = tk.Toplevel(master)
    dialog.title(f"変更履歴: {addon.name}")
    dialog.geometry("820x560")
    dialog.minsize(620, 420)
    dialog.transient(master)
    screens.keep_on_screen(dialog, "820x560")

    outer = ttk.Frame(dialog, padding=10)
    outer.grid(row=0, column=0, sticky="nsew")
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(1, weight=1)

    ttk.Label(
        outer,
        text=(
            "控えは「生成したとき」と「控えを取る」を押したときに残ります。\n"
            "選ぶと、その時点から今までに何が変わったかが出ます（ここでは何も変えません）。"
        ),
        foreground="#666",
        justify="left",
    ).grid(row=0, column=0, columnspan=2, sticky="w")

    body = ttk.Panedwindow(outer, orient="horizontal")
    body.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))

    # --- 左: 控えの一覧 ---
    left = ttk.LabelFrame(body, text="控え", padding=8)
    left.columnconfigure(0, weight=1)
    left.rowconfigure(0, weight=1)
    body.add(left, weight=1)

    listing = ttk.Treeview(left, columns=("when", "label"), show="headings", height=16)
    listing.heading("when", text="日時")
    listing.heading("label", text="きっかけ")
    listing.column("when", width=150, anchor="w")
    listing.column("label", width=110, anchor="w")
    listing.grid(row=0, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(left, orient="vertical", command=listing.yview)
    scrollbar.grid(row=0, column=1, sticky="ns")
    listing.configure(yscrollcommand=scrollbar.set)

    # --- 右: 差分 ---
    right = ttk.LabelFrame(body, text="そこから今までの変化", padding=8)
    right.columnconfigure(0, weight=1)
    right.rowconfigure(0, weight=1)
    body.add(right, weight=2)

    detail = tk.Text(right, wrap="word", height=18, state="disabled")
    detail.grid(row=0, column=0, sticky="nsew")
    detail_scroll = ttk.Scrollbar(right, orient="vertical", command=detail.yview)
    detail_scroll.grid(row=0, column=1, sticky="ns")
    detail.configure(yscrollcommand=detail_scroll.set)

    entries = []

    def write_detail(text: str) -> None:
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", text)
        detail.configure(state="disabled")

    def describe(diff) -> str:
        if diff.is_empty:
            return "この控えを取ったときから、変わっているところはありません。"
        lines = []
        if diff.project_fields:
            lines.append("プロジェクト全体の設定:")
            lines.extend(f"　・{name}" for name in diff.project_fields)
            lines.append("")
        if diff.added:
            lines.append(f"増えた曲（{len(diff.added)}）:")
            lines.extend(f"　＋ {name}" for name in diff.added)
            lines.append("")
        if diff.removed:
            lines.append(f"消えた曲（{len(diff.removed)}）:")
            lines.extend(f"　－ {name}" for name in diff.removed)
            lines.append("")
        if diff.changed:
            lines.append(f"変わった曲（{len(diff.changed)}）:")
            for change in diff.changed:
                lines.append(f"　・{change.name}: {change.summary}")
        return "\n".join(lines).strip()

    def reload_listing(select_first: bool = True) -> None:
        listing.delete(*listing.get_children())
        entries.clear()
        for path, payload in snapshots.listing(addon.id):
            entries.append((path, payload))
            taken = str(payload.get("taken_at") or "").replace("T", " ")
            listing.insert(
                "", "end", iid=str(len(entries) - 1),
                values=(taken, payload.get("label") or "手動"),
            )
        if not entries:
            write_detail(
                "控えがまだありません。\n\n"
                "「今の状態を控える」を押すか、一度«生成»すると残ります。"
            )
            return
        if select_first:
            listing.selection_set("0")
            listing.focus("0")
            on_select()

    def on_select(_event=None) -> None:
        selection = listing.selection()
        if not selection:
            return
        index = int(selection[0])
        if not 0 <= index < len(entries):
            return
        current = db.load_addon(addon.id)
        diff = snapshots.compare(entries[index][1], snapshots.capture(current))
        write_detail(describe(diff))

    listing.bind("<<TreeviewSelect>>", on_select)

    # --- 操作 ---
    footer = ttk.Frame(outer)
    footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))

    def take_snapshot() -> None:
        label = simpledialog.askstring(
            "今の状態を控える",
            "この控えのきっかけを一言で（空でもかまいません）。\n例: EQ を詰める前",
            parent=dialog,
        )
        if label is None:
            return
        current = db.load_addon(addon.id)
        if snapshots.save(current, label.strip() or "手動") is None:
            messagebox.showerror("控えられません", "控えを書き込めませんでした。", parent=dialog)
            return
        reload_listing()

    ttk.Button(footer, text="今の状態を控える", command=take_snapshot).grid(row=0, column=0)
    ttk.Button(footer, text="読み直す", command=lambda: reload_listing()).grid(
        row=0, column=1, padx=(8, 0)
    )
    ttk.Button(footer, text="閉じる", command=dialog.destroy).grid(row=0, column=2, padx=(8, 0))
    ttk.Label(
        footer,
        text=f"※ 控えは {snapshots.KEEP} 世代まで残します（古いものから消えます）",
        foreground="#666",
    ).grid(row=0, column=3, sticky="w", padx=(16, 0))
    footer.columnconfigure(3, weight=1)

    reload_listing()
    # テストから中身を確かめられるように、部品を窓へぶら下げておく。
    dialog.listing = listing
    dialog.detail = detail
    master.wait_window(dialog)
    return dialog
