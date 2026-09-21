# -*- coding: utf-8 -*-
"""フォルダ内の音源を一覧してチェックリスト式に選んで追加する画面。

ドラッグ&ドロップや複数選択は「もう選び終えたファイル」を渡す形だが、
こちらは逆に「このフォルダに何があって、どれがもう追加済みか」を**見せてから**
選ばせる。素材フォルダに曲を足していくたびに、増えた分だけ拾いたいときに使う。
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import List, Optional

from .. import bulk, settings as settings_module
from . import screens

_CHECK_ON = "☑"
_CHECK_OFF = "☐"


def open_folder_scan(master, addon, folder: Path) -> Optional[List[Path]]:
    """選んだファイルの一覧を返す。キャンセルなら `None`。

    **新規ファイルは既定でチェック、追加済みは既定でチェックなし。** ほとんどの
    用途は「増えた分だけ足したい」なので、そのまま押せばそれで済むようにする。
    """
    folder = Path(folder)
    app_settings = settings_module.load()
    recursive_var = tk.BooleanVar(value=bool(app_settings.get("scan_folder_recursive", True)))

    dialog = tk.Toplevel(master)
    dialog.title(f"フォルダから選んで追加: {folder.name}")
    dialog.geometry("640x520")
    dialog.minsize(480, 360)
    dialog.transient(master.winfo_toplevel())
    dialog.grab_set()
    screens.keep_on_screen(dialog, "640x520")

    frame = ttk.Frame(dialog, padding=12)
    frame.grid(row=0, column=0, sticky="nsew")
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(2, weight=1)

    ttk.Label(frame, text=str(folder), foreground="#666").grid(row=0, column=0, sticky="w")

    ttk.Checkbutton(
        frame,
        text="サブフォルダも含める",
        variable=recursive_var,
        command=lambda: reload_list(),
    ).grid(row=1, column=0, sticky="w", pady=(4, 6))

    tree = ttk.Treeview(
        frame, columns=("check", "name", "status"), show="headings", height=16, selectmode="none"
    )
    tree.heading("check", text="")
    tree.column("check", width=32, anchor="center")
    tree.heading("name", text="ファイル")
    tree.column("name", width=420, anchor="w")
    tree.heading("status", text="状態")
    tree.column("status", width=90, anchor="center")
    tree.grid(row=2, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    scrollbar.grid(row=2, column=1, sticky="ns")
    tree.configure(yscrollcommand=scrollbar.set)
    tree.tag_configure("added", foreground="#999")

    files: List[Path] = []
    checked: List[bool] = []

    def reload_list() -> None:
        tree.delete(*tree.get_children())
        files.clear()
        checked.clear()
        try:
            found = bulk.scan_folder_files(folder, recursive=recursive_var.get())
        except (OSError, ValueError) as err:
            messagebox.showerror("読めません", str(err), parent=dialog)
            return
        already = bulk.existing_source_paths(addon)
        added_count = 0
        for path in found:
            is_added = str(path.resolve()).lower() in already
            added_count += is_added
            files.append(path)
            checked.append(not is_added)
            name = str(path.relative_to(folder)) if path.parent != folder else path.name
            tree.insert(
                "",
                "end",
                iid=str(len(files) - 1),
                values=(_CHECK_ON if checked[-1] else _CHECK_OFF, name, "追加済み" if is_added else ""),
                tags=("added",) if is_added else (),
            )
        count.configure(
            text=f"{len(found)} 件見つかりました（追加済み {added_count} 件）"
            if found
            else "音声ファイルが見つかりません（mp3 / wav / ogg / flac）。"
        )

    def set_checked(row: str, value: bool) -> None:
        index = int(row)
        checked[index] = value
        values = list(tree.item(row, "values"))
        values[0] = _CHECK_ON if value else _CHECK_OFF
        tree.item(row, values=values)

    def on_row_click(event) -> None:
        row = tree.identify_row(event.y)
        if not row:
            return
        set_checked(row, not checked[int(row)])

    tree.bind("<Button-1>", on_row_click)

    count = ttk.Label(frame, text="", foreground="#666")
    count.grid(row=3, column=0, sticky="w", pady=(6, 0))

    select_row = ttk.Frame(frame)
    select_row.grid(row=4, column=0, sticky="w", pady=(4, 0))
    ttk.Button(
        select_row, text="すべて選択", command=lambda: [set_checked(str(i), True) for i in range(len(files))]
    ).grid(row=0, column=0)
    ttk.Button(
        select_row,
        text="すべて解除",
        command=lambda: [set_checked(str(i), False) for i in range(len(files))],
    ).grid(row=0, column=1, padx=(6, 0))

    result: dict = {"paths": None}

    def on_add() -> None:
        settings_module.update(scan_folder_recursive=recursive_var.get())
        result["paths"] = [path for path, is_on in zip(files, checked) if is_on]
        dialog.destroy()

    def on_cancel() -> None:
        settings_module.update(scan_folder_recursive=recursive_var.get())
        dialog.destroy()

    footer = ttk.Frame(frame)
    footer.grid(row=5, column=0, columnspan=2, sticky="e", pady=(10, 0))
    ttk.Button(footer, text="キャンセル", command=on_cancel).grid(row=0, column=0)
    ttk.Button(footer, text="チェックしたものを追加", command=on_add).grid(
        row=0, column=1, padx=(6, 0)
    )

    reload_list()
    dialog.protocol("WM_DELETE_WINDOW", on_cancel)
    master.wait_window(dialog)
    return result["paths"]
