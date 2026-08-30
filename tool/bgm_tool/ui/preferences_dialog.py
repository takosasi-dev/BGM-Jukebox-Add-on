# -*- coding: utf-8 -*-
"""設定の画面。

**この画面は「何が設定できるか」を知らない。** `preferences.SETTINGS` の表を読んで
部品を選ぶだけなので、項目を足すときにここを触る必要はない
（キャッシュのタブだけは表ではなく実物を見せるので、専用に組んである）。

**曲ごとの設定とは別の窓に出す。** 音源エディタの中に混ぜると、
「取り消して閉じる」でどちらが消えるのか分からなくなる — ここで変えたものは
曲の保存とは無関係に、OK を押した時点で書かれる。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .. import builder, cachetools, preferences

#: 数値欄の幅（文字数）。
ENTRY_WIDTH = 10


class PreferencesWindow(tk.Toplevel):
    """タブに分けた設定画面。閉じたあと `saved` で結果を見る。"""

    def __init__(self, master: tk.Misc):
        super().__init__(master)
        self.title("設定")
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.geometry("720x620")
        self.minsize(640, 540)

        #: OK が押されたか。
        self.saved = False
        #: 部品と設定の対応（key -> (Setting, tk 変数)）。
        self._variables: dict = {}

        current = preferences.load()

        outer = ttk.Frame(self, padding=12)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.tabs = ttk.Notebook(outer)
        self.tabs.grid(row=0, column=0, sticky="nsew")

        for group in preferences.GROUPS:
            frame = ttk.Frame(self.tabs, padding=12)
            frame.columnconfigure(1, weight=1)
            self.tabs.add(frame, text=group)
            if group == "キャッシュ":
                self._build_cache_tab(frame, current)
            else:
                self._build_group(frame, group, current)

        footer = ttk.Frame(outer)
        footer.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        footer.columnconfigure(1, weight=1)
        # **「今のタブだけ」戻せるようにする。** 全部を一度に戻すボタンしか無いと、
        # 1 項目だけ試して戻したいときに他のタブの調整まで巻き添えになる。
        ttk.Button(
            footer, text="このタブを既定に戻す", command=self._reset_current_tab
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(footer, text="キャンセル", command=self.destroy).grid(row=0, column=2)
        ttk.Button(footer, text="OK", command=self._accept).grid(
            row=0, column=3, padx=(8, 0)
        )

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.focus_set()

    # --- 表からタブを組む ---------------------------------------------------

    def _build_group(self, parent, group: str, current: dict) -> None:
        row = 0
        for setting in preferences.in_group(group):
            value = current.get(setting.key, setting.default)
            if setting.kind == "bool":
                variable = tk.BooleanVar(value=bool(value))
                ttk.Checkbutton(parent, text=setting.label, variable=variable).grid(
                    row=row, column=0, columnspan=2, sticky="w"
                )
            elif setting.kind == "choice":
                variable = tk.StringVar(value=self._choice_label(setting, value))
                ttk.Label(parent, text=setting.label).grid(row=row, column=0, sticky="w")
                ttk.Combobox(
                    parent,
                    textvariable=variable,
                    state="readonly",
                    width=22,
                    values=[label for _value, label in setting.choices],
                ).grid(row=row, column=1, sticky="w", padx=(12, 0))
            else:
                text = f"{int(value)}" if setting.kind == "int" else f"{float(value):g}"
                variable = tk.StringVar(value=text)
                ttk.Label(parent, text=setting.label).grid(row=row, column=0, sticky="w")
                box = ttk.Frame(parent)
                box.grid(row=row, column=1, sticky="w", padx=(12, 0))
                ttk.Entry(box, textvariable=variable, width=ENTRY_WIDTH).grid(row=0, column=0)
                if setting.unit:
                    ttk.Label(box, text=setting.unit).grid(row=0, column=1, padx=(4, 0))
                ttk.Label(box, text=self._range_text(setting), foreground="#666").grid(
                    row=0, column=2, padx=(10, 0)
                )
            self._variables[setting.key] = (setting, variable)
            row += 1

            if setting.hint:
                ttk.Label(
                    parent, text=setting.hint, foreground="#666", wraplength=620,
                    justify="left",
                ).grid(row=row, column=0, columnspan=2, sticky="w", padx=(22, 0))
                row += 1
            ttk.Frame(parent, height=8).grid(row=row, column=0)
            row += 1

    @staticmethod
    def _choice_label(setting, value) -> str:
        for candidate, label in setting.choices:
            if candidate == value:
                return label
        return setting.choices[0][1] if setting.choices else ""

    @staticmethod
    def _range_text(setting) -> str:
        if setting.minimum is None or setting.maximum is None:
            return ""
        low = setting.minimum
        high = setting.maximum
        if setting.kind == "int":
            return f"（{int(low)}〜{int(high)}）"
        return f"（{low:g}〜{high:g}）"

    # --- キャッシュのタブ ---------------------------------------------------

    def _build_cache_tab(self, parent, current: dict) -> None:
        """ここだけは表ではなく**実物**を見せる。

        「波形画像を残す枚数」を数字で決めさせるより、**今どれだけ溜まっていて
        どこにあるか**が見えるほうが役に立つ。
        """
        self._build_group(parent, "キャッシュ", current)

        row = parent.grid_size()[1]
        ttk.Separator(parent, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=(4, 10)
        )
        row += 1

        ttk.Label(parent, text="今たまっているもの:").grid(
            row=row, column=0, columnspan=2, sticky="w"
        )
        row += 1

        columns = ("place", "files", "size")
        self.cache_list = ttk.Treeview(parent, columns=columns, show="headings", height=6)
        for column, heading, width, anchor in (
            ("place", "場所", 220, "w"),
            ("files", "ファイル数", 100, "e"),
            ("size", "大きさ", 110, "e"),
        ):
            self.cache_list.heading(column, text=heading)
            self.cache_list.column(column, width=width, anchor=anchor)
        self.cache_list.grid(row=row, column=0, columnspan=2, sticky="ew")
        self.cache_list.bind("<<TreeviewSelect>>", lambda _e: self._show_cache_hint())
        row += 1

        self.cache_hint = ttk.Label(
            parent, text="", foreground="#666", wraplength=620, justify="left"
        )
        self.cache_hint.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 0))
        row += 1

        buttons = ttk.Frame(parent)
        buttons.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(buttons, text="選んだものを空にする", command=self._clear_selected).grid(
            row=0, column=0
        )
        ttk.Button(buttons, text="数え直す", command=self._refresh_cache).grid(
            row=0, column=1, padx=(8, 0)
        )
        self.cache_total = ttk.Label(buttons, text="")
        self.cache_total.grid(row=0, column=2, padx=(16, 0))

        self._refresh_cache()

    def _refresh_cache(self) -> None:
        self._cache_entries = cachetools.survey()
        self.cache_list.delete(*self.cache_list.get_children())
        total = 0
        for index, entry in enumerate(self._cache_entries):
            total += entry.size
            label = entry.label if entry.rebuildable else f"{entry.label}（消せません）"
            self.cache_list.insert(
                "", "end", iid=str(index),
                values=(label, f"{entry.files:,}", builder.format_size(entry.size)),
            )
        self.cache_total.configure(text=f"合計 {builder.format_size(total)}")
        self._show_cache_hint()

    def _selected_cache(self):
        selection = self.cache_list.selection()
        if not selection:
            return None
        return self._cache_entries[int(selection[0])]

    def _show_cache_hint(self) -> None:
        entry = self._selected_cache()
        if entry is None:
            self.cache_hint.configure(text="行を選ぶと、それが何なのかを出します。")
            return
        self.cache_hint.configure(text=f"{entry.hint}\n{entry.path}")

    def _clear_selected(self) -> None:
        entry = self._selected_cache()
        if entry is None:
            messagebox.showinfo("選ばれていません", "空にするものを選んでください。", parent=self)
            return
        if not entry.rebuildable:
            messagebox.showinfo("ここからは消せません", entry.hint, parent=self)
            return
        if entry.files == 0:
            messagebox.showinfo("空です", f"「{entry.label}」には何もありません。", parent=self)
            return
        if not messagebox.askyesno(
            "空にしますか",
            f"「{entry.label}」の {entry.files:,} ファイル"
            f"（{builder.format_size(entry.size)}）を消します。\n\n"
            f"{entry.hint}\n\n続けますか？",
            parent=self,
        ):
            return
        removed, freed = cachetools.clear(entry.key)
        self._refresh_cache()
        messagebox.showinfo(
            "空にしました",
            f"{removed:,} ファイル / {builder.format_size(freed)} を消しました。",
            parent=self,
        )

    # --- 保存 ----------------------------------------------------------------

    def _reset_current_tab(self) -> None:
        index = self.tabs.index(self.tabs.select())
        group = preferences.GROUPS[index]
        if not messagebox.askyesno(
            "既定に戻しますか", f"「{group}」の設定を既定に戻します。", parent=self
        ):
            return
        values = preferences.reset(group)
        self._pull(values)

    def _pull(self, values: dict) -> None:
        """`values` の中身を画面へ戻す。"""
        for key, (setting, variable) in self._variables.items():
            value = values.get(key, setting.default)
            if setting.kind == "bool":
                variable.set(bool(value))
            elif setting.kind == "choice":
                variable.set(self._choice_label(setting, value))
            elif setting.kind == "int":
                variable.set(f"{int(value)}")
            else:
                variable.set(f"{float(value):g}")

    def collect(self) -> dict:
        """画面の値を設定の形にする。

        **読めない値は弾かずに、その項目の既定へ倒す**（`Setting.coerce` が丸める）。
        1 文字打ち間違えただけで OK が押せなくなるより、丸めて見せるほうがよい。
        """
        values = {}
        for key, (setting, variable) in self._variables.items():
            raw = variable.get()
            if setting.kind == "choice":
                raw = next(
                    (value for value, label in setting.choices if label == raw),
                    setting.default,
                )
            values[key] = setting.coerce(raw)
        return values

    def _accept(self) -> None:
        values = self.collect()
        preferences.save(values)
        self.saved = True
        self.destroy()


def open_preferences(master) -> bool:
    """設定画面を開く。何か保存されたら True。"""
    window = PreferencesWindow(master)
    master.wait_window(window)
    return window.saved
