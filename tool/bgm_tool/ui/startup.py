# -*- coding: utf-8 -*-
"""起動時の「新規アドオンを作成 / 既存プロジェクトを開く」画面（FR-1 / FR-2）。

7-1 のとおり、既存プロジェクトの選択は一覧からの明示的な選択のみで行う。
新規作成の入力名が既存と一致しても、自動で既存プロジェクト扱いにはしない。

中身は `StartupFrame` に置き、2 通りの出し方をする:

* 起動直後 … メインウィンドウの中身として直接置く
* 「別のプロジェクトを開く」 … `StartupDialog`（Toplevel）に載せる

起動直後に Toplevel を使わないのは Tk の仕様のため。**`withdraw()` した root の
`transient` にした Toplevel は、自身も withdrawn 扱いになって画面に一切出ない。**
「プロセスは生きているのにウィンドウが出ない」という形で表面化する。
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from .. import mcaddon_import, paths
from ..db import Database
from ..models import Addon


class StartupFrame(ttk.Frame):
    """起動画面の中身。選択が終わったら `on_choose(addon or None)` を呼ぶ。"""

    def __init__(self, master: tk.Misc, db: Database, on_choose: Callable):
        super().__init__(master, padding=16)
        self.db = db
        self.on_choose = on_choose

        frame = self

        # --- 新規作成 ---
        new_box = ttk.LabelFrame(frame, text="新規アドオンを作成", padding=12)
        new_box.grid(row=0, column=0, sticky="ew")
        ttk.Label(new_box, text="アドオン名（必須）").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar()
        entry = ttk.Entry(new_box, textvariable=self.name_var, width=36)
        entry.grid(row=1, column=0, padx=(0, 8), pady=(4, 0))
        ttk.Button(new_box, text="作成", command=self._create).grid(row=1, column=1, pady=(4, 0))
        entry.bind("<Return>", lambda _event: self._create())
        entry.focus_set()

        # --- 既存を開く ---
        open_box = ttk.LabelFrame(frame, text="既存プロジェクトを開く", padding=12)
        open_box.grid(row=1, column=0, sticky="ew", pady=(12, 0))

        columns = ("name", "songs", "version", "updated")
        self.tree = ttk.Treeview(open_box, columns=columns, show="headings", height=9)
        for column, heading, width, anchor in (
            ("name", "アドオン名", 200, "w"),
            ("songs", "曲数", 60, "e"),
            ("version", "バージョン", 90, "center"),
            ("updated", "最終更新", 150, "w"),
        ):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, anchor=anchor)
        self.tree.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.tree.bind("<Double-1>", lambda _event: self._open_selected())

        scrollbar = ttk.Scrollbar(open_box, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=0, column=2, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)

        ttk.Button(open_box, text="開く", command=self._open_selected).grid(
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Button(open_box, text="削除", command=self._delete_selected).grid(
            row=1, column=1, sticky="e", pady=(8, 0)
        )

        # --- .mcaddon から取り込む ---
        import_box = ttk.LabelFrame(frame, text="出力済みの .mcaddon から復元", padding=12)
        import_box.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        ttk.Label(
            import_box,
            text="プロジェクトの一覧を失っても、配ったアドオンから\n"
            "UUID・バージョン・曲構成・音声を取り戻せます。",
            foreground="#555",
            justify="left",
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(import_box, text="読み込む…", command=self._import_mcaddon).grid(
            row=0, column=1, padx=(12, 0)
        )

        ttk.Button(frame, text="終了", command=self._cancel).grid(
            row=3, column=0, sticky="e", pady=(12, 0)
        )

        self._reload()
        entry.focus_set()

    # --- 操作 ---------------------------------------------------------------

    def _finish(self, addon: Optional[Addon]) -> None:
        self.on_choose(addon)

    def _reload(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for row in self.db.list_addons():
            version = f"{row['version_major']}.{row['version_minor']}.{row['version_patch']}"
            if not row["generated"]:
                version += "（未生成）"
            self.tree.insert(
                "",
                "end",
                iid=str(row["id"]),
                values=(row["name"], row["song_count"], version, row["updated_at"].replace("T", " ")),
            )

    def _create(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("入力エラー", "アドオン名を入力してください。", parent=self)
            return

        existing = self.db.addons_named(name)
        if existing:
            # FR-2 / 9章: 同名でも自動判定はせず、必ずユーザーに選ばせる。
            choice = messagebox.askyesnocancel(
                "同じ名前のプロジェクトがあります",
                f"「{name}」という名前のプロジェクトが既に {len(existing)} 件あります。\n\n"
                "［はい］  別の新規プロジェクトとして作成する\n"
                "［いいえ］既存プロジェクトを開く\n"
                "［キャンセル］やめる",
                parent=self,
            )
            if choice is None:
                return
            if choice is False:
                self._finish(self.db.load_addon(existing[0]["id"]))
                return

        try:
            addon = self.db.create_addon(name)
        except ValueError as err:
            messagebox.showerror("入力エラー", str(err), parent=self)
            return
        self._finish(addon)

    def _selected_id(self) -> Optional[int]:
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def _open_selected(self) -> None:
        addon_id = self._selected_id()
        if addon_id is None:
            messagebox.showinfo("選択してください", "開くプロジェクトを選んでください。", parent=self)
            return
        self._finish(self.db.load_addon(addon_id))

    def _delete_selected(self) -> None:
        addon_id = self._selected_id()
        if addon_id is None:
            return
        addon = self.db.load_addon(addon_id)
        if not messagebox.askyesno(
            "削除の確認",
            f"「{addon.name}」をプロジェクト一覧から削除します。\n"
            "出力済みの .mcaddon は消えませんが、UUID の記録が失われるため\n"
            "同じ名前で作り直しても別アドオン扱いになります。よろしいですか？",
            parent=self,
        ):
            return
        self.db.delete_addon(addon_id)
        self._reload()

    def _import_mcaddon(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self,
            title="取り込む .mcaddon を選択",
            filetypes=[("Minecraft アドオン", "*.mcaddon *.zip"), ("すべてのファイル", "*.*")],
        )
        if not chosen:
            return
        path = Path(chosen)

        try:
            imported = mcaddon_import.read_mcaddon(path)
        except mcaddon_import.ImportError_ as err:
            messagebox.showerror("読み込めません", str(err), parent=self)
            return

        # 8-1 と同じ理由で、同じ UUID のプロジェクトを二重に作らせない。
        existing = self.db.addon_by_bp_uuid(imported.bp_header_uuid)
        if existing is not None:
            messagebox.showerror(
                "既に登録されています",
                f"この .mcaddon と同じ UUID のプロジェクト「{existing['name']}」が既にあります。\n"
                "一覧からそちらを開いてください。",
                parent=self,
            )
            return

        version = ".".join(str(v) for v in imported.version)
        summary = [
            f"アドオン名: {imported.name}",
            f"バージョン: {version}（次の生成は patch が +1 されます）",
            f"構成: {len(imported.categories)} カテゴリ / {imported.song_count()} 曲",
            "",
            "取り込んだ音声は「配布した時点の音」です。曲ごとの音量は既に",
            "反映済みなので、取り込み後の音量は 1.00 から始まります。",
            "",
            "この内容で取り込みますか？",
        ]
        if imported.warnings:
            summary.insert(3, "注意: " + " / ".join(imported.warnings))
        if not messagebox.askyesno("取り込みの確認", "\n".join(summary), parent=self):
            return

        try:
            addon = self.db.import_addon(imported)
            extracted = mcaddon_import.extract_audio(
                path, imported, paths.project_audio_dir(addon.id, addon.slug)
            )
        except (OSError, ValueError) as err:
            messagebox.showerror("取り込みに失敗しました", str(err), parent=self)
            return

        messagebox.showinfo(
            "取り込みました",
            f"「{addon.name}」を取り込みました。\n音声 {extracted} 件を取り出しました。",
            parent=self,
        )
        self._finish(addon)

    def _cancel(self) -> None:
        self._finish(None)


class StartupDialog(tk.Toplevel):
    """「別のプロジェクトを開く」用。親ウィンドウが表示されている前提。

    起動直後にこれを使ってはいけない（モジュール冒頭の説明を参照）。
    """

    def __init__(self, master: tk.Misc, db: Database):
        super().__init__(master)
        self.result: Optional[Addon] = None

        self.title("BGMアドオン生成ツール")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", lambda: self._done(None))

        self.frame = StartupFrame(self, db, self._done)
        self.frame.grid(sticky="nsew")

        self.transient(master)
        self.grab_set()

    def _done(self, addon: Optional[Addon]) -> None:
        self.result = addon
        self.destroy()


def choose_project(master: tk.Misc, db: Database) -> Optional[Addon]:
    dialog = StartupDialog(master, db)
    master.wait_window(dialog)
    return dialog.result
