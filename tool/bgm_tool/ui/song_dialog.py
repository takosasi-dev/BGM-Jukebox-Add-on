# -*- coding: utf-8 -*-
"""曲の追加・編集ダイアログ（FR-4 / FR-10）。

Q-1 の「volume / loop を UI でどこまで露出するか」は、
基本フローをシンプルに保つため既定では折りたたみ、「詳細設定」を開いたときだけ
出す形にした。既定値（loop=false / volume=1.0）のままなら触る必要がない。
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from .. import audio, builder, settings as settings_module
from .. import db as db_module
from ..db import Database
from ..limits import SUPPORTED_AUDIO_EXTENSIONS, LimitError
from ..models import Addon, Song

_FILE_TYPES = [
    ("対応音声ファイル", " ".join(f"*{ext}" for ext in SUPPORTED_AUDIO_EXTENSIONS)),
    ("すべてのファイル", "*.*"),
]


class SongDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        db: Database,
        addon: Addon,
        song: Optional[Song] = None,
        default_category_id: Optional[int] = None,
        source_path: Optional[Path] = None,
    ):
        super().__init__(master)
        self.db = db
        self.addon = addon
        self.song = song
        self.saved = False

        self._source_path: Optional[Path] = Path(song.source_file_path) if song else None
        self._duration: float = song.duration_seconds if song else 0.0
        self._replace_audio = False

        self.title("曲を編集" if song else "曲を追加")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        frame = ttk.Frame(self, padding=16)
        frame.grid(sticky="nsew")

        # --- 音声ファイル ---
        ttk.Label(frame, text="音声ファイル").grid(row=0, column=0, sticky="w")
        self.file_var = tk.StringVar(value=str(self._source_path) if self._source_path else "")
        file_entry = ttk.Entry(frame, textvariable=self.file_var, width=52, state="readonly")
        file_entry.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        ttk.Button(frame, text="参照…", command=self._browse).grid(row=1, column=1, padx=(8, 0), pady=(2, 0))

        self.status_var = tk.StringVar(value="")
        ttk.Label(frame, textvariable=self.status_var, foreground="#555").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )
        if song:
            self.status_var.set(f"長さ: {self._format_duration(self._duration)}（差し替える場合のみ参照）")

        # --- 表示名 ---
        ttk.Label(frame, text="表示名（Minecraft のメニューに出る名前）").grid(
            row=3, column=0, sticky="w", pady=(12, 0)
        )
        self.name_var = tk.StringVar(value=song.display_name if song else "")
        name_entry = ttk.Entry(frame, textvariable=self.name_var, width=52)
        name_entry.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        # --- カテゴリ ---
        ttk.Label(frame, text="所属カテゴリ").grid(row=5, column=0, sticky="w", pady=(12, 0))
        self._categories = list(addon.categories)
        self.category_var = tk.StringVar()
        self.category_combo = ttk.Combobox(
            frame,
            textvariable=self.category_var,
            values=[c.name for c in self._categories],
            state="readonly",
            width=49,
        )
        self.category_combo.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        target_id = song.category_id if song else default_category_id
        index = next(
            (i for i, c in enumerate(self._categories) if c.id == target_id),
            0 if self._categories else -1,
        )
        if index >= 0:
            self.category_combo.current(index)

        # --- 詳細設定 ---
        self.show_advanced = tk.BooleanVar(value=bool(song and (song.loop or song.volume != 1.0)))
        ttk.Checkbutton(
            frame,
            text="詳細設定（ループ・音量）",
            variable=self.show_advanced,
            command=self._toggle_advanced,
        ).grid(row=7, column=0, sticky="w", pady=(12, 0))

        self.advanced = ttk.Frame(frame, padding=(16, 4, 0, 0))
        self.loop_var = tk.BooleanVar(value=bool(song.loop) if song else False)
        ttk.Checkbutton(self.advanced, text="ループ再生する", variable=self.loop_var).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(self.advanced, text="音量 (0.0〜1.0)").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.volume_var = tk.StringVar(value=f"{song.volume:.2f}" if song else "1.00")
        ttk.Spinbox(
            self.advanced,
            from_=0.0,
            to=1.0,
            increment=0.05,
            format="%.2f",
            textvariable=self.volume_var,
            width=8,
        ).grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(6, 0))
        self.advanced.grid(row=8, column=0, columnspan=2, sticky="ew")
        self._toggle_advanced()

        # --- ボタン ---
        buttons = ttk.Frame(frame)
        buttons.grid(row=9, column=0, columnspan=2, sticky="e", pady=(16, 0))
        self.ok_button = ttk.Button(buttons, text="保存" if song else "追加", command=self._save)
        self.ok_button.grid(row=0, column=0, padx=(0, 8))
        ttk.Button(buttons, text="キャンセル", command=self.destroy).grid(row=0, column=1)

        frame.columnconfigure(0, weight=1)
        name_entry.focus_set()
        self.transient(master)
        self.grab_set()

        # 呼び出し側でファイルが決まっている場合（選択済み・ドロップ済み）は先に取り込む
        if song is None and source_path is not None:
            self.after(1, lambda: self._accept_source(Path(source_path)))

    # --- 補助 ---------------------------------------------------------------

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total = int(round(seconds))
        return f"{total // 60}:{total % 60:02d}"

    def _toggle_advanced(self) -> None:
        if self.show_advanced.get():
            self.advanced.grid()
        else:
            self.advanced.grid_remove()

    def _browse(self) -> None:
        app_settings = settings_module.load()
        initial = app_settings.get("last_source_dir") or str(Path.home())
        chosen = filedialog.askopenfilename(
            parent=self, title="音声ファイルを選択", filetypes=_FILE_TYPES, initialdir=initial
        )
        if not chosen:
            return
        if self._accept_source(Path(chosen)):
            app_settings["last_source_dir"] = str(Path(chosen).parent)
            settings_module.save(app_settings)

    def _accept_source(self, path: Path) -> bool:
        """選ばれた音声ファイルを受け付けて、長さを表示する。"""
        if path.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
            messagebox.showerror(
                "対応していない形式です",
                "対応形式は mp3 / wav / ogg / flac です。\n"
                f"選択したファイル: {path.name}",
                parent=self,
            )
            return False

        self.status_var.set("長さを調べています…")
        self.update_idletasks()
        try:
            duration = audio.probe_duration(path)
        except audio.AudioError as err:
            self.status_var.set("")
            messagebox.showerror("音声を読み取れません", str(err), parent=self)
            return False

        self._source_path = path
        self._duration = duration
        self._replace_audio = True
        self.file_var.set(str(path))
        self.status_var.set(f"長さ: {self._format_duration(duration)}")

        if not self.name_var.get().strip():
            self.name_var.set(path.stem)
        return True

    def _selected_category_id(self) -> Optional[int]:
        index = self.category_combo.current()
        if index < 0 or index >= len(self._categories):
            return None
        return self._categories[index].id

    def _parse_volume(self) -> float:
        try:
            volume = float(self.volume_var.get())
        except ValueError:
            raise ValueError("音量は数値で入力してください。") from None
        if not 0.0 <= volume <= 1.0:
            raise ValueError("音量は 0.0〜1.0 で指定してください。")
        return volume

    # --- 保存 ---------------------------------------------------------------

    def _save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("入力エラー", "表示名を入力してください。", parent=self)
            return
        category_id = self._selected_category_id()
        if category_id is None:
            messagebox.showerror("入力エラー", "カテゴリを選んでください。", parent=self)
            return
        try:
            volume = self._parse_volume()
        except ValueError as err:
            messagebox.showerror("入力エラー", str(err), parent=self)
            return

        if self.song is None:
            self._create(name, category_id, volume)
        else:
            self._update(name, category_id, volume)

    def _create(self, name: str, category_id: int, volume: float) -> None:
        if self._source_path is None:
            messagebox.showerror("入力エラー", "音声ファイルを選んでください。", parent=self)
            return

        try:
            song = self.db.add_song(
                category_id=category_id,
                display_name=name,
                source_file_path=str(self._source_path),
                duration_seconds=self._duration,
                loop=self.loop_var.get(),
                volume=volume,
            )
        except (LimitError, ValueError) as err:
            # FR-7 / AC-4: 上限を超える追加はここで拒否する。
            messagebox.showerror("追加できません", str(err), parent=self)
            return

        self._import_audio(song)

    def _update(self, name: str, category_id: int, volume: float) -> None:
        try:
            self.db.update_song(
                self.song.id,
                display_name=name,
                category_id=category_id,
                loop=self.loop_var.get(),
                volume=volume,
            )
        except (LimitError, ValueError) as err:
            messagebox.showerror("保存できません", str(err), parent=self)
            return

        if self._replace_audio and self._source_path is not None:
            # 取り込み時の元ファイルの姿（更新時刻・サイズ）も一緒に控える。
            # これが無いと「元ファイルを更新」が差し替えを検出できない。
            mtime, size = db_module.source_stat(self._source_path)
            self.db.set_song_source(
                self.song.id, str(self._source_path), self._duration, mtime, size
            )
            song = self.db.get_song(self.song.id)
            self._import_audio(song, rollback_on_error=False)
            return

        self.saved = True
        self.destroy()

    def _import_audio(self, song: Song, rollback_on_error: bool = True) -> None:
        """変換して .ogg をプロジェクトフォルダへ保管する（6.1）。"""
        self.ok_button.state(["disabled"])
        self.status_var.set("音声を変換しています…")
        self.update_idletasks()
        try:
            duration = builder.import_song_audio(self.addon, song.slug, Path(song.source_file_path))
        except audio.AudioError as err:
            if rollback_on_error:
                self.db.delete_song(song.id)
            self.ok_button.state(["!disabled"])
            self.status_var.set("")
            messagebox.showerror("変換に失敗しました", str(err), parent=self)
            return

        self.db.conn.execute(
            "UPDATE songs SET duration_seconds = ? WHERE id = ?", (duration, song.id)
        )
        self.db.conn.commit()
        self.saved = True
        self.destroy()


def add_song(master, db, addon, default_category_id=None, source_path=None) -> bool:
    dialog = SongDialog(
        master,
        db,
        addon,
        default_category_id=default_category_id,
        source_path=source_path,
    )
    master.wait_window(dialog)
    return dialog.saved


def edit_song(master, db, addon, song) -> bool:
    dialog = SongDialog(master, db, addon, song=song)
    master.wait_window(dialog)
    return dialog.saved
