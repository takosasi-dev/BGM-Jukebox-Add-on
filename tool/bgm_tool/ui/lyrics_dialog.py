# -*- coding: utf-8 -*-
"""歌詞（LRC）の打ち込み画面。音源エディタの「歌詞…」から開く。

**LRC の解釈はここに書かない。** 読み書きも警告も `bgm_tool/lyrics.py` が
持っていて、この画面はそれを呼んで出すだけ。同じ解釈を 2 か所に持つと、
**ツールの画面では通ったのにアドオン側で切られる**ことが起き、食い違いに
気づけるのは実機だけになる。

🔴 **警告は常に画面へ出す。** Minecraft のフォントに在るのは、ひらがな・
カタカナ・漢字・ASCII と `、。「」々〆〇` だけ。それ以外は JIS X 0208 に
入っていても**実機では □ になる**（`引き継ぎメモ.md` 4 章）。歌詞はそのまま
アクションバーへ出るので、ここで文字を名指ししないと、入れた本人が気づけるのは
ワールドへ入ったあとになる。行数と 1 行の長さの上限も同じ理由で常に出す
（超えたぶんは**アドオン側で切られる**）。

**保存は音源エディタの「保存して閉じる」とは別**で、`db.set_song_lyrics` を
直接呼ぶ。歌詞は数十行を何度も行き来しながら作るものなので、打ちかけを置いて
帰れないと使えない。だから**中身は弾かない** — 弾くのではなく、警告で伝える。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from .. import lyrics as lyrics_module
from . import screens

#: 警告を測り直すまでの待ち（ミリ秒）。打っている最中に毎文字測らないためのまとめ。
#: `warnings_for` は数十行でも一瞬だが、まとめておけば打鍵の邪魔にならない。
REFRESH_DELAY_MS = 200

#: 読み込むときに試す文字コードの順。外部の歌詞ソフトは cp932 で書くものもある。
_ENCODINGS = ("utf-8-sig", "utf-8", "cp932")


class LyricsDialog(tk.Toplevel):
    """歌詞を打ち込む窓。

    **他の窓を掴まない（`grab_set` しない）。** 打刻は音源エディタが鳴らして
    いる音を聞きながらやるもので、再生を触れなくなったら使えない。
    二重に開かないようにするのは呼び出し側（音源エディタ）の仕事。
    """

    def __init__(self, master, db, song, position_provider=None, on_saved=None):
        super().__init__(master)
        self.db = db
        self.song = song
        #: いまの再生位置（**本体が鳴り始めてからの秒**）を返す係。
        #: `None` を返したら打てる時刻が無い（イントロの中など）。
        self.position_provider = position_provider
        self.on_saved = on_saved
        #: 閉じている最中か。ここが True なら新しい予約を取らない
        #: （画面が消えたあとに発火した予約は Tcl の例外になる）。
        self._closing = False
        self._refresh_after_id: Optional[str] = None
        #: 最後に保存した中身。閉じるときに打ちかけかどうかを見る。
        self._saved_text = str(song.lyrics or "")

        self.title(f"歌詞: {song.display_name}")
        self.geometry("820x620")
        self.minsize(640, 460)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)
        screens.keep_on_screen(self, "820x620")

        self._build()
        self.text.insert("1.0", self._saved_text)
        self._refresh()

    # --- 組み立て -----------------------------------------------------------

    def _build(self) -> None:
        outer = ttk.Frame(self, padding=10)
        outer.grid(row=0, column=0, sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=3)
        outer.rowconfigure(4, weight=1)

        ttk.Label(
            outer,
            justify="left",
            foreground="#666",
            text=(
                "1 行に 1 つ、[分:秒.小数] のあとへ歌詞を書きます（例: [00:12.34]はじまりのうた）。\n"
                "同じ歌詞が何度も出てくる曲は、1 行に時刻を並べて書けます。\n"
                "時刻は本体が鳴り始めてからの秒です（イントロの間は歌詞を出しません）。"
            ),
        ).grid(row=0, column=0, sticky="w")

        # --- 道具 ---
        tools = ttk.Frame(outer)
        tools.grid(row=1, column=0, sticky="ew", pady=(8, 4))
        # **これが無いと秒を手で数えることになる。** 打刻はこの画面の主役。
        ttk.Button(tools, text="今の再生位置を打刻", command=self._stamp).grid(row=0, column=0)
        ttk.Button(tools, text="時刻の順に整える", command=self._tidy).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(tools, text="LRC を読み込む…", command=self._load_file).grid(
            row=0, column=2, padx=(16, 0)
        )
        ttk.Button(tools, text="LRC に書き出す…", command=self._export_file).grid(
            row=0, column=3, padx=(6, 0)
        )
        self.count_label = ttk.Label(tools, text="", foreground="#666")
        self.count_label.grid(row=0, column=4, sticky="w", padx=(16, 0))
        tools.columnconfigure(4, weight=1)

        # --- 歌詞 ---
        body = ttk.LabelFrame(outer, text="歌詞（LRC）", padding=6)
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.text = tk.Text(body, wrap="none", undo=True, height=16)
        self.text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scroll.set)
        # 打つたびに測り直す（まとめてから）。
        self.text.bind("<KeyRelease>", lambda _e: self._schedule_refresh())

        self.note = ttk.Label(outer, text="", foreground="#666")
        self.note.grid(row=3, column=0, sticky="w", pady=(6, 0))

        # --- 警告（常に出す） ---
        warn_box = ttk.LabelFrame(outer, text="実機で起きること", padding=6)
        warn_box.grid(row=4, column=0, sticky="nsew", pady=(6, 0))
        warn_box.columnconfigure(0, weight=1)
        warn_box.rowconfigure(0, weight=1)
        self.warnings = tk.Text(warn_box, wrap="word", height=6, state="disabled")
        self.warnings.grid(row=0, column=0, sticky="nsew")
        warn_scroll = ttk.Scrollbar(warn_box, orient="vertical", command=self.warnings.yview)
        warn_scroll.grid(row=0, column=1, sticky="ns")
        self.warnings.configure(yscrollcommand=warn_scroll.set)

        # --- 締め ---
        footer = ttk.Frame(outer)
        footer.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        footer.columnconfigure(0, weight=1)
        ttk.Button(footer, text="保存", command=self._save).grid(row=0, column=1)
        ttk.Button(footer, text="閉じる", command=self._close).grid(row=0, column=2, padx=(8, 0))

    # --- 中身 ---------------------------------------------------------------

    def current_text(self) -> str:
        return self.text.get("1.0", "end-1c")

    def _replace_text(self, value: str) -> None:
        self.text.delete("1.0", "end")
        self.text.insert("1.0", value)
        self._refresh()

    def _schedule_refresh(self) -> None:
        """**閉じている最中は予約しない。** 残った予約は窓が消えたあとに発火する。"""
        if self._refresh_after_id is not None:
            try:
                self.after_cancel(self._refresh_after_id)
            except tk.TclError:  # pragma: no cover - 既に消えている場合
                pass
            self._refresh_after_id = None
        if self._closing:
            return
        self._refresh_after_id = self.after(REFRESH_DELAY_MS, self._refresh)

    def _refresh(self) -> None:
        """行数の数えと警告を出し直す。**警告はいつでも出ている状態にする。**"""
        self._refresh_after_id = None
        text = self.current_text()
        entries = lyrics_module.parse_lrc(text)
        over = len(entries) > lyrics_module.MAX_LYRIC_LINES
        self.count_label.configure(
            text=f"{len(entries)} 行 / {lyrics_module.MAX_LYRIC_LINES} 行まで",
            foreground="#b91c1c" if over else "#666",
        )

        notes = lyrics_module.warnings_for(text)
        self.warnings.configure(state="normal")
        self.warnings.delete("1.0", "end")
        if notes:
            self.warnings.insert("1.0", "\n".join(f"・{note}" for note in notes))
        else:
            self.warnings.insert(
                "1.0",
                "実機で困るところはありません"
                "（出せる文字は ひらがな・カタカナ・漢字・ASCII と 、。「」々〆〇 だけです）。",
            )
        self.warnings.configure(state="disabled")

    # --- 打刻 ---------------------------------------------------------------

    def _stamp(self) -> None:
        """いまの再生位置を `[mm:ss.xx]` にしてカーソルの位置へ入れる。

        **これが無いと秒を手で数えることになる。** 時刻の形は
        `lyrics.format_lrc` に作らせる（書き出しと同じ形にするため、
        ここで組み立て直さない）。
        """
        position = self.position_provider() if self.position_provider else None
        if position is None:
            self.note.configure(
                text="いまの再生位置では打てません（本体が鳴り始める前を指しています）。",
                foreground="#b91c1c",
            )
            return
        tag = lyrics_module.format_lrc([(float(position), "")])
        self.text.insert("insert", tag)
        self.text.focus_set()
        self.note.configure(text=f"{tag} を入れました", foreground="#666")
        self._refresh()

    def _tidy(self) -> None:
        """時刻の順に並べ替えて書き直す（読み飛ばされる行はここで落ちる）。"""
        text = self.current_text()
        tidied = lyrics_module.format_lrc(lyrics_module.parse_lrc(text))
        dropped = sum(
            1
            for line in text.splitlines()
            if line.strip() and not lyrics_module.parse_lrc(line)
        )
        self._replace_text(tidied)
        if dropped:
            self.note.configure(
                text=f"時刻の無い {dropped} 行は落としました。", foreground="#b91c1c"
            )
        else:
            self.note.configure(text="時刻の順に並べ直しました。", foreground="#666")

    # --- ファイル -----------------------------------------------------------

    def _load_file(self) -> None:
        """外部の歌詞ソフトで作った .lrc を持ち込む。"""
        path = filedialog.askopenfilename(
            parent=self,
            title="LRC を読み込む",
            filetypes=[("歌詞ファイル", "*.lrc"), ("テキスト", "*.txt"), ("すべて", "*.*")],
        )
        if not path:
            return
        if self.current_text().strip() and not messagebox.askyesno(
            "入れ替えます",
            "いま打ってある歌詞を、読み込んだ中身で置き換えます。よろしいですか？",
            parent=self,
        ):
            return
        for encoding in _ENCODINGS:
            try:
                with open(path, "r", encoding=encoding) as handle:
                    body = handle.read()
                break
            except UnicodeDecodeError:
                continue
            except OSError as err:
                messagebox.showerror("読み込めません", str(err), parent=self)
                return
        else:
            messagebox.showerror(
                "読み込めません",
                "文字コードが分かりませんでした（UTF-8 か Shift_JIS で保存し直してください）。",
                parent=self,
            )
            return
        self._replace_text(body)
        self.note.configure(text=f"読み込みました: {path}", foreground="#666")

    def _export_file(self) -> None:
        """打ち込んだ歌詞を .lrc として出す（外部のソフトで続きを作れるように）。"""
        path = filedialog.asksaveasfilename(
            parent=self,
            title="LRC に書き出す",
            defaultextension=".lrc",
            initialfile=f"{self.song.slug}.lrc",
            filetypes=[("歌詞ファイル", "*.lrc"), ("すべて", "*.*")],
        )
        if not path:
            return
        try:
            # 改行は LF で固定する（歌詞ソフトも Minecraft も LF で困らない）。
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(self.current_text())
        except OSError as err:
            messagebox.showerror("書き出せません", str(err), parent=self)
            return
        self.note.configure(text=f"書き出しました: {path}", foreground="#666")

    # --- 保存と締め ---------------------------------------------------------

    def _save(self) -> None:
        """**中身は弾かない。** 打ちかけでも置いて帰れるようにする。"""
        text = self.current_text()
        self.db.set_song_lyrics(self.song.id, text)
        self._saved_text = text
        if self.on_saved is not None:
            self.on_saved(text)
        self.note.configure(text="保存しました", foreground="#0a6")
        self._refresh()

    def _close(self) -> None:
        """打ちかけを黙って捨てない（歌詞は打ち直すのが一番つらい）。"""
        if self.current_text() != self._saved_text and not messagebox.askyesno(
            "保存していません",
            "打ち込んだ歌詞を保存していません。保存せずに閉じますか？",
            parent=self,
        ):
            return
        self.destroy()

    def destroy(self) -> None:
        """予約を畳んでから壊す。**畳む前に印を立てる**（`_schedule_refresh` が見る）。"""
        self._closing = True
        if self._refresh_after_id is not None:
            try:
                self.after_cancel(self._refresh_after_id)
            except tk.TclError:  # pragma: no cover
                pass
            self._refresh_after_id = None
        super().destroy()


def open_lyrics(master, db, song, position_provider=None, on_saved=None) -> LyricsDialog:
    """歌詞の画面を出す。**待たずに返す。**

    音源エディタは鳴らし続けていないと打刻ができないので、ここで
    `wait_window` してしまうと使えない。二重に開かせないのと、閉じるときに
    一緒に畳むのは呼び出し側（音源エディタ）が見ている。
    """
    return LyricsDialog(
        master, db, song, position_provider=position_provider, on_saved=on_saved
    )
