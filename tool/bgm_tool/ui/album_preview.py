# -*- coding: utf-8 -*-
"""通しで試聴する窓（アルバム視聴）。

**1 曲ずつ聴くのと通しで聴くのは別の作業。** 個別の試聴は「この曲の音量は
これでいいか」を見るもので、通し聴きは「曲から曲へ移ったときに違和感がないか」を
見るもの。音量差もつなぎの雰囲気も、並べて聴かないと分からない。

**鳴らすのはパックに入るのと同じ音。** `builder.build_preview` を通すので、
モノラル化・正規化・音量・区間・EQ・エフェクトまで掛かった状態で聞こえる。

**次の曲は鳴らしている間に用意する。** 1 曲の変換は数百 ms かかるので、
曲が終わってから作ると必ず間が空く（音源エディタの窓の先読みと同じ考え方）。
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import List, Optional

from .. import audio, builder, paths, player, tags as tags_module
from . import screens

#: 再生位置を見に行く間隔（ms）。
TICK_MS = 200

#: 曲と曲の間に挟む無音（秒）。**0 にしない。**
#: 続けざまに切り替わると、どこで曲が変わったのか耳で追えない。
GAP_SECONDS = 0.6


class AlbumPreviewWindow(tk.Toplevel):
    def __init__(self, master: tk.Misc, db, addon, on_close=None):
        super().__init__(master)
        self.db = db
        self.addon = addon
        self._on_close = on_close

        self.title(f"通しで試聴: {addon.name}")
        self.geometry("720x520")
        self.minsize(560, 420)
        screens.keep_on_screen(self, "720x520")

        self._player = player.Player()
        self._queue: "queue.Queue" = queue.Queue()
        self._songs: List = []
        self._index = -1
        self._playing = False
        self._paused = False
        self._closing = False
        self._after_id: Optional[str] = None
        self._poll_id: Optional[str] = None
        #: 変換済みの試聴ファイル（曲 id -> パス）。作り直しを避けるために覚える。
        self._ready: dict = {}
        #: 変換を投げた曲 id。二重に投げない。
        self._building: set = set()
        #: 曲の切り替え待ち（無音を挟んでいる最中）か。
        self._gap_id: Optional[str] = None

        self._build()
        self._reload_songs()
        self._poll_queue()
        self.protocol("WM_DELETE_WINDOW", self.close)

    # --- 画面 ---------------------------------------------------------------

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        # --- 対象 ---
        top = ttk.Frame(outer)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text="対象:").grid(row=0, column=0, sticky="w")
        self.scope_var = tk.StringVar(value="すべての曲")
        self.scope_combo = ttk.Combobox(
            top, textvariable=self.scope_var, state="readonly", width=28, values=[]
        )
        self.scope_combo.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.scope_combo.bind("<<ComboboxSelected>>", lambda _e: self._reload_songs())
        ttk.Button(top, text="読み直す", command=self._reload_songs).grid(
            row=0, column=2, padx=(8, 0)
        )

        # --- いま鳴っている曲 ---
        self.now_var = tk.StringVar(value="停止中")
        ttk.Label(outer, textvariable=self.now_var, foreground="#0a6", font=("", 11)).grid(
            row=1, column=0, sticky="w", pady=(10, 0)
        )

        # --- 曲の一覧 ---
        list_box = ttk.Frame(outer)
        list_box.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
        list_box.columnconfigure(0, weight=1)
        list_box.rowconfigure(0, weight=1)

        columns = ("index", "name", "category", "length")
        self.song_list = ttk.Treeview(list_box, columns=columns, show="headings", height=12)
        for column, heading, width, anchor in (
            ("index", "#", 40, "e"),
            ("name", "曲", 260, "w"),
            ("category", "カテゴリ", 140, "w"),
            ("length", "長さ", 70, "e"),
        ):
            self.song_list.heading(column, text=heading)
            self.song_list.column(column, width=width, anchor=anchor)
        self.song_list.grid(row=0, column=0, sticky="nsew")
        self.song_list.bind("<Double-1>", lambda _e: self._play_selected())
        # いま鳴っている曲を目立たせる（一覧が長いと見失う）。
        self.song_list.tag_configure("now", background="#dcfce7")

        scrollbar = ttk.Scrollbar(list_box, orient="vertical", command=self.song_list.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.song_list.configure(yscrollcommand=scrollbar.set)

        # --- 操作 ---
        transport = ttk.Frame(outer)
        transport.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(transport, text="▶ 最初から", command=self._play_from_start).grid(row=0, column=0)
        ttk.Button(transport, text="選んだ曲から", command=self._play_selected).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(transport, text="⏸ 一時停止", command=self._toggle_pause).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Button(transport, text="■ 停止", command=self.stop).grid(row=0, column=3, padx=(6, 0))
        ttk.Button(transport, text="⏮ 前の曲", command=lambda: self._skip(-1)).grid(
            row=0, column=4, padx=(16, 0)
        )
        ttk.Button(transport, text="⏭ 次の曲", command=lambda: self._skip(1)).grid(
            row=0, column=5, padx=(6, 0)
        )

        self.note = ttk.Label(outer, text="", foreground="#666", justify="left")
        self.note.grid(row=4, column=0, sticky="w", pady=(8, 0))
        if not player.AVAILABLE:
            self.note.configure(text="この環境では音を鳴らせません（Windows 以外）。")

    # --- 対象の曲 -----------------------------------------------------------

    def _scope_values(self) -> List[str]:
        values = ["すべての曲"]
        values += [f"カテゴリ: {category.name}" for category in self.addon.categories]
        songs = [song for category in self.addon.categories for song in category.songs]
        values += [f"タグ: {tag}" for tag, _count in tags_module.collect(songs)]
        return values

    def _reload_songs(self) -> None:
        """対象の曲を組み直す。**鳴らしている最中でも止めない**（並びだけ変える）。"""
        try:
            self.addon = self.db.load_addon(self.addon.id)
        except Exception:  # noqa: BLE001 - プロジェクトが消えていても窓は閉じない
            return

        values = self._scope_values()
        self.scope_combo.configure(values=values)
        if self.scope_var.get() not in values:
            self.scope_var.set(values[0])

        scope = self.scope_var.get()
        self._songs = []
        self._categories = {}
        for category in self.addon.categories:
            for song in category.songs:
                if scope.startswith("カテゴリ: ") and category.name != scope[len("カテゴリ: ") :]:
                    continue
                if scope.startswith("タグ: ") and not tags_module.matches(
                    song.tags, [scope[len("タグ: ") :]]
                ):
                    continue
                self._songs.append(song)
                self._categories[song.id] = category.name

        self.song_list.delete(*self.song_list.get_children())
        for index, song in enumerate(self._songs):
            seconds = int(round(song.edited_duration() if song.has_edits() else song.duration_seconds))
            self.song_list.insert(
                "",
                "end",
                iid=str(song.id),
                values=(
                    index + 1,
                    song.display_name,
                    self._categories.get(song.id, ""),
                    f"{seconds // 60}:{seconds % 60:02d}",
                ),
            )
        self._highlight_current()

    def _highlight_current(self) -> None:
        for iid in self.song_list.get_children():
            self.song_list.item(iid, tags=())
        if 0 <= self._index < len(self._songs):
            iid = str(self._songs[self._index].id)
            if self.song_list.exists(iid):
                self.song_list.item(iid, tags=("now",))
                self.song_list.see(iid)

    # --- 再生 ---------------------------------------------------------------

    def _play_from_start(self) -> None:
        if not self._songs:
            messagebox.showinfo("曲がありません", "対象の曲がありません。", parent=self)
            return
        self._start_at(0)

    def _play_selected(self) -> None:
        selection = self.song_list.selection()
        if not selection:
            self._play_from_start()
            return
        song_id = int(selection[0])
        index = next((i for i, song in enumerate(self._songs) if song.id == song_id), None)
        if index is not None:
            self._start_at(index)

    def _start_at(self, index: int) -> None:
        if not player.AVAILABLE:
            messagebox.showinfo(
                "再生できません",
                "この環境では音を鳴らせません（Windows 以外）。",
                parent=self,
            )
            return
        if not 0 <= index < len(self._songs):
            self.stop()
            return
        self._cancel_gap()
        self._index = index
        self._playing = True
        self._paused = False
        self._highlight_current()

        song = self._songs[index]
        self.now_var.set(f"準備しています… {song.display_name}")
        path = self._ready.get(song.id)
        if path is not None and Path(path).is_file():
            self._start_file(path)
        else:
            self._request_build(song, play_now=True)
        # 次の曲は鳴らしている間に作っておく（曲間で待たせない）。
        self._prefetch_next()

    def _start_file(self, path: Path) -> None:
        song = self._songs[self._index]
        try:
            self._player.open(Path(path))
            self._player.play(0)
        except player.PlayerError as err:
            self.note.configure(text=f"再生できません: {err}")
            self._playing = False
            return
        self.now_var.set(
            f"▶ {self._index + 1}/{len(self._songs)}　{song.display_name}"
            f"　§7{self._categories.get(song.id, '')}".replace("§7", "／ ")
        )
        self._schedule_tick()

    def _request_build(self, song, play_now: bool) -> None:
        """試聴用の .ogg を裏で作る。**同じ曲を二重に投げない。**"""
        if song.id in self._building:
            return
        self._building.add(song.id)
        target = paths.preview_dir() / f"{self.addon.slug}_{song.slug}.ogg"
        addon = self.addon
        queue_ = self._queue

        def worker() -> None:
            try:
                builder.build_preview(addon, song, target)
            except (builder.GenerateError, audio.AudioError, OSError) as err:
                queue_.put(("error", (song.id, str(err), play_now)))
                return
            except Exception as err:  # noqa: BLE001 - 8-2: 黙って落とさない
                queue_.put(("error", (song.id, f"予期しないエラー: {err}", play_now)))
                return
            queue_.put(("ready", (song.id, target, play_now)))

        threading.Thread(target=worker, daemon=True).start()

    def _prefetch_next(self) -> None:
        index = self._index + 1
        if 0 <= index < len(self._songs):
            song = self._songs[index]
            if song.id not in self._ready:
                self._request_build(song, play_now=False)

    def _skip(self, delta: int) -> None:
        if not self._songs:
            return
        target = (self._index if self._index >= 0 else 0) + delta
        if 0 <= target < len(self._songs):
            self._start_at(target)

    def _toggle_pause(self) -> None:
        if not self._playing:
            self._play_from_start()
            return
        if self._paused:
            self._player.resume()
            self._paused = False
            self._schedule_tick()
        else:
            self._player.pause()
            self._paused = True
            self.now_var.set(f"一時停止中　{self.now_var.get().lstrip('▶ ')}")

    def stop(self) -> None:
        self._cancel_gap()
        self._playing = False
        self._paused = False
        self._player.close()
        self._cancel_after("_after_id")
        self.now_var.set("停止中")

    # --- 進行の見張り -------------------------------------------------------

    def _schedule_tick(self) -> None:
        self._later("_after_id", TICK_MS, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        if not self._playing or self._paused:
            return
        mode = self._player.mode()
        if mode in ("playing", None):
            self._schedule_tick()
            return
        # 鳴り終わった。少し間を置いてから次の曲へ。
        self._advance_after_gap()

    def _advance_after_gap(self) -> None:
        self._cancel_gap()
        if self._index + 1 >= len(self._songs):
            self.now_var.set("最後まで再生しました")
            self._playing = False
            return
        self.now_var.set("…")
        self._gap_id = self.after(int(GAP_SECONDS * 1000), lambda: self._start_at(self._index + 1))

    def _cancel_gap(self) -> None:
        if self._gap_id is not None:
            try:
                self.after_cancel(self._gap_id)
            except tk.TclError:  # pragma: no cover
                pass
            self._gap_id = None

    # --- キュー -------------------------------------------------------------

    def _poll_queue(self) -> None:
        """ワーカーからの結果を受け取る。**次回予約は必ず finally で取る**
        （1 回の例外で以降の更新が全部止まるのを避ける。音源エディタと同じ理由）。"""
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "ready":
                    song_id, path, play_now = payload
                    self._building.discard(song_id)
                    self._ready[song_id] = path
                    if play_now and self._playing and self._current_song_id() == song_id:
                        self._start_file(path)
                elif kind == "error":
                    song_id, message, play_now = payload
                    self._building.discard(song_id)
                    self.note.configure(text=f"作れませんでした: {message}")
                    if play_now and self._playing and self._current_song_id() == song_id:
                        # 作れない曲で止まらない。次へ送る。
                        self._advance_after_gap()
        except queue.Empty:
            pass
        finally:
            if not self._closing:
                self._poll_id = self.after(60, self._poll_queue)

    def _current_song_id(self):
        if 0 <= self._index < len(self._songs):
            return self._songs[self._index].id
        return None

    # --- 後始末 -------------------------------------------------------------

    def _cancel_after(self, attribute: str) -> None:
        after_id = getattr(self, attribute, None)
        if after_id is None:
            return
        try:
            self.after_cancel(after_id)
        except tk.TclError:  # pragma: no cover
            pass
        setattr(self, attribute, None)

    def _later(self, attribute: str, delay_ms: int, callback) -> None:
        self._cancel_after(attribute)
        if self._closing:
            return
        setattr(self, attribute, self.after(delay_ms, callback))

    def close(self) -> None:
        if self._on_close:
            self._on_close()
        self.destroy()

    def destroy(self) -> None:
        # **畳む前に「閉じている」印を立てる**（音源エディタの destroy と同じ理由。
        # 壊すと <Configure> などから新しい予約が増えるので、取り消すだけでは追いつかない）。
        self._closing = True
        self._cancel_gap()
        for attribute in ("_after_id", "_poll_id"):
            self._cancel_after(attribute)
        self._player.close()
        super().destroy()
