# -*- coding: utf-8 -*-
"""メインウィンドウ。カテゴリと曲の編集、そして「生成」ボタン。"""

from __future__ import annotations

import os
import queue
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import List, Optional

from .. import (
    analytics,
    audio,
    builder,
    bulk,
    db as db_module,
    paths,
    preferences,
    prefetch,
    relink,
    settings as settings_module,
    snapshots,
    tags as tags_module,
    templates_store,
)
from ..db import Database
from ..limits import SUPPORTED_AUDIO_EXTENSIONS, LimitError
from ..models import Addon
from . import (
    album_preview,
    dashboard,
    folder_scan_dialog,
    history_dialog,
    preferences_dialog,
    song_dialog,
    template_dialog,
    waveform_editor,
)
from .startup import StartupFrame, choose_project

try:  # ドラッグ&ドロップ（Tkinter 単体では出来ないので外部ライブラリ）
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAS_DND = True
except ImportError:  # pragma: no cover - ライブラリ未導入でも動くようにする
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False

_FILE_TYPES = [
    ("対応音声ファイル", " ".join(f"*{ext}" for ext in SUPPORTED_AUDIO_EXTENSIONS)),
    ("すべてのファイル", "*.*"),
]

#: バージョンの上げ幅。既定は patch なので、普段は触らなくてよい。
BUMP_LABELS = {
    "patch": "パッチ（修正・曲の差し替え）",
    "minor": "マイナー（曲の追加）",
    "major": "メジャー（大きな更新）",
}
BUMP_KEYS = {label: key for key, label in BUMP_LABELS.items()}

QUALITY_LABEL_BY_KEY = {key: label for key, label, _q, _kbps in audio.QUALITY_CHOICES}
QUALITY_KEY_BY_LABEL = {label: key for key, label, _q, _kbps in audio.QUALITY_CHOICES}

VOLUME_STEP_LABEL_BY_KEY = {key: label for key, label, _s in builder.VOLUME_STEP_CHOICES}
VOLUME_STEP_KEY_BY_LABEL = {label: key for key, label, _s in builder.VOLUME_STEP_CHOICES}

#: タグの絞り込みで「絞らない」を表す表示。空文字にすると
#: 「選んでいない」のか「絞っていない」のか読めないので、言葉で置く。
ALL_TAGS_LABEL = "（すべて）"


class MainWindow(ttk.Frame):
    def __init__(self, root: tk.Tk, db: Database, addon: Addon):
        super().__init__(root, padding=12)
        self.root = root
        self.db = db
        self.addon = addon
        self.settings = settings_module.load()
        self._queue: "queue.Queue" = queue.Queue()
        self._busy = False
        self._poll_after_id: Optional[str] = None
        #: 「音の設定をコピー」で覚えたコピー元の曲 id。
        self._settings_clipboard: Optional[int] = None

        self.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        self._build_header()
        self._build_lists()
        self._build_footer()

        self.reload()
        self._poll_queue()

    # --- 画面の組み立て -----------------------------------------------------

    def _build_header(self) -> None:
        header = ttk.Frame(self)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)

        ttk.Label(header, text="アドオン名:").grid(row=0, column=0, sticky="w")
        self.title_var = tk.StringVar()
        ttk.Label(header, textvariable=self.title_var, font=("", 11, "bold")).grid(
            row=0, column=1, sticky="w", padx=(6, 0)
        )
        ttk.Button(header, text="名前を変更", command=self._rename_addon).grid(row=0, column=2, padx=4)
        # 外部の編集ソフトで元ファイルを直したあと、ツール側に取り込み直すための入り口。
        ttk.Button(header, text="元ファイルを更新", command=self._reload_sources).grid(
            row=0, column=3, padx=4
        )
        ttk.Button(header, text="別のプロジェクトを開く", command=self._switch_project).grid(
            row=0, column=4
        )

        # 次に出すバージョン。既定の patch のままなら何も触らなくてよい。
        version_row = ttk.Frame(header)
        version_row.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Label(version_row, text="次の生成で上げる桁:").grid(row=0, column=0, sticky="w")
        self.bump_var = tk.StringVar()
        self.bump_combo = ttk.Combobox(
            version_row,
            textvariable=self.bump_var,
            state="readonly",
            width=22,
            values=list(BUMP_LABELS.values()),
        )
        self.bump_combo.grid(row=0, column=1, padx=(6, 0))
        self.bump_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_bump_changed())
        self.next_version_var = tk.StringVar()
        ttk.Label(version_row, textvariable=self.next_version_var, foreground="#0a6").grid(
            row=0, column=2, padx=(10, 0)
        )
        # 削除した曲や消したプロジェクトの音声が残り続けるので、明示的に掃除できるようにする。
        ttk.Button(
            version_row, text="使っていない音声を整理", command=self._cleanup_unused
        ).grid(row=0, column=3, padx=(20, 0))
        ttk.Button(
            version_row, text="以前の状態に戻す", command=self._restore_backup
        ).grid(row=0, column=4, padx=(8, 0))
        # 設定は音源エディタからも開けるが、キャッシュと生成の項目はこちらの
        # 作業に関わるもの。エディタを開かないと触れないのは筋が悪い。
        ttk.Button(version_row, text="設定…", command=self._open_preferences).grid(
            row=0, column=5, padx=(8, 0)
        )

        # --- 見渡す・雛形・履歴 ---
        #
        # 曲の操作とは性質が違う（プロジェクト全体を見る／作業の前後に使う）ので
        # 行を分ける。混ぜると曲のボタン列が長くなって押し間違える。
        tools_row = ttk.Frame(header)
        tools_row.grid(row=2, column=0, columnspan=5, sticky="w", pady=(6, 0))
        for index, (label, command) in enumerate(
            (
                ("📊 全体を見渡す", self._open_dashboard),
                ("▶ 通しで試聴", self._open_album_preview),
                ("🕘 変更履歴", self._open_history),
                ("📁 雛形", self._open_templates),
            )
        ):
            ttk.Button(tools_row, text=label, command=command).grid(
                row=0, column=index, padx=(0 if index == 0 else 6, 0)
            )

    # --- 見渡す・通し聴き・履歴・雛形 ---------------------------------------

    def _open_dashboard(self) -> None:
        """ラウドネスの分布とサイズの内訳。**二重に開かせない**（同じ数字の窓が
        2 つ出ても得が無く、片方だけ古い数字を出し続けることになる）。"""
        existing = getattr(self, "_dashboard", None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.refresh()
            return
        self._dashboard = dashboard.DashboardWindow(
            self, self.db, self.addon, on_close=lambda: setattr(self, "_dashboard", None)
        )

    def _open_album_preview(self) -> None:
        """通しで試聴する窓。こちらも二重に開かせない（2 つ鳴ると混ざる）。"""
        existing = getattr(self, "_album", None)
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            return
        self._album = album_preview.AlbumPreviewWindow(
            self, self.db, self.addon, on_close=lambda: setattr(self, "_album", None)
        )

    def _open_history(self) -> None:
        history_dialog.open_history(self, self.db, self.addon)

    def _open_templates(self) -> None:
        if template_dialog.open_templates(self, self.db, self.addon):
            self.reload()
            self._append_log("雛形を適用しました。")

    def _open_preferences(self) -> None:
        """設定の画面。**プロジェクトの中身は何も変えない。**"""
        if preferences_dialog.open_preferences(self):
            # キャッシュを空にした直後は、タイトルの見積りが古い数字のまま残る
            # （実測ぶんが消えて見込みに変わる）。読み直して合わせる。
            self.reload()
            self._append_log("設定を保存しました。")

    def _build_lists(self) -> None:
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.grid(row=1, column=0, sticky="nsew", pady=(12, 0))

        # --- カテゴリ ---
        category_box = ttk.LabelFrame(panes, text="カテゴリ", padding=8)
        category_box.columnconfigure(0, weight=1)
        category_box.rowconfigure(0, weight=1)
        self.category_list = tk.Listbox(category_box, exportselection=False, width=26, height=16)
        self.category_list.grid(row=0, column=0, sticky="nsew")
        self.category_list.bind("<<ListboxSelect>>", lambda _e: self._reload_songs())

        category_buttons = ttk.Frame(category_box)
        category_buttons.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        for index, (label, command) in enumerate(
            (
                ("追加", self._add_category),
                ("名前変更", self._rename_category),
                ("削除", self._delete_category),
                ("↑", lambda: self._move_category(-1)),
                ("↓", lambda: self._move_category(1)),
            )
        ):
            ttk.Button(category_buttons, text=label, width=6, command=command).grid(
                row=0, column=index, padx=1
            )

        # フォルダごとの取り込みと並べ替えは行を分ける（誤爆しやすいので）。
        bulk_row = ttk.Frame(category_box)
        bulk_row.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(
            bulk_row, text="フォルダごと追加", command=self._add_folder
        ).grid(row=0, column=0, sticky="w")
        ttk.Button(
            bulk_row, text="曲を並べ替え", command=self._sort_songs
        ).grid(row=0, column=1, padx=(6, 0))
        # 素材フォルダを動かすと 50 曲が一斉に迷子になる。1 曲ずつ選び直させない。
        ttk.Button(
            bulk_row, text="元ファイルを探し直す", command=self._relink_sources
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        panes.add(category_box, weight=1)

        # --- 曲 ---
        song_box = ttk.LabelFrame(panes, text="曲", padding=8)
        song_box.columnconfigure(0, weight=1)
        song_box.rowconfigure(0, weight=1)

        # --- 絞り込み ---
        #
        # **カテゴリとは別の軸で探せるようにする。** カテゴリはゲーム内のメニューの
        # 並びを決めるものなので、作業用の分類には使えない（分けるとメニューが荒れる）。
        # 名前とタグの両方でその場で絞る。**DB は引き直さない**（数十〜千曲なら
        # 手元で絞るほうが速いし、絞り込みが編集扱いにならない）。
        filter_row = ttk.Frame(song_box)
        filter_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(filter_row, text="絞り込み:").grid(row=0, column=0, sticky="w")
        self.filter_var = tk.StringVar()
        filter_entry = ttk.Entry(filter_row, textvariable=self.filter_var, width=18)
        filter_entry.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.filter_var.trace_add("write", lambda *_a: self._reload_songs())
        ttk.Label(filter_row, text="タグ:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.tag_filter_var = tk.StringVar(value=ALL_TAGS_LABEL)
        self.tag_filter = ttk.Combobox(
            filter_row, textvariable=self.tag_filter_var, state="readonly", width=18, values=[]
        )
        self.tag_filter.grid(row=0, column=3, sticky="w", padx=(6, 0))
        self.tag_filter.bind("<<ComboboxSelected>>", lambda _e: self._reload_songs())
        ttk.Button(filter_row, text="タグを付ける…", command=self._edit_song_tags).grid(
            row=0, column=4, padx=(12, 0)
        )
        ttk.Button(filter_row, text="解除", width=5, command=self._clear_filter).grid(
            row=0, column=5, padx=(6, 0)
        )
        self.filter_note = ttk.Label(filter_row, text="", foreground="#666")
        self.filter_note.grid(row=0, column=6, sticky="w", padx=(12, 0))

        columns = ("name", "tags", "duration", "loop", "volume", "edited", "loudness")
        # 音づくりをまとめて配れるように複数選択できるようにする。
        self.song_list = ttk.Treeview(
            song_box, columns=columns, show="headings", height=16, selectmode="extended"
        )
        for column, heading, width, anchor in (
            ("name", "表示名", 200, "w"),
            ("tags", "タグ", 110, "w"),
            ("duration", "長さ", 70, "e"),
            ("loop", "ループ", 60, "center"),
            ("volume", "音量", 60, "e"),
            # 波形編集が入っているか。入れた本人でも一覧で見えないと忘れる。
            # イントロ（イ）と歌詞（詞）も同じ列に出すので、そのぶん広げてある。
            ("edited", "編集", 84, "center"),
            # 素材そのものの大きさ。正規化を掛ける前に「どれが浮いているか」を見る。
            ("loudness", "LUFS", 70, "e"),
        ):
            self.song_list.heading(column, text=heading)
            self.song_list.column(column, width=width, anchor=anchor)
        self.song_list.grid(row=0, column=0, sticky="nsew")
        self.song_list.bind("<Double-1>", lambda _e: self._edit_song())
        # 選んでいる曲が変わったら、そこから先に描き直す（順番だけ変える）。
        self.song_list.bind("<<TreeviewSelect>>", lambda _e: self._schedule_prefetch())
        # 他の曲から浮いている曲は色で分かるようにする（数字を見比べさせない）。
        self.song_list.tag_configure("loud_outlier", foreground="#b45309")

        scrollbar = ttk.Scrollbar(song_box, orient="vertical", command=self.song_list.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.song_list.configure(yscrollcommand=scrollbar.set)

        hint = (
            "曲はここに音声ファイルをドラッグ&ドロップでも追加できます"
            if HAS_DND
            else "「曲を追加」で複数ファイルをまとめて選べます"
        )
        ttk.Label(song_box, text=hint, foreground="#666").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(6, 0)
        )

        song_buttons = ttk.Frame(song_box)
        song_buttons.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for index, (label, command, width) in enumerate(
            (
                ("曲を追加", self._add_songs, 9),
                ("フォルダから選んで追加", self._add_from_folder_checklist, 20),
                ("編集", self._edit_song, 7),
                ("波形編集", self._edit_waveform, 9),
                ("音量を測る", self._measure_loudness, 11),
                ("試聴", self._preview_song, 7),
                ("削除", self._delete_song, 7),
                ("↑", lambda: self._move_song(-1), 4),
                ("↓", lambda: self._move_song(1), 4),
            )
        ):
            ttk.Button(song_buttons, text=label, width=width, command=command).grid(
                row=0, column=index, padx=1
            )

        # 音づくりを配るぶんは行を分ける（並びの操作と混ざると押し間違える）。
        copy_row = ttk.Frame(song_box)
        copy_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(copy_row, text="音の設定をコピー", command=self._copy_song_settings).grid(
            row=0, column=0
        )
        ttk.Button(
            copy_row, text="選んだ曲に貼り付け", command=self._paste_song_settings
        ).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(
            copy_row, text="音量を自動でそろえる", command=self._match_loudness
        ).grid(row=0, column=2, padx=(18, 0))
        # **曲そのものの複製。** 同じ素材から「ループ版」と「短い版」を作るような
        # ときに、取り込みからやり直させないため（保管ファイルは共有する）。
        ttk.Button(copy_row, text="曲を複製", command=self._duplicate_song).grid(
            row=0, column=3, padx=(18, 0)
        )
        self.clipboard_label = ttk.Label(copy_row, text="", foreground="#666")
        self.clipboard_label.grid(row=0, column=4, sticky="w", padx=(12, 0))
        panes.add(song_box, weight=3)

        self._setup_drop_target()

    def _setup_drop_target(self) -> None:
        if not HAS_DND:
            return
        try:
            self.song_list.drop_target_register(DND_FILES)
            self.song_list.dnd_bind("<<Drop>>", self._on_drop)
        except tk.TclError:  # pragma: no cover - tkdnd が読み込めない環境
            pass

    def _build_footer(self) -> None:
        footer = ttk.Frame(self)
        footer.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        footer.columnconfigure(1, weight=1)

        # --- 音声の加工設定（プロジェクト全体） ---
        options = ttk.Frame(footer)
        options.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        self.normalize_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options,
            text="曲の音量を自動でそろえる（ラウドネス正規化）",
            variable=self.normalize_var,
            command=self._save_audio_options,
        ).grid(row=0, column=0, sticky="w")

        self.mono_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            options,
            text="モノラルにする（ジュークボックス型の距離減衰に必要）",
            variable=self.mono_var,
            command=self._save_audio_options,
        ).grid(row=0, column=1, sticky="w", padx=(20, 0))

        self.trim_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options,
            text="前後の無音を切る（ループの繋ぎ目対策）",
            variable=self.trim_var,
            command=self._save_audio_options,
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        ttk.Label(options, text="音質:").grid(row=0, column=2, sticky="w", padx=(20, 0))
        self.quality_var = tk.StringVar()
        self.quality_combo = ttk.Combobox(
            options,
            textvariable=self.quality_var,
            state="readonly",
            width=20,
            values=[label for _key, label, _q, _kbps in audio.QUALITY_CHOICES],
        )
        self.quality_combo.grid(row=0, column=3, sticky="w", padx=(6, 0))
        self.quality_combo.bind("<<ComboboxSelected>>", lambda _e: self._save_audio_options())

        ttk.Label(options, text="ゲーム内の音量刻み:").grid(
            row=1, column=2, sticky="w", padx=(20, 0), pady=(4, 0)
        )
        self.volume_step_var = tk.StringVar()
        self.volume_step_combo = ttk.Combobox(
            options,
            textvariable=self.volume_step_var,
            state="readonly",
            width=20,
            values=[label for _key, label, _s in builder.VOLUME_STEP_CHOICES],
        )
        self.volume_step_combo.grid(row=1, column=3, sticky="w", padx=(6, 0), pady=(4, 0))
        self.volume_step_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._save_audio_options()
        )

        ttk.Label(
            footer,
            text="※ Minecraft は距離減衰をモノラル音源にしか適用しません。"
            "OFF にするとジュークボックス型がどこでも同じ音量で鳴ります。\n"
            "※ マルチでは全員がパックを受け取り終えるまで曲が鳴らないことがあります。"
            "人数が多い・回線が細いなら音質を下げてパックを軽くしてください。\n"
            "※ 元の音源より高い音質を選んでも音は良くなりません。"
            "素材が 128kbps の mp3 なら 128kbps を選ぶのが無駄がありません。\n"
            "※「試聴」はここの設定を反映した音を鳴らします（変換のぶん少し待ちます）。",
            foreground="#a60",
            justify="left",
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 4))

        # 音量刻みを細かくすると sound_definitions.json の項目数が増える。
        # 音声ファイルは増えないので気づきにくく、数字で見せておく。
        self.sound_event_var = tk.StringVar()
        ttk.Label(footer, textvariable=self.sound_event_var, foreground="#666").grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(0, 8)
        )

        ttk.Label(footer, text="出力先:").grid(row=3, column=0, sticky="w")
        self.output_var = tk.StringVar(value=self.settings.get("output_dir", ""))
        ttk.Entry(footer, textvariable=self.output_var).grid(row=3, column=1, sticky="ew", padx=6)
        ttk.Button(footer, text="参照…", command=self._browse_output).grid(row=3, column=2)

        self.generate_button = ttk.Button(footer, text="生成", command=self._generate, width=14)
        self.generate_button.grid(row=3, column=3, padx=(12, 0))

        self.progress = ttk.Progressbar(footer, mode="determinate")
        self.progress.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(10, 0))

        self.log = tk.Text(footer, height=7, wrap="word", state="disabled")
        self.log.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(8, 0))

    # --- 表示の更新 ---------------------------------------------------------

    def reload(self) -> None:
        self.addon = self.db.load_addon(self.addon.id)
        # **音質を変えたら数字が動くようにしてある。** 作ってあるファイルを
        # 数えるだけだと、「軽量」に下げても次の生成まで表示が変わらず、
        # 何 MB 減るのかを見て決められない（`builder.estimate_pack` を参照）。
        estimate = builder.estimate_pack(self.addon)
        size = builder.format_size(estimate.total)
        if estimate.is_exact:
            size_text = size
        else:
            size_text = f"約 {size}（{estimate.predicted_songs} 曲は見込み）"
        self.title_var.set(
            f"{self.addon.name}  （v{self.addon.version_text}"
            f"{'' if self.addon.generated else ' / 未生成'}"
            f" ・ {len(self.addon.categories)} カテゴリ / {self.addon.song_count()} 曲"
            f" ・ {size_text}）"
        )
        self.normalize_var.set(self.addon.normalize_loudness)
        self.mono_var.set(self.addon.mono)
        self.trim_var.set(self.addon.trim_silence)
        self.quality_var.set(
            QUALITY_LABEL_BY_KEY.get(self.addon.audio_quality, QUALITY_LABEL_BY_KEY["standard"])
        )
        self.volume_step_var.set(
            VOLUME_STEP_LABEL_BY_KEY.get(
                self.addon.volume_step, VOLUME_STEP_LABEL_BY_KEY["fine"]
            )
        )
        self.sound_event_var.set(self._sound_event_summary())

        self.bump_var.set(BUMP_LABELS.get(self.addon.pending_bump, BUMP_LABELS["patch"]))
        next_version = ".".join(str(v) for v in self.addon.next_version())
        self.next_version_var.set(f"→ 次は v{next_version} で出力されます")

        selected = self._selected_category_index()
        self.category_list.delete(0, "end")
        for category in self.addon.categories:
            self.category_list.insert("end", f"{category.name}  ({len(category.songs)})")
        if self.addon.categories:
            index = min(selected if selected is not None else 0, len(self.addon.categories) - 1)
            self.category_list.selection_set(index)
        self._reload_songs()
        self._schedule_prefetch()

    # --- 波形の先読み -------------------------------------------------------

    def _schedule_prefetch(self) -> None:
        """少し置いてから先読みを始める。

        **すぐ始めない。** 曲を足したり並べ替えたりしている最中は `reload()` が
        続けて呼ばれる。そのたびに先読みを投げ直すと、投げては捨てるを繰り返して
        1 枚も描き終わらない。
        """
        after_id = getattr(self, "_prefetch_after_id", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        self._prefetch_after_id = self.after(700, self._start_prefetch)

    def _start_prefetch(self) -> None:
        """裏で波形を描いておく。**失敗しても何も言わない。**

        先読みは「あれば速い」だけのもので、無くても全部動く。ここで
        エラーを出すと、本来の作業と関係のないところで手が止まる。
        """
        self._prefetch_after_id = None
        if not preferences.get("prefetch_enabled"):
            return
        width = int(settings_module.load().get("editor_overview_width") or 0)
        if width <= 0:
            # まだ一度もエディタを開いていない。**当てずっぽうの幅では描かない** —
            # 幅はキャッシュの鍵なので、違う幅で描いても 1 枚も当たらず、
            # 枠だけ食って本当に要るものを押し出す。
            return
        songs = self._selected_songs()
        focus = songs[0].id if len(songs) == 1 else None
        height = int(preferences.get("overview_height"))
        try:
            jobs = prefetch.jobs_for(self.addon, width, height, focus)
        except OSError:  # pragma: no cover - 置き場を読めない
            return
        prefetch.shared().submit(jobs)

    def _reload_songs(self) -> None:
        self.song_list.delete(*self.song_list.get_children())
        self._reload_tag_filter()
        category = self._selected_category()
        if category is None:
            return
        # 「浮いている」の判定はカタログ全体で決める（カテゴリ単位だと
        # そのカテゴリの中でしか比べられず、パック全体の見え方と食い違う）。
        outliers = builder.addon_outlier_song_ids(self.addon)
        shown = 0
        for song in category.songs:
            if not self._passes_filter(song):
                continue
            shown += 1
            # 波形編集が入っていれば、一覧にも編集後の長さを出す
            # （生成される .mcaddon に入るのはこちらの長さなので）。
            total = int(round(song.edited_duration() if song.has_edits() else song.duration_seconds))
            self.song_list.insert(
                "",
                "end",
                iid=str(song.id),
                values=(
                    song.display_name,
                    " ".join(song.tags),
                    f"{total // 60}:{total % 60:02d}",
                    "○" if song.loop else "",
                    f"{song.volume:.2f}",
                    # 区間だけなら ✂、EQ も掛かっていれば両方見せる。
                    # **イントロと歌詞もここに出す。** どの曲へ入れたかは
                    # 一覧で見えないと覚えていられず、同じ曲を二度開くことになる
                    # （音源エディタを開くまで分からない状態にしない）。
                    ("✂" if song.has_edits() else "")
                    + ("🎛" if song.has_equalizer() else "")
                    + ("🎚" if song.has_effects() else "")
                    + ("イ" if song.has_intro() else "")
                    + ("詞" if (song.lyrics or "").strip() else ""),
                    "－" if song.loudness_lufs is None else f"{song.loudness_lufs:.1f}",
                ),
                tags=("loud_outlier",) if song.id in outliers else (),
            )

        # **絞り込んだ結果は必ず数で伝える。** 0 件のとき黙って空になると、
        # 「曲が消えた」ようにしか見えない（絞っていることを忘れる）。
        hidden = len(category.songs) - shown
        if hidden > 0:
            self.filter_note.configure(text=f"{shown} 曲を表示（{hidden} 曲を隠しています）")
        else:
            self.filter_note.configure(text="")

    def _passes_filter(self, song) -> bool:
        """名前とタグの絞り込みを通るか。どちらも空なら全部通す。"""
        keyword = self.filter_var.get().strip().lower()
        if keyword:
            haystack = f"{song.display_name} {' '.join(song.tags)}".lower()
            if keyword not in haystack:
                return False
        wanted = self.tag_filter_var.get()
        if wanted and wanted != ALL_TAGS_LABEL:
            # 表示は「タグ名 (件数)」なので、括弧より前を見る。
            name = wanted.rsplit(" (", 1)[0]
            if not tags_module.matches(song.tags, [name]):
                return False
        return True

    def _reload_tag_filter(self) -> None:
        """タグの候補を作り直す（多い順）。選んでいたタグが消えたら解除する。"""
        songs = [song for category in self.addon.categories for song in category.songs]
        entries = tags_module.collect(songs)
        values = [ALL_TAGS_LABEL] + [f"{tag} ({count})" for tag, count in entries]
        self.tag_filter.configure(values=values)
        if self.tag_filter_var.get() not in values:
            self.tag_filter_var.set(ALL_TAGS_LABEL)

    def _clear_filter(self) -> None:
        self.filter_var.set("")
        self.tag_filter_var.set(ALL_TAGS_LABEL)
        self._reload_songs()

    def _edit_song_tags(self) -> None:
        """選んだ曲（複数可）にタグを付ける・外す。

        **まとめて付けられるようにする。** タグは「戦闘の曲 20 個にまとめて印を
        付ける」使い方が主なので、1 曲ずつ開かせると使われなくなる。
        """
        songs = self._selected_songs()
        if not songs:
            messagebox.showinfo(
                "曲が選ばれていません",
                "タグを付けたい曲を選んでから押してください（Ctrl / Shift で複数選べます）。",
                parent=self,
            )
            return

        # 1 曲だけなら今のタグを初期値に出す。複数なら共通のものだけ。
        common = set(songs[0].tags)
        for song in songs[1:]:
            common &= set(song.tags)
        current = ",".join(sorted(common, key=lambda t: list(songs[0].tags).index(t) if t in songs[0].tags else 99))

        answer = simpledialog.askstring(
            "タグを付ける",
            f"{len(songs)} 曲にタグを付けます（カンマ区切り）。\n"
            "空のまま決定するとタグを消します。\n"
            "例: 戦闘,ループ向き",
            initialvalue=current,
            parent=self,
        )
        if answer is None:
            return
        applied = tags_module.parse(answer)
        for song in songs:
            self.db.set_song_tags(song.id, applied)
        self.addon = self.db.load_addon(self.addon.id)
        self._reload_songs()
        self._append_log(
            f"{len(songs)} 曲のタグを「{' '.join(applied) if applied else '（なし）'}」にしました。"
        )

    def _selected_category_index(self) -> Optional[int]:
        selection = self.category_list.curselection()
        return selection[0] if selection else None

    def _selected_category(self):
        index = self._selected_category_index()
        if index is None or index >= len(self.addon.categories):
            return None
        return self.addon.categories[index]

    def _selected_song(self):
        selection = self.song_list.selection()
        if not selection:
            return None
        return self.db.get_song(int(selection[0]))

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # --- アドオン -----------------------------------------------------------

    def _sound_event_summary(self) -> str:
        """音量刻みの代償（sound_definitions.json の項目数）を見せる。

        音声ファイルは増えないので気づきにくいが、細かくするほど JSON が太る。
        50 曲 × 1% 刻みで 10,000 項目になるので、数字で見えるようにしておく。
        """
        step = builder.VOLUME_STEP_BY_KEY.get(self.addon.volume_step, 1)
        levels = len(builder.volume_percents(step)) + 1
        events = self.addon.song_count() * 2 * levels
        note = "　※ 多いと読み込みが重くなることがあります" if events >= 8000 else ""
        return f"サウンドイベント数: 約 {events:,} 個（{levels} 段階 × 2 モード × 曲数）{note}"

    def _save_audio_options(self) -> None:
        quality = QUALITY_KEY_BY_LABEL.get(self.quality_var.get(), "standard")
        volume_step = VOLUME_STEP_KEY_BY_LABEL.get(self.volume_step_var.get(), "fine")
        try:
            self.db.set_audio_options(
                self.addon.id,
                self.normalize_var.get(),
                self.mono_var.get(),
                quality,
                self.trim_var.get(),
                volume_step,
            )
        except ValueError as err:
            messagebox.showerror("設定エラー", str(err), parent=self)
            return
        self.addon = self.db.load_addon(self.addon.id)
        self.sound_event_var.set(self._sound_event_summary())
        self._append_log(
            "音声設定を変更しました（次回の生成から反映されます）: "
            f"ラウドネス正規化={'ON' if self.addon.normalize_loudness else 'OFF'} / "
            f"モノラル={'ON' if self.addon.mono else 'OFF'} / "
            f"無音カット={'ON' if self.addon.trim_silence else 'OFF'} / "
            f"音質={self.addon.audio_quality} / "
            f"音量刻み={self.addon.volume_step}"
        )

    def _on_bump_changed(self) -> None:
        part = BUMP_KEYS.get(self.bump_var.get(), "patch")
        try:
            self.db.set_pending_bump(self.addon.id, part)
        except ValueError as err:
            messagebox.showerror("入力エラー", str(err), parent=self)
            return
        self.reload()

    def _rename_addon(self) -> None:
        name = simpledialog.askstring(
            "アドオン名の変更", "新しいアドオン名", initialvalue=self.addon.name, parent=self
        )
        if not name:
            return
        try:
            self.db.rename_addon(self.addon.id, name)
        except ValueError as err:
            messagebox.showerror("入力エラー", str(err), parent=self)
            return
        self.reload()

    def _switch_project(self) -> None:
        if self._busy:
            return
        addon = choose_project(self.root, self.db)
        if addon is None:
            return
        self.addon = addon
        self.reload()

    # --- カテゴリ -----------------------------------------------------------

    def _add_category(self) -> None:
        name = simpledialog.askstring("カテゴリの追加", "カテゴリ名", parent=self)
        if not name:
            return
        try:
            self.db.add_category(self.addon.id, name)
        except (LimitError, ValueError) as err:
            messagebox.showerror("追加できません", str(err), parent=self)
            return
        self.reload()

    def _rename_category(self) -> None:
        category = self._selected_category()
        if category is None:
            return
        name = simpledialog.askstring(
            "カテゴリ名の変更", "新しいカテゴリ名", initialvalue=category.name, parent=self
        )
        if not name:
            return
        try:
            self.db.rename_category(category.id, name)
        except ValueError as err:
            messagebox.showerror("入力エラー", str(err), parent=self)
            return
        self.reload()

    def _delete_category(self) -> None:
        category = self._selected_category()
        if category is None:
            return
        if not messagebox.askyesno(
            "削除の確認",
            f"カテゴリ「{category.name}」と、その中の {len(category.songs)} 曲を削除します。"
            "よろしいですか？",
            parent=self,
        ):
            return
        self.db.delete_category(category.id)
        self.reload()

    def _move_category(self, delta: int) -> None:
        category = self._selected_category()
        if category is None:
            return
        index = self._selected_category_index()
        self.db.move_category(category.id, delta)
        self.addon = self.db.load_addon(self.addon.id)
        new_index = max(0, min(index + delta, len(self.addon.categories) - 1))
        self.reload()
        self.category_list.selection_clear(0, "end")
        self.category_list.selection_set(new_index)
        self._reload_songs()

    # --- 曲 -----------------------------------------------------------------

    def _ready_to_add(self) -> bool:
        if not self.addon.categories:
            messagebox.showerror(
                "カテゴリがありません", "先にカテゴリを1件以上作成してください。", parent=self
            )
            return False
        if not audio.is_available():
            messagebox.showerror(
                "ffmpeg が見つかりません",
                "音声の変換に ffmpeg が必要です。\n"
                "tool/vendor/ffmpeg/ に ffmpeg.exe と ffprobe.exe を置くか、\n"
                "PATH の通った場所にインストールしてください。",
                parent=self,
            )
            return False
        return True

    def _add_songs(self) -> None:
        if self._busy or not self._ready_to_add():
            return
        app_settings = settings_module.load()
        chosen = filedialog.askopenfilenames(
            parent=self,
            title="音声ファイルを選択（複数選択できます）",
            filetypes=_FILE_TYPES,
            initialdir=app_settings.get("last_source_dir") or str(Path.home()),
        )
        if not chosen:
            return
        paths_list = [Path(p) for p in chosen]
        app_settings["last_source_dir"] = str(paths_list[0].parent)
        settings_module.save(app_settings)

        if len(paths_list) == 1:
            # 1 件だけなら、表示名・カテゴリ・詳細設定をその場で決められる方が親切。
            if song_dialog.add_song(
                self,
                self.db,
                self.addon,
                default_category_id=self._target_category_id(),
                source_path=paths_list[0],
            ):
                self.reload()
            return
        self._bulk_add(paths_list)

    def _on_drop(self, event) -> None:
        if self._busy or not self._ready_to_add():
            return
        try:
            dropped = self.root.tk.splitlist(event.data)
        except tk.TclError:
            return
        paths_list = [Path(p) for p in dropped]
        if not paths_list:
            return
        self._bulk_add(paths_list)

    def _target_category_id(self) -> Optional[int]:
        category = self._selected_category()
        return category.id if category else self.addon.categories[0].id

    def _bulk_add(self, paths_list: List[Path]) -> None:
        """複数ファイルをまとめて追加する。変換があるので裏で回す。"""
        category_id = self._target_category_id()
        if category_id is None:
            return
        category_name = next(
            (c.name for c in self.addon.categories if c.id == category_id), ""
        )

        self._set_busy(True)
        self.progress.configure(value=0, maximum=len(paths_list))
        self._append_log(f"「{category_name}」に {len(paths_list)} 件を追加しています…")

        addon = self.addon
        queue_ = self._queue

        def progress(step, total, name):
            queue_.put(("progress", (step, total, f"変換: {name}")))

        def worker():
            try:
                added, warnings = bulk.add_songs(
                    self.db, addon, category_id, paths_list, progress=progress
                )
            except Exception as err:  # 想定外も握りつぶさない
                queue_.put(("bulk_error", str(err)))
            else:
                queue_.put(("bulk_done", (len(added), warnings)))

        threading.Thread(target=worker, daemon=True).start()

    def _add_from_folder_checklist(self) -> None:
        """フォルダの中の音源を一覧して、追加済みかどうかを見ながらチェックリストで選ぶ。

        **`_add_folder` と違い、カテゴリ分けはしない**（今選んでいる 1 カテゴリへ足す）。
        素材フォルダに曲を継ぎ足していったとき、増えた分だけ拾いたいのに使う。
        """
        if self._busy or not self._ready_to_add():
            return
        self.addon = self.db.load_addon(self.addon.id)
        app_settings = settings_module.load()
        chosen = filedialog.askdirectory(
            parent=self,
            title="音源フォルダを選択",
            initialdir=app_settings.get("last_source_dir") or str(Path.home()),
        )
        if not chosen:
            return
        folder = Path(chosen)

        paths_list = folder_scan_dialog.open_folder_scan(self, self.addon, folder)
        if not paths_list:
            return

        app_settings["last_source_dir"] = str(folder)
        settings_module.save(app_settings)
        self._bulk_add(paths_list)

    def _add_folder(self) -> None:
        """フォルダを丸ごと取り込む。**サブフォルダをカテゴリにする。**

        素材は普通 `BGM/戦闘/`, `BGM/街/` のように分けて置いてあるので、
        その形をそのまま持ち込めれば、カテゴリを作って曲を振り分ける手間が丸ごと消える。
        """
        if self._busy:
            return
        app_settings = settings_module.load()
        chosen = filedialog.askdirectory(
            parent=self,
            title="取り込むフォルダを選択（サブフォルダがカテゴリになります）",
            initialdir=app_settings.get("last_source_dir") or str(Path.home()),
        )
        if not chosen:
            return
        folder = Path(chosen)

        try:
            groups = bulk.scan_folder(folder)
        except (OSError, ValueError) as err:
            messagebox.showerror("読めません", str(err), parent=self)
            return
        if not groups:
            messagebox.showinfo(
                "音声が見つかりません",
                f"{folder}\nの中に mp3 / wav / ogg / flac がありませんでした。",
                parent=self,
            )
            return

        total = sum(len(files) for _name, files in groups)
        preview = "\n".join(f"・{name}（{len(files)} 曲）" for name, files in groups[:12])
        if len(groups) > 12:
            preview += f"\n… ほか {len(groups) - 12} カテゴリ"
        if not messagebox.askyesno(
            "フォルダごと追加",
            f"{len(groups)} カテゴリ / 合計 {total} 曲を取り込みます。\n\n"
            f"{preview}\n\n"
            "※ 同じ名前のカテゴリが既にあれば、そこへ足します。\n"
            "続けますか？",
            parent=self,
        ):
            return

        app_settings["last_source_dir"] = str(folder)
        settings_module.save(app_settings)

        self._set_busy(True)
        self.progress.configure(value=0, maximum=total)
        self._append_log(f"{folder} を取り込んでいます（{total} 曲）…")

        addon = self.addon
        queue_ = self._queue

        def progress(step, whole, name):
            queue_.put(("progress", (step, whole, f"取り込み: {name}")))

        def worker():
            try:
                created, added, warnings = bulk.add_folder(
                    self.db, addon, folder, progress=progress
                )
            except Exception as err:  # 想定外も握りつぶさない
                queue_.put(("bulk_error", str(err)))
            else:
                if created:
                    warnings.insert(0, f"カテゴリを {created} 個作りました。")
                queue_.put(("bulk_done", (added, warnings)))

        threading.Thread(target=worker, daemon=True).start()

    def _relink_sources(self) -> None:
        """引っ越した元ファイルをまとめて探し直す。

        **見つけるだけなら前からできていた**（生成前の点検で「元ファイルが
        見つかりません」と出る）が、直す手段が 1 曲ずつの選び直ししか無かった。
        素材フォルダを 1 つ動かしただけで 50 回の選び直しになる。

        **適用の前に必ず一覧を見せる。** ファイル名で突き合わせているので、
        同名の別ファイルを掴む余地がある（`relink` の説明を参照）。
        """
        if self._busy:
            return
        self.addon = self.db.load_addon(self.addon.id)
        missing = relink.missing_songs(self.addon)
        if not missing:
            messagebox.showinfo(
                "見つからない曲はありません",
                "すべての曲の元ファイルが今の場所にあります。",
                parent=self,
            )
            return

        app_settings = settings_module.load()
        chosen = filedialog.askdirectory(
            parent=self,
            title=f"元ファイルを探すフォルダを選択（{len(missing)} 曲が見つかりません）",
            initialdir=app_settings.get("last_source_dir") or str(Path.home()),
        )
        if not chosen:
            return
        folder = Path(chosen)

        try:
            matches = relink.plan(self.addon, folder)
        except OSError as err:
            messagebox.showerror("読めません", str(err), parent=self)
            return

        found = [match for match in matches if match.found]
        if not found:
            messagebox.showinfo(
                "見つかりませんでした",
                f"{folder}\nの中に、同じ名前の音声ファイルはありませんでした。\n"
                "サブフォルダも探しています。別の場所を選んでみてください。",
                parent=self,
            )
            return

        if not _confirm_relink(self, matches, folder):
            return

        app_settings["last_source_dir"] = str(folder)
        settings_module.save(app_settings)

        # 付け替えは元に戻しにくい（元のパスは上書きされる）ので控えを取る。
        self.db.backup("relink")
        self._set_busy(True)
        self.progress.configure(value=0, maximum=len(found))
        self._append_log(f"元ファイルを探し直しています（{len(found)} 曲）…")

        queue_ = self._queue
        total = len(found)
        state = {"step": 0}

        def progress(name):
            state["step"] += 1
            queue_.put(("progress", (state["step"], total, f"付け替え: {name}")))

        def worker():
            try:
                report = relink.apply(self.db, found, progress=progress)
            except Exception as err:  # 想定外も握りつぶさない
                queue_.put(("relink_error", str(err)))
            else:
                queue_.put(("relink_done", report))

        threading.Thread(target=worker, daemon=True).start()

    def _on_relinked(self, report) -> None:
        self._set_busy(False)
        self.progress.configure(value=0)
        self.reload()
        self._append_log(f"{report.relinked} 曲の元ファイルを付け替えました。")
        message = [f"{report.relinked} 曲の元ファイルを付け替えました。"]
        if report.changed:
            message.append("")
            message.extend(report.changed[:10])
        if report.failed:
            message.append("")
            message.append("付け替えられなかったもの:")
            message.extend(report.failed[:10])
        show = messagebox.showwarning if report.failed else messagebox.showinfo
        show("付け替えました", "\n".join(message), parent=self)

    def _sort_songs(self) -> None:
        """カテゴリの中の曲をまとめて並べ替える。

        50 曲を ↑↓ で並べるのは現実的ではない。
        """
        category = self._selected_category()
        if category is None:
            messagebox.showinfo(
                "カテゴリを選んでください",
                "並べ替えるカテゴリを左の一覧から選んでください。",
                parent=self,
            )
            return
        if not category.songs:
            messagebox.showinfo("曲がありません", "このカテゴリは空です。", parent=self)
            return

        key = _choose_sort_key(self, category.name, len(category.songs))
        if key is None:
            return
        try:
            moved = self.db.sort_songs(category.id, key)
        except ValueError as err:
            messagebox.showerror("並べ替えられません", str(err), parent=self)
            return
        self.reload()
        self._append_log(f"「{category.name}」の {moved} 曲を並べ替えました（{key}）。")

    def _edit_song(self) -> None:
        song = self._selected_song()
        if song is None:
            return
        if song_dialog.edit_song(self, self.db, self.addon, song):
            self.reload()

    def _selected_songs(self) -> List:
        """一覧で選ばれている曲すべて。まとめて配るときに使う。"""
        return [self.db.get_song(int(iid)) for iid in self.song_list.selection()]

    def _duplicate_song(self) -> None:
        """選んだ曲を複製する（同じカテゴリの末尾へ）。

        **元ファイルは増やさない**（`source_file_path` は共有する）。
        保管済み .ogg は曲の slug ごとの置き場なのでコピーは増えるが、
        同じ曲から「ループ用の 1 分」と「頭出し用の 15 秒」を作るような
        使い方を想定しているので、複製後すぐに開いて編集できることを優先した
        （`db.duplicate_song` を参照）。
        """
        song = self._selected_song()
        if song is None:
            return
        name = simpledialog.askstring(
            "曲を複製",
            "複製したあとの曲名を入力してください。",
            initialvalue=f"{song.display_name} のコピー",
            parent=self,
        )
        if not name:
            return
        try:
            created = self.db.duplicate_song(song.id, name)
        except (ValueError, LimitError) as err:
            messagebox.showerror("複製できません", str(err), parent=self)
            return
        self.reload()
        try:
            self.song_list.selection_set(str(created.id))
            self.song_list.see(str(created.id))
        except tk.TclError:  # pragma: no cover - 別カテゴリを開いている場合
            pass
        self._append_log(f"「{song.display_name}」を「{created.display_name}」として複製しました。")

    def _copy_song_settings(self) -> None:
        songs = self._selected_songs()
        if len(songs) != 1:
            messagebox.showinfo(
                "1 曲だけ選んでください",
                "コピー元にする曲を 1 つだけ選んでから押してください。",
                parent=self,
            )
            return
        self._settings_clipboard = songs[0].id
        self.clipboard_label.configure(text=f"コピー元: 「{songs[0].display_name}」")
        self._append_log(f"「{songs[0].display_name}」の音の設定をコピーしました。")

    def _paste_song_settings(self) -> None:
        """コピーした音づくりを、選んだ曲すべてへ配る。

        **配るのは EQ・エフェクト・フェード・音量だけ。区間とカットは配らない**
        （別の曲ではまったく違う場所を指すため）。ここを混ぜると事故になる。
        """
        if self._settings_clipboard is None:
            messagebox.showinfo(
                "コピーされていません",
                "先にコピー元の曲を選んで「音の設定をコピー」を押してください。",
                parent=self,
            )
            return
        try:
            source = self.db.get_song(self._settings_clipboard)
        except KeyError:
            self._settings_clipboard = None
            self.clipboard_label.configure(text="")
            messagebox.showerror("コピー元がありません", "元の曲が削除されています。", parent=self)
            return

        targets = [song for song in self._selected_songs() if song.id != source.id]
        if not targets:
            messagebox.showinfo(
                "貼り付け先がありません",
                "配りたい曲を選んでから押してください（Ctrl / Shift で複数選べます）。",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "音の設定を配る",
            f"「{source.display_name}」の音の設定を {len(targets)} 曲へ配ります。\n\n"
            "配るもの: イコライザ・エフェクト・フェード・音量\n"
            "配らないもの: 区間とカット（曲ごとに位置が違うため）\n\n"
            "よろしいですか？",
            parent=self,
        ):
            return

        copied = self.db.copy_song_settings(source.id, [song.id for song in targets])
        self.reload()
        self._append_log(f"{copied} 曲へ音の設定を配りました（次の生成で作り直されます）。")
        messagebox.showinfo(
            "配りました",
            f"{copied} 曲へ配りました。\n「生成」を押すと、その曲だけ作り直されます。",
            parent=self,
        )

    def _measure_loudness(self) -> None:
        """全曲のラウドネス（LUFS）を測って一覧に出す。

        「曲の音量を自動でそろえる」を掛ける前に、**どれが浮いているか**を
        見えるようにするためのもの。正規化に任せきりにすると、1 曲だけ極端に
        小さい素材があったときに全体が引っ張られていることに気づけない。

        1 曲ずつ丸ごと復号するので裏で回す。測り終わった曲は控えるので、
        2 回目以降は変わった曲だけになる。
        """
        if self._busy:
            return
        self.addon = self.db.load_addon(self.addon.id)
        if self.addon.song_count() == 0:
            messagebox.showinfo("曲がありません", "先に曲を追加してください。", parent=self)
            return
        if not audio.is_available():
            messagebox.showerror(
                "ffmpeg が見つかりません", "音量の測定に ffmpeg が必要です。", parent=self
            )
            return

        self._set_busy(True)
        self.progress.configure(value=0, maximum=self.addon.song_count())
        self._append_log("音量を測っています（曲を丸ごと読むので少し待ちます）…")

        addon = self.addon
        queue_ = self._queue

        def progress(step: int, total: int, name: str) -> None:
            queue_.put(("progress", (step, total, f"測定: {name}")))

        def worker() -> None:
            try:
                report = builder.measure_loudness(self.db, addon, progress=progress)
            except Exception as err:  # 8-2: 黙って落とさない
                queue_.put(("loudness_error", str(err)))
            else:
                queue_.put(("loudness_done", report))

        threading.Thread(target=worker, daemon=True).start()

    def _on_loudness_measured(self, report: builder.LoudnessReport) -> None:
        self.reload()
        self._append_log(
            f"測定: {report.measured} 曲 / 変更なし {report.skipped} 曲"
            + (f" / 中央値 {report.median:.1f} LUFS" if report.median is not None else "")
        )
        for line in report.failed:
            self._append_log(f"警告: {line}")

        message = []
        if report.median is not None:
            message.append(f"中央値: {report.median:.1f} LUFS（正規化の目標は -16 LUFS）")
        if report.spread is not None:
            message.append(f"最大と最小の差: {report.spread:.1f} LUFS")
        if report.outliers:
            message.append("")
            message.append("他の曲から浮いている曲（一覧では色が変わります）:")
            message.extend(f"・{line}" for line in report.outliers[:12])
            if len(report.outliers) > 12:
                message.append(f"… ほか {len(report.outliers) - 12} 曲")
            message.append("")
            message.append(
                "「曲の音量を自動でそろえる」を ON にすると、これらもそろいます。"
            )
        elif report.scattered:
            # 一部だけが浮いているのではないので、印は付けない。
            # 「浮いている曲なし」と出すと、そろっていると誤解される。
            message.append("")
            message.append(
                "特定の曲が浮いているのではなく、全体にばらついています。\n"
                "「曲の音量を自動でそろえる」を ON にして生成し直すのが早いです。"
            )
        elif report.median is not None:
            message.append("")
            message.append("大きく浮いている曲はありません。")
        if report.failed:
            message.append("")
            message.extend(report.failed)

        show = messagebox.showwarning if report.failed else messagebox.showinfo
        show("音量の測定", "\n".join(message) or "測定できる曲がありませんでした。", parent=self)

    def _restore_backup(self) -> None:
        """控えを選んで、その時点の状態に戻す。

        **カテゴリを消すと中の曲ごと消える**構造なので、取り返しのつかない
        操作の前後で控えを取っている。以前は 1 世代しか持っていなかったが、
        消したことに数日後に気づくと、その間の生成で上書きされて手遅れだった。
        """
        if self._busy:
            return
        entries = db_module.list_backups(paths.db_path())
        if not entries:
            messagebox.showinfo(
                "控えがありません",
                "まだ控えが取られていません。\n"
                "生成したときと、カテゴリ・曲・プロジェクトを消したときに取られます。",
                parent=self,
            )
            return

        chosen = _choose_backup(self, entries)
        if chosen is None:
            return
        if not messagebox.askyesno(
            "以前の状態に戻しますか？",
            f"{chosen.taken_at:%Y-%m-%d %H:%M:%S}（{chosen.reason}）の状態に戻します。\n\n"
            "今のプロジェクト一覧・カテゴリ・曲・編集内容は、すべてその時点のものに\n"
            "置き換わります。\n\n"
            "※ 音声ファイルそのものは消えません（戻した先で参照されなくなった音声は\n"
            "「使っていない音声を整理」で片付けられます）。\n"
            "※ 戻す直前の状態も控えに取るので、戻しすぎても帰ってこられます。",
            parent=self,
            icon="warning",
        ):
            return

        try:
            self.db.restore(chosen.path)
        except (OSError, ValueError, sqlite3.Error) as err:
            self._append_log(f"戻せません: {err}")
            messagebox.showerror("戻せませんでした", str(err), parent=self)
            return

        # 開いていたプロジェクトが戻した先に無いことがあるので、選び直させる。
        addons = self.db.list_addons()
        if not addons:
            messagebox.showinfo(
                "戻しました",
                "戻しましたが、プロジェクトが 1 つもありません。\n"
                "「別のプロジェクトを開く」から作ってください。",
                parent=self,
            )
            return
        target = next((item for item in addons if item.id == self.addon.id), addons[0])
        self.addon = self.db.load_addon(target.id)
        self.reload()
        self._append_log(
            f"{chosen.taken_at:%Y-%m-%d %H:%M:%S} の状態に戻しました（{chosen.reason}）。"
        )
        messagebox.showinfo(
            "戻しました",
            f"{chosen.taken_at:%Y-%m-%d %H:%M:%S}（{chosen.reason}）の状態に戻しました。\n"
            f"開いているプロジェクト: {self.addon.name}",
            parent=self,
        )

    def _match_loudness(self) -> None:
        """全曲を測ってから、曲ごとの音量を書き換えて高さをそろえる。

        「音量をそろえる」（loudnorm）との違いを押す前に伝える。あちらは音を
        作り直して -16 LUFS に寄せる（上げられる）。こちらは**音そのものは
        触らず、一番静かな曲に合わせて他を下げるだけ**。素材の質感を保ちたい
        ときはこちら、とにかくそろえたいときはあちら。
        """
        if self._busy:
            return
        self.addon = self.db.load_addon(self.addon.id)
        if self.addon.song_count() == 0:
            messagebox.showinfo("曲がありません", "先に曲を追加してください。", parent=self)
            return
        if not audio.is_available():
            messagebox.showerror(
                "ffmpeg が見つかりません", "音量の測定に ffmpeg が必要です。", parent=self
            )
            return
        if self.addon.normalize_loudness:
            messagebox.showinfo(
                "こちらは要りません",
                "「曲の音量を自動でそろえる」が既に ON です。\n"
                "生成のたびに全曲が -16 LUFS に寄せられるので、"
                "この機能で音量を下げるとその結果を崩すだけになります。\n\n"
                "素材の音そのものを保ったままそろえたい場合は、"
                "先にそちらを OFF にしてください。",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "音量をそろえますか？",
            "全曲を測って、一番静かな曲に合わせて他の曲の音量を下げます。\n"
            "曲ごとの音量は 1.0 が上限なので、上げることはできません。\n\n"
            "音そのものは加工しません（音量の設定を書き換えるだけ）。\n"
            "気に入らなければ、曲ごとの音量を手で戻せます。",
            parent=self,
        ):
            return

        self._set_busy(True)
        self.progress.configure(value=0, maximum=self.addon.song_count())
        self._append_log("音量を測ってからそろえます…")

        addon = self.addon
        queue_ = self._queue

        def progress(step: int, total: int, name: str) -> None:
            queue_.put(("progress", (step, total, f"測定: {name}")))

        def worker() -> None:
            try:
                report = builder.measure_loudness(self.db, addon, progress=progress)
                matched = builder.match_loudness(self.db, addon)
            except Exception as err:  # 8-2: 黙って落とさない
                queue_.put(("loudness_error", str(err)))
            else:
                queue_.put(("match_done", (report, matched)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_loudness_matched(
        self, report: builder.LoudnessReport, matched: builder.MatchReport
    ) -> None:
        self.reload()
        self._append_log(
            f"音量をそろえました: {len(matched.changed)} 曲を変更 / "
            f"そのままでよい {matched.already} 曲"
        )

        message = []
        if matched.target is not None:
            message.append(f"合わせた先: {matched.target:.1f} LUFS（一番静かな曲）")
        if report.spread is not None:
            message.append(f"そろえる前の差: {report.spread:.1f} LUFS")
        message.append("")
        if matched.changed:
            message.append(f"{len(matched.changed)} 曲の音量を下げました:")
            message.extend(f"・{line}" for line in matched.changed[:12])
            if len(matched.changed) > 12:
                message.append(f"… ほか {len(matched.changed) - 12} 曲")
            message.append("")
            message.append("「生成」を押すと、変えた曲だけ作り直されます。")
        else:
            message.append("下げる必要のある曲はありませんでした。")

        for line in matched.clipped:
            self._append_log(f"警告: {line}")
        if matched.clipped:
            message.append("")
            message.append("下限までしか下げられなかった曲:")
            message.extend(f"・{line}" for line in matched.clipped)
        if matched.unmeasured:
            message.append("")
            message.append(
                f"測れなかったので触らなかった曲: {len(matched.unmeasured)} 曲"
            )
            message.extend(f"・{name}" for name in matched.unmeasured[:8])
        if report.failed:
            message.append("")
            message.extend(report.failed)

        show = (
            messagebox.showwarning
            if (report.failed or matched.clipped or matched.unmeasured)
            else messagebox.showinfo
        )
        show("音量をそろえました", "\n".join(message), parent=self)

    def _cleanup_unused(self) -> None:
        """使われていない音声ファイルを、中身を見せてから消す。

        曲やプロジェクトを消しても音声の実体は残るので、放っておくと増える一方になる。
        **保管ファイルを消すのは取り返しがつかない**（元ファイルを失っていれば
        音源そのものが消える）ので、必ず一覧を出して確認を取ってから消す。
        """
        if self._busy:
            return
        try:
            found = builder.find_unused_audio(self.db)
        except OSError as err:
            messagebox.showerror("調べられません", str(err), parent=self)
            return

        if not found:
            messagebox.showinfo(
                "整理するものはありません",
                "使っていない音声ファイルは見つかりませんでした。",
                parent=self,
            )
            return

        total = builder.format_size(sum(item.size for item in found))
        preview = "\n".join(
            f"・{item.path.name}（{builder.format_size(item.size)}）— {item.reason}"
            for item in found[:15]
        )
        if len(found) > 15:
            preview += f"\n… ほか {len(found) - 15} 件"

        if not messagebox.askyesno(
            "使っていない音声を整理",
            f"{len(found)} 件（{total}）を削除します。\n\n"
            f"{preview}\n\n"
            "※ 元ファイルを失っている曲は、これで音源そのものが失われます。\n"
            "削除してよろしいですか？",
            parent=self,
            icon="warning",
        ):
            return

        removed, freed, failed = builder.remove_unused_files(found)
        self._append_log(f"{removed} 件を削除しました（{builder.format_size(freed)} を回収）")
        for line in failed:
            self._append_log(f"消せませんでした: {line}")
        self.reload()

        message = f"{removed} 件を削除し、{builder.format_size(freed)} を空けました。"
        if failed:
            messagebox.showwarning(
                "一部を消せませんでした", message + "\n\n" + "\n".join(failed), parent=self
            )
        else:
            messagebox.showinfo("整理しました", message, parent=self)

    def _edit_waveform(self) -> None:
        """音源エディタ（波形を見ながら切る画面）を開く。

        触るのは DB の編集内容だけで、保管済みの .ogg は書き換えない。
        実際に切るのは生成のときなので、ここで保存しても音声ファイルは無傷。
        """
        song = self._selected_song()
        if song is None:
            return
        if not audio.is_available():
            messagebox.showerror(
                "ffmpeg が見つかりません",
                "波形の表示と再生に ffmpeg が必要です。\n"
                "tool/vendor/ffmpeg/ に ffmpeg.exe と ffprobe.exe を置いてください。",
                parent=self,
            )
            return
        if waveform_editor.edit_waveform(self, self.db, self.addon, song):
            self.reload()
            self._append_log(
                f"「{song.display_name}」の編集を保存しました"
                "（次の生成でこの曲だけ作り直されます）"
            )

    def _reload_sources(self) -> None:
        """元ファイルが差し替わっている曲を取り込み直す。

        音源を外部のソフトで直したあとに押す。**変わっていない曲は触らない**ので、
        50 曲あっても待たされるのは直した曲のぶんだけ。取り込み直した曲は
        次の生成で作り直され、残りは前回の加工済みファイルが使い回される。
        """
        if self._busy:
            return
        self.addon = self.db.load_addon(self.addon.id)
        if self.addon.song_count() == 0:
            messagebox.showinfo("曲がありません", "先に曲を追加してください。", parent=self)
            return

        self._set_busy(True)
        self.progress.configure(value=0, maximum=self.addon.song_count())
        self._append_log("元ファイルの更新を確認しています…")

        addon = self.addon
        queue_ = self._queue

        def progress(step: int, total: int, name: str) -> None:
            queue_.put(("progress", (step, total, f"確認: {name}")))

        def worker() -> None:
            try:
                report = builder.reload_sources(self.db, addon, progress=progress)
            except Exception as err:  # 8-2: 黙って落とさない
                queue_.put(("reload_error", str(err)))
            else:
                queue_.put(("reload_done", report))

        threading.Thread(target=worker, daemon=True).start()

    def _on_reloaded(self, report: builder.ReloadReport) -> None:
        self.reload()
        for line in report.refreshed:
            self._append_log(f"取り込み直しました: {line}")
        for line in report.adjusted:
            self._append_log(f"注意: {line}")
        for line in report.missing:
            self._append_log(f"警告: {line}")
        for line in report.failed:
            self._append_log(f"失敗: {line}")

        if not report.refreshed and not report.missing and not report.failed:
            self._append_log(f"更新はありませんでした（{report.unchanged} 曲を確認）。")
            messagebox.showinfo(
                "更新はありません",
                f"{report.unchanged} 曲を確認しましたが、元ファイルは変わっていませんでした。",
                parent=self,
            )
            return

        message = [f"{report.changed_count()} 曲を取り込み直しました。"]
        if report.unchanged:
            message.append(f"変わっていない曲: {report.unchanged} 曲（そのまま使い回します）")
        if report.adjusted:
            message.append("")
            message.extend(report.adjusted)
        if report.missing or report.failed:
            message.append("")
            message.extend(report.missing + report.failed)
        message.append("")
        message.append("「生成」を押すと、更新した曲だけ作り直して .mcaddon を出力します。")

        show = messagebox.showwarning if (report.missing or report.failed) else messagebox.showinfo
        show("元ファイルの更新", "\n".join(message), parent=self)

    def _preview_song(self) -> None:
        """OS の既定のプレイヤーで開く。

        **鳴らすのは「パックへ入るのと同じ加工後の音」。** 保管ファイルは加工なしで
        持っているので、そのまま鳴らしてもモノラル化・正規化・音量・無音カットの
        結果を確認できず、音量を詰める作業の役に立たない。
        変換に時間がかかるのでワーカースレッドで作る。
        """
        song = self._selected_song()
        if song is None:
            return

        target = paths.preview_dir() / f"{self.addon.slug}_{song.slug}.ogg"
        self._append_log(f"試聴用に変換しています: {song.display_name}")
        self._set_busy(True)

        queue_ = self._queue

        def worker() -> None:
            try:
                builder.build_preview(self.addon, song, target)
                queue_.put(("preview", target))
            except (builder.GenerateError, audio.AudioError, OSError) as err:
                queue_.put(("preview_error", str(err)))
            except Exception as err:  # 8-2: 黙って落とさない
                queue_.put(("preview_error", f"予期しないエラーが発生しました: {err}"))

        threading.Thread(target=worker, daemon=True).start()

    def _delete_song(self) -> None:
        song = self._selected_song()
        if song is None:
            return
        if not messagebox.askyesno(
            "削除の確認",
            f"「{song.display_name}」を削除します。よろしいですか？\n"
            "（削除して登録し直すと新しい内部 ID が割り当てられ、"
            "アドオン側の「前回の曲」記憶は引き継がれません）",
            parent=self,
        ):
            return
        # 加工済みファイルはここで捨てる。保管ファイルは残す
        # （元ファイルを失ったときの最後の砦なので、「使っていない音声を整理」で明示的に）。
        builder.remove_build_cache(self.addon, song)
        self.db.delete_song(song.id)
        self.reload()

    def _move_song(self, delta: int) -> None:
        song = self._selected_song()
        if song is None:
            return
        self.db.move_song(song.id, delta)
        self.reload()
        self.song_list.selection_set(str(song.id))

    # --- 生成 ---------------------------------------------------------------

    def _browse_output(self) -> None:
        chosen = filedialog.askdirectory(
            parent=self,
            title="出力先フォルダを選択",
            initialdir=self.output_var.get() or str(Path.home()),
        )
        if chosen:
            self.output_var.set(chosen)

    def _generate(self) -> None:
        if self._busy:
            return
        output_dir = self.output_var.get().strip()
        if not output_dir:
            messagebox.showerror("出力先が未設定です", "出力先フォルダを選んでください。", parent=self)
            return

        self.addon = self.db.load_addon(self.addon.id)
        self.settings["output_dir"] = output_dir
        settings_module.save(self.settings)

        self._set_busy(True)
        self.progress.configure(value=0, maximum=100)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._append_log(f"生成を開始します（出力先: {output_dir}）")

        # **生成は作業の自然な区切り。** ここで姿を控えておくと、
        # 「前回配ったときから何を変えたか」を後から読める（`snapshots.py`）。
        # 控えられなくても生成は止めない（控えは主目的ではない）。
        snapshots.save(self.addon, "生成")

        addon = self.addon
        queue_ = self._queue

        def progress(step: int, total: int, message: str) -> None:
            queue_.put(("progress", (step, total, message)))

        def worker() -> None:
            try:
                result = builder.generate(self.db, addon, Path(output_dir), progress=progress)
            except builder.GenerateError as err:
                queue_.put(("error", str(err)))
            except Exception as err:  # 想定外もダイアログで見せる（8-2: 黙って落とさない）
                queue_.put(("error", f"予期しないエラーが発生しました: {err}"))
            else:
                queue_.put(("done", result))

        threading.Thread(target=worker, daemon=True).start()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.generate_button.state(["disabled"] if busy else ["!disabled"])

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "progress":
                    step, total, message = payload
                    self.progress.configure(value=step, maximum=max(total, 1))
                    self._append_log(f"[{step}/{total}] {message}")
                elif kind == "error":
                    self._set_busy(False)
                    self._append_log(f"失敗: {payload}")
                    messagebox.showerror("生成に失敗しました", payload, parent=self)
                elif kind == "done":
                    self._set_busy(False)
                    self._on_generated(payload)
                elif kind == "bulk_error":
                    self._set_busy(False)
                    self._append_log(f"失敗: {payload}")
                    messagebox.showerror("追加に失敗しました", payload, parent=self)
                elif kind == "bulk_done":
                    self._set_busy(False)
                    self._on_bulk_added(*payload)
                elif kind == "relink_error":
                    self._set_busy(False)
                    self._append_log(f"失敗: {payload}")
                    messagebox.showerror("付け替えに失敗しました", payload, parent=self)
                elif kind == "relink_done":
                    self._on_relinked(payload)
                elif kind == "reload_error":
                    self._set_busy(False)
                    self._append_log(f"失敗: {payload}")
                    messagebox.showerror("更新に失敗しました", payload, parent=self)
                elif kind == "reload_done":
                    self._set_busy(False)
                    self._on_reloaded(payload)
                elif kind == "loudness_error":
                    self._set_busy(False)
                    self._append_log(f"失敗: {payload}")
                    messagebox.showerror("測定に失敗しました", payload, parent=self)
                elif kind == "loudness_done":
                    self._set_busy(False)
                    self._on_loudness_measured(payload)
                elif kind == "match_done":
                    self._set_busy(False)
                    self._on_loudness_matched(*payload)
                elif kind == "preview":
                    self._set_busy(False)
                    try:
                        self._open_path(payload)
                    except OSError as err:
                        messagebox.showerror("再生できません", str(err), parent=self)
                elif kind == "preview_error":
                    self._set_busy(False)
                    self._append_log(f"試聴できません: {payload}")
                    messagebox.showerror("再生できません", payload, parent=self)
        except queue.Empty:
            pass
        self._poll_after_id = self.after(80, self._poll_queue)

    def destroy(self) -> None:
        # 予約したままウィジェットを壊すと Tcl が
        # invalid command name "..._poll_queue" を投げるので、先に取り消す。
        for attribute in ("_poll_after_id", "_prefetch_after_id"):
            after_id = getattr(self, attribute, None)
            if after_id is not None:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attribute, None)
        # 先読みは画面を閉じたら用が無い。走っているぶんの結果も捨てる。
        prefetch.shutdown()
        super().destroy()

    def _on_bulk_added(self, added: int, warnings: List[str]) -> None:
        self.reload()
        self._append_log(f"{added} 件を追加しました。")
        for warning in warnings:
            self._append_log(f"警告: {warning}")
        if warnings:
            messagebox.showwarning(
                "追加できなかったファイルがあります",
                f"{added} 件を追加しました。\n\n" + "\n".join(warnings),
                parent=self,
            )

    def _on_generated(self, result: builder.GenerateResult) -> None:
        self.progress.configure(value=self.progress["maximum"])
        version = ".".join(str(v) for v in result.version)
        size = builder.format_size(result.mcaddon_path.stat().st_size)
        self._append_log(f"完了: {result.mcaddon_path}")
        self._append_log(f"バージョン {version} / 収録 {result.included_songs} 曲 / {size}")

        # 8-2: 変換に失敗した曲は必ず一覧で見せる。
        for warning in result.warnings:
            self._append_log(f"警告: {warning}")

        self.reload()

        message = [
            f"{result.mcaddon_path.name} を作成しました。",
            f"バージョン: {version}",
            f"収録した曲: {result.included_songs} 曲（{size}）",
        ]
        if result.skipped_songs:
            message.append(f"スキップした曲: {result.skipped_songs} 曲（下のログを確認してください）")
        message.append("")
        message.append("出力先フォルダを開きますか？")

        if result.warnings:
            messagebox.showwarning(
                "生成しました（スキップした曲があります）", "\n".join(result.warnings), parent=self
            )

        if messagebox.askyesno("生成が完了しました", "\n".join(message), parent=self):
            self._open_path(result.mcaddon_path.parent)

    @staticmethod
    def _open_path(target: Path) -> None:
        if sys.platform == "win32":
            os.startfile(str(target))  # noqa: S606 - 既定のアプリで開くだけ
        else:
            subprocess.Popen(["xdg-open", str(target)])


def _choose_sort_key(master, category_name: str, count: int):
    """並べ替え方を選ばせる。選ばなければ None。"""
    dialog = tk.Toplevel(master)
    dialog.title("曲を並べ替え")
    dialog.transient(master.winfo_toplevel())
    dialog.grab_set()
    dialog.resizable(False, False)

    frame = ttk.Frame(dialog, padding=14)
    frame.grid(row=0, column=0)
    ttk.Label(
        frame, text=f"「{category_name}」の {count} 曲を並べ替えます。"
    ).grid(row=0, column=0, sticky="w")

    choice = tk.StringVar(value="name")
    for index, (key, label, hint) in enumerate(
        (
            ("name", "表示名の順", "曲2 が 曲10 より前に来る数え方"),
            ("duration", "短い順", "長さで並べる"),
            ("reverse", "今の逆", "並びをひっくり返すだけ"),
        )
    ):
        row = ttk.Frame(frame)
        row.grid(row=index + 1, column=0, sticky="w", pady=(8 if index == 0 else 2, 0))
        ttk.Radiobutton(row, text=label, value=key, variable=choice).grid(row=0, column=0)
        ttk.Label(row, text=hint, foreground="#666").grid(row=0, column=1, padx=(10, 0))

    result = {"key": None}

    def accept() -> None:
        result["key"] = choice.get()
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=5, column=0, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="キャンセル", command=dialog.destroy).grid(row=0, column=0)
    ttk.Button(buttons, text="並べ替える", command=accept).grid(row=0, column=1, padx=(8, 0))

    master.wait_window(dialog)
    return result["key"]


def _choose_backup(master, entries):
    """控えを選ばせる。選ばなければ None。

    **日時と「何をする前か」を並べる。** 日時だけだと、どれが探している
    時点なのか判断できない（消す直前のものが欲しいことがほとんど）。
    """
    dialog = tk.Toplevel(master)
    dialog.title("以前の状態に戻す")
    dialog.transient(master.winfo_toplevel())
    dialog.grab_set()
    dialog.resizable(False, False)

    frame = ttk.Frame(dialog, padding=14)
    frame.grid(row=0, column=0, sticky="nsew")
    ttk.Label(
        frame,
        text="戻したい時点を選んでください（新しい順）。",
    ).grid(row=0, column=0, sticky="w")

    columns = ("taken", "reason", "size")
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=12)
    for column, heading, width, anchor in (
        ("taken", "日時", 170, "w"),
        ("reason", "何をする前か", 180, "w"),
        ("size", "大きさ", 90, "e"),
    ):
        tree.heading(column, text=heading)
        tree.column(column, width=width, anchor=anchor)
    tree.grid(row=1, column=0, sticky="ew", pady=(10, 0))

    for index, entry in enumerate(entries):
        tree.insert(
            "", "end", iid=str(index),
            values=(
                f"{entry.taken_at:%Y-%m-%d %H:%M:%S}",
                entry.reason,
                builder.format_size(entry.size),
            ),
        )
    if entries:
        tree.selection_set("0")

    result = {"entry": None}

    def accept() -> None:
        selection = tree.selection()
        if not selection:
            return
        result["entry"] = entries[int(selection[0])]
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=2, column=0, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="キャンセル", command=dialog.destroy).grid(row=0, column=0)
    ttk.Button(buttons, text="この時点に戻す", command=accept).grid(
        row=0, column=1, padx=(8, 0)
    )
    tree.bind("<Double-1>", lambda _e: accept())

    master.wait_window(dialog)
    return result["entry"]


def _confirm_relink(master, matches, folder) -> bool:
    """付け替えの中身を見せて確かめる。

    **一覧を出すのが肝。** ファイル名で突き合わせているので、同名の別ファイルを
    掴む余地がある。「35 曲を付け替えます」だけ出して押させると、
    どこを指すようになったのかを誰も見ないまま確定してしまう。
    """
    dialog = tk.Toplevel(master)
    dialog.title("元ファイルを探し直す")
    dialog.transient(master.winfo_toplevel())
    dialog.grab_set()

    frame = ttk.Frame(dialog, padding=14)
    frame.grid(row=0, column=0, sticky="nsew")
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(1, weight=1)
    dialog.columnconfigure(0, weight=1)
    dialog.rowconfigure(0, weight=1)

    found = [match for match in matches if match.found]
    lost = [match for match in matches if not match.found]
    ttk.Label(
        frame,
        text=(
            f"{folder}\n"
            f"の中で {len(found)} 曲が見つかりました"
            + (f"（{len(lost)} 曲は見つかりません）" if lost else "")
            + "。"
        ),
        justify="left",
    ).grid(row=0, column=0, sticky="w")

    columns = ("song", "new", "note")
    tree = ttk.Treeview(frame, columns=columns, show="headings", height=16)
    for column, heading, width, anchor in (
        ("song", "曲", 200, "w"),
        ("new", "新しい場所", 460, "w"),
        ("note", "備考", 140, "w"),
    ):
        tree.heading(column, text=heading)
        tree.column(column, width=width, anchor=anchor)
    tree.grid(row=1, column=0, sticky="nsew", pady=(10, 0))

    for index, match in enumerate(matches):
        if match.found:
            note = "同じファイル" if match.same_size else "中身が違うかも"
            if match.ambiguous:
                note += " / 同名が複数"
            location = str(match.new_path)
        else:
            note = "見つかりません"
            location = "―"
        tree.insert("", "end", iid=str(index), values=(match.display_name, location, note))

    ttk.Label(
        frame,
        text=(
            "※ 名前で探しています。「中身が違うかも」はサイズが記録と違うもので、"
            "長さを測り直します。\n"
            "※ 保管済みの音声には触りません。付け替えに失敗しても音は失われません。"
        ),
        foreground="#666",
        justify="left",
    ).grid(row=2, column=0, sticky="w", pady=(8, 0))

    result = {"ok": False}

    def accept() -> None:
        result["ok"] = True
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, column=0, sticky="e", pady=(12, 0))
    ttk.Button(buttons, text="キャンセル", command=dialog.destroy).grid(row=0, column=0)
    ttk.Button(buttons, text=f"{len(found)} 曲を付け替える", command=accept).grid(
        row=0, column=1, padx=(8, 0)
    )

    master.wait_window(dialog)
    return result["ok"]


def create_root() -> tk.Tk:
    """ドラッグ&ドロップを使うには専用の Tk が要る。使えなければ通常の Tk。"""
    if HAS_DND:
        try:
            return TkinterDnD.Tk()
        except tk.TclError:  # pragma: no cover - tkdnd が読み込めない環境
            pass
    return tk.Tk()


def center_window(window: tk.Misc) -> None:
    window.update_idletasks()
    width = window.winfo_width()
    height = window.winfo_height()
    x = max(0, (window.winfo_screenwidth() - width) // 2)
    y = max(0, (window.winfo_screenheight() - height) // 3)
    window.geometry(f"+{x}+{y}")


def build_startup(root: tk.Misc, db: Database, on_choose) -> StartupFrame:
    """起動画面を root の中身として組み立てる。

    ここを Toplevel にして root を withdraw すると、Tk の仕様で
    Toplevel まで withdrawn 扱いになり**ウィンドウが一切表示されない**
    （プロセスだけ生きて画面が出ない、という形で出る）。
    `tool/tests/test_ui_smoke.py` が実際に表示されるかを検査している。
    """
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    frame = StartupFrame(root, db, on_choose)
    frame.grid(sticky="nsew")
    return frame


def run() -> int:
    paths.ensure_data_dirs()
    root = create_root()
    root.title("BGMアドオン生成ツール")

    db = Database(paths.db_path())
    try:
        chosen = {"addon": None}

        def on_choose(addon) -> None:
            chosen["addon"] = addon
            root.quit()  # 起動画面の mainloop を抜ける（ウィンドウは壊さない）

        startup = build_startup(root, db, on_choose)
        root.protocol("WM_DELETE_WINDOW", lambda: on_choose(None))
        center_window(root)
        root.mainloop()

        if chosen["addon"] is None:
            return 0

        startup.destroy()
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        root.geometry("980x660")
        center_window(root)
        MainWindow(root, db, chosen["addon"])
        root.mainloop()
    finally:
        db.close()
        try:
            root.destroy()
        except tk.TclError:
            pass
    return 0
