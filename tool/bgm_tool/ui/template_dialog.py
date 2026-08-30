# -*- coding: utf-8 -*-
"""プロジェクトの雛形（テンプレート）の画面。

中身は `templates_store.py`。ここは出し方だけを持つ。

**曲は入らない**ので、「適用」は既存の曲を一切触らない。触るのは
カテゴリの追加とプロジェクト全体の音声設定だけ。取り消せる操作しか無いので
確認は 1 回で足りる（カテゴリを消す操作は入れていない）。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .. import audio, builder, templates_store
from . import screens


def _describe(template) -> str:
    quality = dict((key, label) for key, label, _q, _k in audio.QUALITY_CHOICES).get(
        template.audio_quality, template.audio_quality
    )
    step = dict((key, label) for key, label, _s in builder.VOLUME_STEP_CHOICES).get(
        template.volume_step, template.volume_step
    )
    lines = [
        f"カテゴリ（{len(template.categories)}）: "
        + ("／".join(template.categories) if template.categories else "なし"),
        "",
        f"音量をそろえる: {'する' if template.normalize_loudness else 'しない'}",
        f"モノラルにする: {'する' if template.mono else 'しない'}",
        f"音質: {quality}",
        f"前後の無音を切る: {'する' if template.trim_silence else 'しない'}",
        f"音量の刻み: {step}",
    ]
    if template.tags:
        lines += ["", f"よく使うタグ: {' '.join(template.tags)}"]
    if template.created_at:
        lines += ["", f"作成: {template.created_at.replace('T', ' ')}"]
    return "\n".join(lines)


def open_templates(master, db, addon) -> bool:
    """雛形の窓を出す。プロジェクトへ適用したら True を返す（呼び出し側が読み直す）。"""
    dialog = tk.Toplevel(master)
    dialog.title("プロジェクトの雛形")
    dialog.geometry("760x520")
    dialog.minsize(600, 400)
    dialog.transient(master)
    screens.keep_on_screen(dialog, "760x520")

    outer = ttk.Frame(dialog, padding=10)
    outer.grid(row=0, column=0, sticky="nsew")
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(0, weight=1)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(1, weight=1)

    ttk.Label(
        outer,
        text=(
            "「いつもこの構成で作る」を雛形にしておけます（曲は入りません）。\n"
            "適用すると、足りないカテゴリを作って音声設定をそろえます。既にある曲は触りません。"
        ),
        foreground="#666",
        justify="left",
    ).grid(row=0, column=0, columnspan=2, sticky="w")

    body = ttk.Panedwindow(outer, orient="horizontal")
    body.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))

    left = ttk.LabelFrame(body, text="保存してある雛形", padding=8)
    left.columnconfigure(0, weight=1)
    left.rowconfigure(0, weight=1)
    body.add(left, weight=1)

    listing = tk.Listbox(left, height=16, exportselection=False)
    listing.grid(row=0, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(left, orient="vertical", command=listing.yview)
    scrollbar.grid(row=0, column=1, sticky="ns")
    listing.configure(yscrollcommand=scrollbar.set)

    right = ttk.LabelFrame(body, text="中身", padding=8)
    right.columnconfigure(0, weight=1)
    right.rowconfigure(0, weight=1)
    body.add(right, weight=2)

    detail = tk.Text(right, wrap="word", height=16, state="disabled")
    detail.grid(row=0, column=0, sticky="nsew")

    state = {"templates": [], "applied": False}

    def write_detail(text: str) -> None:
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", text)
        detail.configure(state="disabled")

    def selected():
        selection = listing.curselection()
        if not selection:
            return None
        index = selection[0]
        if index >= len(state["templates"]):
            return None
        return state["templates"][index]

    def on_select(_event=None) -> None:
        template = selected()
        write_detail(_describe(template) if template else "")

    listing.bind("<<ListboxSelect>>", on_select)

    def reload_listing(select_name: str = "") -> None:
        state["templates"] = templates_store.listing()
        listing.delete(0, "end")
        for template in state["templates"]:
            listing.insert("end", template.name)
        if not state["templates"]:
            write_detail(
                "雛形がまだありません。\n\n"
                "「今のプロジェクトを雛形にする」で、\n"
                "カテゴリ構成と音声設定を保存できます。"
            )
            return
        index = next(
            (i for i, t in enumerate(state["templates"]) if t.name == select_name), 0
        )
        listing.selection_clear(0, "end")
        listing.selection_set(index)
        on_select()

    footer = ttk.Frame(outer)
    footer.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))

    def save_current() -> None:
        name = simpledialog.askstring(
            "今のプロジェクトを雛形にする",
            "雛形の名前を入力してください。\n（同じ名前があれば上書きします）",
            initialvalue=addon.name,
            parent=dialog,
        )
        if not name:
            return
        current = db.load_addon(addon.id)
        template = templates_store.from_addon(current, name)
        try:
            templates_store.save(template)
        except ValueError as err:
            messagebox.showerror("保存できません", str(err), parent=dialog)
            return
        reload_listing(select_name=template.name)

    def apply_selected() -> None:
        template = selected()
        if template is None:
            return
        current = db.load_addon(addon.id)
        missing = [
            name
            for name in template.categories
            if name not in {category.name for category in current.categories}
        ]
        if not messagebox.askyesno(
            "雛形を適用",
            f"「{template.name}」をこのプロジェクトへ適用します。\n\n"
            f"・カテゴリを {len(missing)} 個追加します"
            + (f"（{'／'.join(missing)}）" if missing else "")
            + "\n・音声設定をこの雛形の値にそろえます\n"
            "・曲には一切触れません\n\nよろしいですか？",
            parent=dialog,
        ):
            return
        report = templates_store.apply(db, current, template)
        state["applied"] = True
        messagebox.showinfo(
            "適用しました",
            f"カテゴリを {len(report.created_categories)} 個追加しました。"
            + (
                f"\n（既にあった {len(report.skipped_categories)} 個はそのままです）"
                if report.skipped_categories
                else ""
            ),
            parent=dialog,
        )

    def delete_selected() -> None:
        template = selected()
        if template is None:
            return
        if not messagebox.askyesno(
            "雛形の削除", f"「{template.name}」を削除します。よろしいですか？", parent=dialog
        ):
            return
        templates_store.delete(template.name)
        reload_listing()

    ttk.Button(footer, text="今のプロジェクトを雛形にする", command=save_current).grid(
        row=0, column=0
    )
    ttk.Button(footer, text="選んだ雛形を適用", command=apply_selected).grid(
        row=0, column=1, padx=(8, 0)
    )
    ttk.Button(footer, text="削除", command=delete_selected).grid(row=0, column=2, padx=(8, 0))
    ttk.Button(footer, text="閉じる", command=dialog.destroy).grid(row=0, column=3, padx=(20, 0))

    reload_listing()
    master.wait_window(dialog)
    return state["applied"]
