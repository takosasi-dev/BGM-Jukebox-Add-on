# -*- coding: utf-8 -*-
"""音源エディタ（波形を見ながら曲を切って整える画面）。

設計は `音源エディタ設計書.md`。要点だけ再掲する:

* **非破壊。** 保管済みの .ogg は書き換えない。区間とフェードを DB に持ち、
  生成のたびに ffmpeg で掛け直す。何度編集しても元の音質から劣化しない。
* **波形は ffmpeg（showwavespic）に PNG を描かせる。** numpy も PIL も要らない
  （`build.spec` はどちらも除外している）。Tk の `PhotoImage` が PNG を直接読む。
* **再生は MCI（winmm を ctypes で叩く）。** 同梱物は増やさずに、
  一時停止・途中から再生・**推定でない再生位置**が使える（`player.py` を参照）。
  以前は `winsound` だったので、この 3 つがどれも作れなかった。

描画は必ずワーカースレッドで行い、世代番号を付けてキューに積む。
連続ズームで UI が固まらないよう、**最新の要求以外は結果が返っても捨てる**。
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Optional

from .. import (
    analyzer,
    audio,
    builder,
    effects as effects_module,
    equalizer,
    loopfinder,
    paths,
    playcache,
    player,
    preferences,
    prefetch,
    settings as settings_module,
    waveform,
)
from ..limits import LimitError
from ..models import Addon, Song
from . import analyzer_window, pedalboard_canvas, preferences_dialog, screens

#: 変えても**開き直すまで効かない**設定。画面を組み立てるときにしか読まないもの。
#: 黙っていると「設定したのに変わらない」になるので、変えたらそう伝える。
_NEEDS_REOPEN = frozenset({"overview_height", "edit_height", "grab_pixels", "undo_limit"})

#: 音を鳴らせる環境か（Windows 以外は False。波形の編集は使える）。
HAS_WINSOUND = player.AVAILABLE

#: 上段（曲全体）の高さ。ここは伸びない帯なので、これがそのまま高さになる。
OVERVIEW_HEIGHT = 70

#: 仕切りを動かしても、上下のペインをこれより狭くはしない高さ（px）。
#:
#: **ペイン全体の高さ**であってキャンバスの高さではない。上のペインには波形の
#: ほかに数値欄・カット・無音検出・イントロの行が乗っていて、それだけで 330px ほど要る。
#: 450 にしてあるのは、その上で波形に 120px 残すため
#: （イントロと歌詞の行を足したぶん 420 から上げた）。
#:
#: 足りないときは**イコライザのほうを削る**。切る作業が主役なので、
#: 波形が 20px では位置の決めようがない。
MIN_WAVEFORM_PANE = 450
MIN_EQUALIZER_PANE = 260

#: 下段（編集）が**最低これだけは要る**という高さ。
#:
#: **目標ではなく下限。** 下段は仕切り（Panedwindow）の中で伸び縮みするので、
#: ここを大きくすると「窓に入り切らない」の下駄が上がるだけで、狭い窓では
#: 逆に潰れる（実際 190 にしていたころ、1180x860 の窓で 1px まで縮んでいた）。
#: どれだけ広く見たいかは仕切りをドラッグして決める。
EDIT_HEIGHT = 120

#: ハンドルを掴んだと見なす距離（ピクセル）。
#:
#: 細い線をぴったり狙わせると当たらないので、見た目より広く取る。
#: 掴める範囲はグリップ（線の上下の四角）で見えるようにしてある。
GRAB_PIXELS = 10

#: これ以上は寄っても波形の情報が増えない下限（秒）。
MIN_VIEW_SECONDS = 0.5

#: 再生カーソルを動かす間隔（ミリ秒）。
CURSOR_INTERVAL_MS = 30

#: 再生を切り出す窓の長さ（秒）。
#:
#: `winsound` は鳴らす前にファイルを用意する必要があるので、
#: **イコライザを変えたら作り直して鳴らし直す**しかない。5 分の曲を丸ごと
#: 作り直すと 1.1 秒かかって「動かしてから反映されるまでが遅い」になるが、
#: 30 秒ぶんなら 160ms で済む（2026-08-11 に実測）。
#: 窓の終わりが来たら次の窓へ繋ぐ。次の窓は鳴らしている間に先読みしておく。
#:
#: **ffplay に替えれば窓は要らなくなるが、採らなかった。** 実測すると
#: 起動に 179ms、4 分地点へシークすると 516ms かかり、
#: **今の方式（70〜160ms）より反映が遅くなる**（2026-08-12 に実測）。
#: 同梱の LGPL ビルドに ffplay が無く、手元にあるのは GPL 静的ビルド（96MB）で
#: 配布条件も変わってしまう、という事情もある。
#: 窓を長めに取っているのは、繋ぎ目の回数そのものを減らすため。
PLAY_WINDOW_SECONDS = 30.0

#: イコライザを変えてから鳴らし直すまでの待ち（ミリ秒）。
#: スライダーを動かしている最中に何度も作り直さないためのまとめ。
EQ_RESTART_DELAY_MS = 220

#: 元に戻せる回数。これ以上遡ることはまず無い。
UNDO_LIMIT = 50

#: 棒が落ちていく速さ（1 秒あたりの dB）。
#:
#: **落ちるほうだけ遅くする。** 上がるのは即座、下がるのはゆっくり、が
#: メーターの定石。両方即座だと、速い曲で棒がちらついて何も読み取れない。
ANALYZER_FALL_DB_PER_SECOND = 90.0

#: 天井（山）が落ちていく速さ。棒よりさらに遅い。
ANALYZER_PEAK_FALL_DB_PER_SECOND = 24.0

#: 再生バーを掴んで動かしている最中、音を飛ばし直す間隔（秒）。
#:
#: マウスを動かすと 1 秒に数十回イベントが来る。そのたびに装置へシークを投げると
#: シークのやり直しばかりで音が前に進まず、何を聴いているのか分からなくなる。
#: 0.1 秒ごとなら、動かした先の音が続けて聞こえる。
SCRUB_INTERVAL_SECONDS = 0.1

#: 矢印キーでハンドルを動かす幅（秒）。Shift でさらに細かく。
#:
#: ドラッグだけだと画面の解像度に縛られる。5 分の曲を全体表示すると
#: **1 ピクセルが 0.3 秒以上**になり、設計書 1章の動機である
#: 「1 秒だけ余分に切る」調整が出来ない。
NUDGE_SECONDS = 0.1
FINE_NUDGE_SECONDS = 0.01

START_COLOR = "#4ade80"
END_COLOR = "#f87171"
CURSOR_COLOR = "#fde047"
#: イントロの終わり（3 本目の印）。区間の緑／赤とも再生バーの黄とも被らない色。
INTRO_COLOR = "#60a5fa"

#: イントロと本体の印を、これ以上近づけさせない幅（秒）。
#: 区間のハンドル同士に使っている 0.05 秒と同じ。
MIN_INTRO_MARGIN = 0.05

#: 「イントロ→本体の繋ぎ目を試聴」で前後それぞれ何秒ぶん聞かせるか。
#: ループの繋ぎ目（`waveform.SEAM_SECONDS`）と同じ長さにしてある。
INTRO_SEAM_SECONDS = waveform.SEAM_SECONDS

#: 台の「聞こえる範囲」の既定（ブロック）。
#: `addon/BgmJukeboxBP/scripts/constants.js` の `JUKEBOX_RADIUS` と同じ値。
DEFAULT_HEAR_RANGE = 16.0

#: 「聞く距離」で選べる値（ブロック）。0 は手元＝減衰なし。
DISTANCE_CHOICES = (0, 4, 8, 12, 16, 24, 32, 48, 64)


def format_time(seconds: float) -> str:
    """0:30.250 の形。秒だけだと長い曲で位置が掴みにくい。"""
    seconds = max(0.0, float(seconds))
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes}:{rest:06.3f}"


def parse_time(text: str) -> float:
    """`0:30.250` も `30.25` も受け付ける。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("時間を入力してください。")
    if ":" in text:
        minutes, _, rest = text.partition(":")
        try:
            return int(minutes) * 60 + float(rest)
        except ValueError:
            raise ValueError(f"時間として読めません: {text}") from None
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"時間として読めません: {text}") from None


class WaveformEditor(tk.Toplevel):
    def __init__(self, master: tk.Misc, db, addon: Addon, song: Song):
        super().__init__(master)
        self.db = db
        self.addon = addon
        self.song = song
        self.saved = False

        # 編集の対象は「加工なしの保管ファイル」。加工後の音で位置を決めると、
        # 設定を変えるたびに波形と切る位置がずれてしまう。
        self.source = builder.managed_audio_path(addon, song)
        self.duration = float(song.duration_seconds or 0.0)

        self.start = float(song.edit_start or 0.0)
        self.end = float(song.edit_end) if song.edit_end is not None else self.duration
        self.fade_in = float(song.fade_in or 0.0)
        self.fade_out = float(song.fade_out or 0.0)
        #: イントロの終わり（秒）。`None` はイントロ無し。
        #: 区間と同じ流儀で**3 本目の印**として持つ（保存まで DB は触らない）。
        self.intro_end = float(song.intro_end) if song.intro_end is not None else None
        #: 打ち込んだ歌詞（LRC の文字列）。**画面を開いた時点の写し**で、
        #: 実際の保存は歌詞の画面が `db.set_song_lyrics` で直接行う
        #: （打ちかけを置いて帰れるようにするため。区間の保存とは切り離す）。
        self.lyrics_text = str(song.lyrics or "")
        #: 開いている歌詞の画面。二重に開かせない（片方の保存が消える）。
        self._lyrics_dialog = None
        #: 途中から取り除く区間。残りは繋ぎ合わせて 1 曲になる。
        self.cuts = [tuple(pair) for pair in (song.cuts or ())]
        #: ドラッグで作った選択範囲（カットの対象）。
        self.selection: Optional[tuple] = None
        self._select_anchor: Optional[float] = None

        self.view_start = 0.0
        self.view_end = self.duration if self.duration > 0 else 1.0

        self._queue: "queue.Queue" = queue.Queue()
        self._poll_after_id: Optional[str] = None
        self._render_generation = 0
        self._images: dict = {}
        self._drag: Optional[str] = None
        #: 掴んだ位置とハンドルの差（秒）。ドラッグ中これを保って動かす。
        self._drag_offset = 0.0
        self._hover_cursor = ""
        #: 矢印キーで動かす対象のハンドル。ドラッグやクリックで切り替わる。
        self._active_handle = "start"
        self._cursor_time = self.start
        self._play_started_at: Optional[float] = None
        self._play_origin = 0.0
        self._play_limit: Optional[float] = None
        #: 鳴らしている最中か。窓を繋いでいる途中も True。
        self._playing = False
        #: 一時停止中か（`_playing` は True のまま）。
        self._paused = False
        #: 音を出す装置。MCI なので一時停止も途中からの再生もできる。
        self._player = player.Player()
        #: 再生全体の終わり（None は曲の終わりまで）。
        self._play_end: Optional[float] = None
        self._play_generation = 0
        self._prefetched: Optional[tuple] = None
        self._window_after_id: Optional[str] = None
        self._eq_restart_after_id: Optional[str] = None
        #: 元に戻すための履歴。変更する前の状態を積む。
        self._undo_stack: list = []
        #: 隣の曲へ移りたい場合の相手（edit_waveform が見る）。
        self.navigate_to: Optional[int] = None
        self._cursor_after_id: Optional[str] = None
        self._render_after_id: Optional[str] = None
        self._spectrum_after_id: Optional[str] = None
        self._spectrum_generation = 0
        #: 継ぎ目の探索は数秒かかる。二重に走らせない。
        self._seam_searching = False
        #: いま貼っている絵を何ピクセル幅で描いたか（`_drawing_width` を参照）。
        self._image_widths: dict = {}
        #: 閉じている最中か。ここが True なら新しい予約を取らない（`destroy` を参照）。
        self._closing = False

        # --- 設定（プロジェクトを跨いで覚える。`preferences.py` が表を持つ） ---
        self.prefs = preferences.load()
        #: 画面を組み立てるときにしか読まないもの。開いている間は動かさない
        #: （途中で変えると、いま出ている絵と目盛りの基準が食い違う）。
        self._grab_pixels = int(self.prefs.get("grab_pixels", GRAB_PIXELS))
        self._undo_limit = int(self.prefs.get("undo_limit", UNDO_LIMIT))
        self._overview_height = int(self.prefs.get("overview_height", OVERVIEW_HEIGHT))
        self._edit_height = int(self.prefs.get("edit_height", EDIT_HEIGHT))
        #: 再生バーを掴んでいる最中か。掴んでいる間はカーソルを追いかけない
        #: （追いかけると掴んだバーが画面ごと動いて手に付いてこない）。
        self._scrubbing = False
        #: スクラブ中に最後に音を飛ばした時刻。連続で飛ばしすぎないための間引き。
        self._last_scrub_at = 0.0
        # --- スペクトルアナライザー ---
        #: 鳴らしている WAV を読む係。開きっぱなしにする（毎フレーム開くと高い）。
        self._analyzer_reader = analyzer.WavReader()
        #: いま鳴らしている窓のファイル。アナライザーとキャッシュの掃除に使う。
        self._play_path: Optional[Path] = None
        #: 棒の高さ（dB）と、その上に置く山。
        self._analyzer_levels: list = []
        self._analyzer_peaks: list = []
        self._analyzer_after_id: Optional[str] = None
        self._sash_after_id: Optional[str] = None
        self._analyzer_at = 0.0
        #: 別窓のアナライザー。閉じていれば None。
        self._analyzer_window = None
        #: 先読みのために控えてある上段の幅。変わったときだけ書き直す。
        self._remembered_overview_width = int(
            settings_module.load().get("editor_overview_width") or 0
        )

        # イコライザ。区間やフェードと同じく非破壊で、保存するまで DB は触らない。
        self.eq = (song.equalizer or equalizer.Equalizer()).normalized()
        #: エフェクト（残響・音圧・速さ・高さ）。これも保存するまで DB は触らない。
        self.fx = (song.effects or effects_module.Effects()).normalized()
        #: エフェクトのつまみへ値を書き戻している最中か（`_on_fx_slider` を参照）。
        self._fx_syncing = False

        self.title(f"波形編集: {song.display_name}")
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        # 波形とイコライザを同じ画面に置くので、そのぶん縦が要る。
        # **1080p の画面にぎりぎり収まる大きさ**にしてある（タスクバーぶんを引くと
        # 使えるのは 1040 前後）。狭い窓でも仕切りを動かせば波形は確保できる。
        self.geometry("1280x940")
        # ペダルタブの種類が2→3に増え、追加のつまみ（RATE等）も増えたぶん
        # 最小幅を広げてある（以前は1010。実測1,049pxまで伸びた）。
        self.minsize(1060, 740)
        self._restore_window_state()

        self._build()
        self._poll_queue()
        # **`transient` も `grab_set` も掛けない。**
        #
        # `transient` を掛けると Windows ではツールウィンドウ扱いになり、
        # **最大化・最小化のボタンが消える**。この画面は数十分ここに居座って
        # 作業するもので、ダイアログではない。他のアプリと同じように扱えるほうがよい。
        #
        # `grab_set`（他の窓を触れなくする）も外した。最小化できるのに
        # 裏の窓が反応しないのは、固まったようにしか見えない。
        # 代わりに**同じ曲を二重に開かせない**（呼び出し側の `edit_waveform`）。
        self.focus_set()

        if self.duration <= 0:
            messagebox.showerror(
                "編集できません",
                "この曲の長さが分かりません。元ファイルを選び直してから開いてください。",
                parent=self,
            )
            self.after(1, self.destroy)
            return
        if not self.source.is_file():
            messagebox.showerror(
                "編集できません",
                "保管済みの音声ファイルが見つかりません。\n"
                "「更新」で元ファイルを取り込み直してから開いてください。",
                parent=self,
            )
            self.after(1, self.destroy)
            return
        self._request_render()
        self._restore_sash()
        # 開始位置の 1 窓を裏で用意しておく（「▶ 開始位置から」を押したときに待たない）。
        self._prefetch_first_window()
        # 前に開いたままにしていたなら、また出す。
        if settings_module.load().get("analyzer_open") and preferences.get(
            "analyzer_enabled"
        ):
            self.after(1, self._open_analyzer_window)

    # --- エディタ自身の設定 -------------------------------------------------

    def _nudge_step(self, fine: bool) -> float:
        """矢印キーで動かす幅（秒）。Shift 併用なら細かいほう。"""
        key = "fine_nudge_seconds" if fine else "nudge_seconds"
        default = FINE_NUDGE_SECONDS if fine else NUDGE_SECONDS
        return float(self.prefs.get(key, default))

    def _restore_window_state(self) -> None:
        """前に閉じたときの大きさ・位置・最大化を戻す。

        50 曲を詰める作業では**同じ窓を何十回も開き閉じする**。毎回既定の
        大きさで開き直されると、そのたびに広げ直すことになる。

        画面構成が変わる（外付けを外した等）と、覚えた位置が画面の外を指すことが
        ある。そのときは既定に戻す（見えない窓は操作しようがない）。
        **「画面の外」は全モニタを囲む長方形で判断する**（`screens.py`）。
        主モニタの大きさで見ていたころは、副モニタへ持っていった窓が
        「次の曲へ」のたびに主モニタへ引き戻されていた。

        **窓の姿は「設定」ではなく「状態」**なので `settings.json` に直に持っている
        （`preferences.py` の表には出さない — 数字を手で打ちたいものではない）。
        覚えるかどうかだけが設定。
        """
        if not self.prefs.get("remember_window", True):
            return
        state = settings_module.load()
        geometry = str(state.get("editor_geometry") or "")
        if geometry:
            try:
                self.geometry(geometry)
            except tk.TclError:  # pragma: no cover - 壊れた文字列
                pass
            else:
                self.update_idletasks()
                if not self._is_on_screen():
                    self.geometry("1280x940+80+40")
        if state.get("editor_zoomed"):
            try:
                self.state("zoomed")
            except tk.TclError:  # pragma: no cover - Windows 以外
                pass

    def _restore_sash(self) -> None:
        """波形とイコライザの仕切りを置く。

        **要求サイズ任せにしない。** ttk の仕切りは「各ペインの要求サイズから
        始めて、余りを重みで配る」ので、要求を小さくすると余裕のある窓でも
        狭いままになり、要求を大きくすると狭い窓で潰れる。どちらに転んでも
        困るので、**開いたときに自分で位置を決める**。

        前に動かしていればその位置を使う。画面の大きさが変わって外れたときは
        既定（全体の 55%）に戻す — 波形のほうを少し厚く取る。
        """
        try:
            self.update_idletasks()
            height = self.panes.winfo_height()
        except tk.TclError:  # pragma: no cover
            return
        if height <= 1:
            # まだ大きさが決まっていない。決まってから置き直す。
            self._later("_sash_after_id", 60, self._restore_sash)
            return

        stored = 0
        if self.prefs.get("remember_window", True):
            stored = int(settings_module.load().get("editor_sash") or 0)
        wanted = stored or int(height * 0.55)
        # どちらのペインも使い物にならない大きさにはしない。
        # 両立しないときは**波形を優先**（`MIN_WAVEFORM_PANE` の説明を参照）。
        lowest = MIN_WAVEFORM_PANE
        highest = max(lowest, height - MIN_EQUALIZER_PANE)
        try:
            self.panes.sashpos(0, max(lowest, min(wanted, highest)))
        except tk.TclError:  # pragma: no cover - ペインがまだ無い
            pass

    def _schedule_sash_clamp(self) -> None:
        """窓の大きさが変わったら、少し置いてから仕切りを見直す。"""
        if self._closing:
            return
        self._later("_sash_after_id", 120, self._clamp_sash)

    def _clamp_sash(self) -> None:
        """**縮めたときに波形が潰れないよう押し戻す。**

        ttk の仕切りは窓を縮めると位置も比例して詰めるので、放っておくと
        波形のほうが先に無くなる（実測 25px）。下限を割ったときだけ押し戻す —
        それ以外は動かさない（自分でドラッグした位置と喧嘩しないため）。
        """
        self._sash_after_id = None
        try:
            height = self.panes.winfo_height()
            position = self.panes.sashpos(0)
        except tk.TclError:  # pragma: no cover
            return
        if height <= 1:
            return
        lowest = min(MIN_WAVEFORM_PANE, max(1, height - 80))
        if position >= lowest:
            return
        try:
            self.panes.sashpos(0, lowest)
        except tk.TclError:  # pragma: no cover
            pass

    def _remember_sash(self) -> None:
        if not self.prefs.get("remember_window", True):
            return
        try:
            position = self.panes.sashpos(0)
        except tk.TclError:  # pragma: no cover
            return
        if position > 0:
            settings_module.update(editor_sash=int(position))

    def _is_on_screen(self) -> bool:
        """窓の左上が**どれかのモニタの中**に収まっているか。

        **主モニタの大きさで見てはいけない。** Windows の Tk は
        `winfo_screenwidth()` に主モニタの幅しか返さないので、副モニタへ
        持っていった窓（実測でこのマシンは x が -1280〜3840 まである）が
        すべて「画面の外」と判定される。その結果、「次の曲へ」で開き直すたびに
        主モニタへ引き戻されていた。判定は `screens.py` に任せる。
        """
        try:
            x, y = self.winfo_x(), self.winfo_y()
        except tk.TclError:  # pragma: no cover
            return True
        return screens.is_visible_at(self, x, y)

    def _remember_window_state(self) -> None:
        """閉じるときに窓の姿を控える。**最大化中は大きさを上書きしない。**

        最大化した状態の geometry を覚えてしまうと、次に最大化を解いたときに
        画面いっぱいの「普通の窓」になって畳めなくなる。
        """
        if not self.prefs.get("remember_window", True):
            return
        try:
            zoomed = self.state() == "zoomed"
            geometry = "" if zoomed else self.geometry()
        except tk.TclError:  # pragma: no cover - 既に壊れている
            return
        values = {"editor_zoomed": bool(zoomed)}
        if geometry:
            values["editor_geometry"] = geometry
        settings_module.update(**values)
        self._remember_sash()

    def _open_preferences(self) -> None:
        """設定の画面を開く。**曲の内容は何も変えない。**

        曲ごとの設定（区間・EQ・音量）と混ぜないよう別の窓に出す。ここを触っても
        保存の対象にはならないので、「取り消して閉じる」で消えることもない。

        **その場で効くものと、開き直しが要るものがある。** 効かないものを黙って
        いると「設定したのに変わらない」になるので、注記に出す。
        """
        before = dict(self.prefs)
        if not preferences_dialog.open_preferences(self):
            return
        self.prefs = preferences.load()
        self._apply_preferences()

        # 高さや掴める幅は組み立て直さないと変わらない。何が残っているかを言う。
        pending = [
            setting.label
            for setting in preferences.SETTINGS
            if setting.key in _NEEDS_REOPEN
            and before.get(setting.key) != self.prefs.get(setting.key)
        ]
        if pending:
            self.playback_note.configure(
                text="次に開いたときから効きます: " + " / ".join(pending)
            )

    def _apply_preferences(self) -> None:
        """設定のうち、開いたままでも効かせられるものを反映する。"""
        self.packed_sound_var.set(bool(self.prefs.get("editor_packed_sound", True)))
        self.spectrogram_var.set(bool(self.prefs.get("editor_spectrogram", True)))
        self._on_spectrogram_toggled()
        # 帯域の測り方（窓の数・長さ）が変わっていても、これで測り直される。
        self._schedule_spectrum()
        if self._playing:
            self._schedule_eq_restart()

    # --- 画面の組み立て -----------------------------------------------------

    def _build(self) -> None:
        """波形とイコライザを 1 画面に並べる。

        最初はタブで分けていたが、**切る作業と音を作る作業は行き来する**ので
        （EQ を触ってから繋ぎ目を聞き直す、など）分けると却って手間が増えた。
        1 画面に置いて、波形のほうも EQ を掛けた結果を出す。

        **波形とイコライザの間は動かせる仕切り（Panedwindow）にしてある。**
        素の `grid` で縦に積んでいたころ、窓に入り切らないと
        **重みの付いた行（＝下段の波形）が真っ先に潰れた**。実測で 1x1 まで
        縮んでいて、波形がまったく見えない状態になっていた（実際そう報告された）。
        仕切りなら、足りないぶんは両方から少しずつ取られるし、
        どちらを広く見たいかをその場で決められる。
        """
        outer = ttk.Frame(self, padding=12)
        outer.grid(sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        self.panes = ttk.Panedwindow(outer, orient="vertical")
        self.panes.grid(row=0, column=0, sticky="nsew")

        root = ttk.Frame(self.panes)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        # 波形のほうを厚めに取る（切る作業が主役）。
        self.panes.add(root, weight=3)
        # 縮めたときに波形が潰れないよう押し戻す（`_clamp_sash` を参照）。
        self.panes.bind("<Configure>", lambda _e: self._schedule_sash_clamp())

        # --- 上段: 曲全体 ---
        overview_box = ttk.LabelFrame(root, text="全体（クリック / ドラッグで表示位置を動かします）", padding=6)
        overview_box.grid(row=0, column=0, sticky="ew")
        overview_box.columnconfigure(0, weight=1)
        self.overview = tk.Canvas(
            overview_box, height=self._overview_height, background=waveform.BACKGROUND_COLOR,
            highlightthickness=0,
        )
        self.overview.grid(row=0, column=0, sticky="ew")
        self.overview.bind("<Configure>", lambda _e: self._schedule_render())
        self.overview.bind("<Button-1>", self._on_overview_click)
        self.overview.bind("<B1-Motion>", self._on_overview_click)

        # --- 下段: 編集 ---
        edit_box = ttk.LabelFrame(
            root,
            text=(
                "編集（ハンドルをドラッグ / 黄色い再生バーを掴むとその場所へ / "
                "ホイールでズーム / Shift+ホイールで左右 / "
                "←→ で 0.1 秒・Shift+←→ で 0.01 秒 / Tab で対象切替 / "
                "Space で再生・停止 / F2 で A/B）"
            ),
            padding=6,
        )
        edit_box.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        edit_box.columnconfigure(0, weight=1)
        edit_box.rowconfigure(0, weight=1)
        self.edit = tk.Canvas(
            edit_box, height=self._edit_height, background=waveform.BACKGROUND_COLOR, highlightthickness=0
        )
        self.edit.grid(row=0, column=0, sticky="nsew")
        self.edit.bind("<Configure>", lambda _e: self._schedule_render())
        self.edit.bind("<Button-1>", self._on_edit_press)
        self.edit.bind("<B1-Motion>", self._on_edit_drag)
        self.edit.bind("<ButtonRelease-1>", self._on_edit_release)
        self.edit.bind("<Motion>", self._on_edit_motion)
        self.edit.bind("<MouseWheel>", self._on_wheel)
        self.edit.bind("<Shift-MouseWheel>", self._on_shift_wheel)

        # キー操作はウィンドウ全体で拾う（波形にフォーカスを当てさせない）。
        # ただし数値欄に入力中は横取りしない（下の _keys_are_for_canvas を参照）。
        for sequence, handler in (
            ("<Left>", lambda e: self._nudge(-1, e)),
            ("<Right>", lambda e: self._nudge(1, e)),
            ("<Shift-Left>", lambda e: self._nudge(-1, e)),
            ("<Shift-Right>", lambda e: self._nudge(1, e)),
            ("<space>", self._on_space),
            ("<Tab>", self._on_tab),
            ("<Control-z>", self._undo),
            # A/B は片手で押せる場所に置く（聴き比べは何十回も繰り返す）。
            ("<F2>", self._on_ab_key),
        ):
            self.bind(sequence, handler)

        # --- 再生（タブの外。どちらのタブからも使う） ---
        transport = ttk.Frame(outer)
        transport.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        # **開始位置からの再生を独立して置く。** 「選択範囲を試聴」は終了位置で
        # 止まるが、「この曲が実際にどう始まるか」を頭出しして確かめたいことが多い。
        ttk.Button(transport, text="▶ 開始位置から", command=self._play_from_start).grid(
            row=0, column=0
        )
        ttk.Button(transport, text="ここから再生", command=self._play_from_cursor).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(transport, text="選択範囲を試聴", command=self._play_selection).grid(
            row=0, column=2, padx=(6, 0)
        )
        # ループの繋ぎ目は耳でしか判断できない。実機へ入らずに確かめられるようにする。
        ttk.Button(transport, text="↻ 繋ぎ目を試聴", command=self._play_loop_seam).grid(
            row=0, column=3, padx=(6, 0)
        )
        # 耳で探すと数十回の試聴になる。総当たりで当てさせたほうが速い。
        ttk.Button(transport, text="継ぎ目を自動で探す", command=self._find_loop_seam).grid(
            row=0, column=4, padx=(6, 0)
        )
        ttk.Button(transport, text="⏸ 一時停止", command=self._toggle_pause).grid(
            row=0, column=5, padx=(6, 0)
        )
        ttk.Button(transport, text="■ 停止", command=self._stop_playback).grid(row=0, column=6, padx=(6, 0))
        ttk.Separator(transport, orient="vertical").grid(row=0, column=7, sticky="ns", padx=10)
        ttk.Label(transport, text="ズーム:").grid(row=0, column=8)
        ttk.Button(transport, text="＋", width=3, command=lambda: self._zoom(0.5)).grid(row=0, column=9)
        ttk.Button(transport, text="－", width=3, command=lambda: self._zoom(2.0)).grid(row=0, column=10)
        ttk.Button(transport, text="全体", width=6, command=self._zoom_all).grid(row=0, column=11, padx=(4, 0))

        # **2 行に分ける。** 1 行に並べると横が 1,188px 必要になり、
        # 窓の幅（1,180）に収まらずに右端のボタンがはみ出していた（実測）。
        # 「鳴らす」と「聴き方を選ぶ」で切るのが自然な切れ目。
        options_row = ttk.Frame(transport)
        options_row.grid(row=1, column=0, columnspan=12, sticky="w", pady=(6, 0))

        # **既定でパックに入る音そのものを鳴らす。** 以前は軽さを優先して
        # 「素の音 + EQ」を既定にしていたが、聴いている音と配る音が違うと、
        # モノラル化やラウドネス正規化で印象が変わったことに実機まで気づけない。
        # 外すと EQ だけになり、EQ の効きを素の音で確かめられる。
        self.packed_sound_var = tk.BooleanVar(
            value=bool(self.prefs.get("editor_packed_sound", True))
        )
        ttk.Checkbutton(
            options_row,
            text="パックに入る音で聴く",
            variable=self.packed_sound_var,
            command=self._on_packed_sound_changed,
        ).grid(row=0, column=0)
        # **鳴らしたまま素の音と配る音を行き来できるようにする。** チェックを
        # 押しても同じことはできるが、A/B は「同じ場所を続けて聴き比べる」もので、
        # 手が届く場所に 1 つのキーで置いてあるかどうかで使う回数が変わる。
        ttk.Button(options_row, text="A/B (F2)", width=8, command=self._toggle_packed_sound).grid(
            row=0, column=1, padx=(6, 0)
        )
        # アナライザーは別窓。ここに置いてあるのは出し入れのボタンだけ。
        self.analyzer_button = ttk.Button(
            options_row, text="いま鳴っている音…", command=self._toggle_analyzer_window
        )
        self.analyzer_button.grid(row=0, column=2, padx=(16, 0))
        ttk.Button(options_row, text="設定…", width=7, command=self._open_preferences).grid(
            row=0, column=3, padx=(6, 0)
        )

        # --- 離れて聞いた音 ---
        #
        # 🔴 **Minecraft は距離で音がこもらない。** 低域だけ残る等は起きず、
        # 距離で変わるのは**音量だけ**。だからフィルタは掛けず、
        # `gain = max(0, 1 - 距離 / 聞こえる範囲)` で音量を落とすだけにする。
        # **近似であることは画面に書く**（実機の減衰そのままだと思われると、
        # 「ここで聞こえたのに実機で聞こえない」の原因を取り違える）。
        distance_row = ttk.Frame(options_row)
        distance_row.grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))
        ttk.Label(distance_row, text="聞く距離").grid(row=0, column=0, sticky="w")
        self.distance_var = tk.StringVar(value="手元")
        distance_box = ttk.Combobox(
            distance_row,
            textvariable=self.distance_var,
            state="readonly",
            width=8,
            values=[self._distance_label(value) for value in DISTANCE_CHOICES],
        )
        distance_box.grid(row=0, column=1, sticky="w", padx=(6, 0))
        distance_box.bind("<<ComboboxSelected>>", lambda _e: self._on_distance_changed())
        ttk.Label(distance_row, text="聞こえる範囲").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.hear_range_var = tk.StringVar(value=f"{DEFAULT_HEAR_RANGE:g}")
        hear_range_entry = ttk.Entry(distance_row, textvariable=self.hear_range_var, width=6)
        hear_range_entry.grid(row=0, column=3, sticky="w", padx=(6, 0))
        hear_range_entry.bind("<Return>", lambda _e: self._on_distance_changed())
        hear_range_entry.bind("<FocusOut>", lambda _e: self._on_distance_changed())
        self.distance_note = ttk.Label(distance_row, text="", foreground="#666")
        self.distance_note.grid(row=0, column=4, sticky="w", padx=(12, 0))
        self._refresh_distance_note()

        self.playback_note = ttk.Label(options_row, text="", foreground="#666")
        self.playback_note.grid(row=0, column=4, padx=(16, 0))
        if not HAS_WINSOUND:
            self.playback_note.configure(text="この環境では再生できません（波形の編集は使えます）")

        # --- 数値欄 ---
        values = ttk.Frame(root)
        values.grid(row=2, column=0, sticky="ew", pady=(10, 0))

        self.start_var = tk.StringVar(value=format_time(self.start))
        self.end_var = tk.StringVar(value=format_time(self.end))
        self.fade_in_var = tk.StringVar(value=f"{self.fade_in:.1f}")
        self.fade_out_var = tk.StringVar(value=f"{self.fade_out:.1f}")

        for column, (label, variable) in enumerate(
            (("開始", self.start_var), ("終了", self.end_var))
        ):
            ttk.Label(values, text=label).grid(row=0, column=column * 2, sticky="w", padx=(0 if column == 0 else 16, 0))
            entry = ttk.Entry(values, textvariable=variable, width=12)
            entry.grid(row=0, column=column * 2 + 1, sticky="w", padx=(6, 0))
            entry.bind("<Return>", lambda _e: self._apply_entries())
            entry.bind("<FocusOut>", lambda _e: self._apply_entries())

        self.length_var = tk.StringVar()
        ttk.Label(values, textvariable=self.length_var, foreground="#0a6").grid(
            row=0, column=4, sticky="w", padx=(16, 0)
        )

        # 矢印キーの対象がどちらかは、押してみないと分からないと困る。
        self.handle_label = ttk.Label(values, text="", foreground="#666")
        self.handle_label.grid(row=0, column=5, sticky="w", padx=(16, 0))
        self._set_active_handle(self._active_handle)
        self._update_selection_label()

        ttk.Label(values, text="フェードイン(秒)").grid(row=1, column=0, sticky="w", pady=(8, 0))
        fade_in_entry = ttk.Entry(values, textvariable=self.fade_in_var, width=12)
        fade_in_entry.grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(8, 0))
        fade_in_entry.bind("<Return>", lambda _e: self._apply_entries())
        fade_in_entry.bind("<FocusOut>", lambda _e: self._apply_entries())

        ttk.Label(values, text="フェードアウト(秒)").grid(row=1, column=2, sticky="w", padx=(16, 0), pady=(8, 0))
        fade_out_entry = ttk.Entry(values, textvariable=self.fade_out_var, width=12)
        fade_out_entry.grid(row=1, column=3, sticky="w", padx=(6, 0), pady=(8, 0))
        fade_out_entry.bind("<Return>", lambda _e: self._apply_entries())
        fade_out_entry.bind("<FocusOut>", lambda _e: self._apply_entries())

        # 音量は曲ごとの設定をそのまま触る（エディタ専用の値は増やさない）。
        ttk.Label(values, text="音量").grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.volume_var = tk.DoubleVar(value=float(self.song.volume))
        volume_scale = ttk.Scale(
            values, from_=0.0, to=1.0, variable=self.volume_var, command=lambda _v: self._update_volume_label()
        )
        volume_scale.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(6, 0), pady=(8, 0))
        self.volume_label = ttk.Label(values, text="")
        self.volume_label.grid(row=2, column=4, sticky="w", padx=(16, 0), pady=(8, 0))
        values.columnconfigure(3, weight=1)
        self._update_volume_label()

        # --- カット（途中を取り除く） ---
        cut_row = ttk.Frame(root)
        cut_row.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(cut_row, text="波形をドラッグで範囲選択 →").grid(row=0, column=0, sticky="w")
        ttk.Button(cut_row, text="✂ 選択範囲をカット", command=self._cut_selection).grid(
            row=0, column=1, padx=(8, 0)
        )
        ttk.Button(cut_row, text="カットを 1 つ戻す", command=self._undo_cut).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Button(cut_row, text="カットを全部戻す", command=self._clear_cuts).grid(
            row=0, column=3, padx=(6, 0)
        )
        self.cut_label = ttk.Label(cut_row, text="", foreground="#666")
        self.cut_label.grid(row=0, column=4, sticky="w", padx=(16, 0))

        # --- 無音の自動検出 ---
        detect = ttk.Frame(root)
        detect.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(
            detect, text="無音を検出して開始/終了に入れる", command=self._detect_silence
        ).grid(row=0, column=0)
        ttk.Label(detect, text="しきい値(dB)").grid(row=0, column=1, padx=(12, 0))
        self.noise_var = tk.StringVar(
            value=f'{self.prefs.get("silence_noise_db", audio.DEFAULT_SILENCE_NOISE_DB):.0f}'
        )
        ttk.Entry(detect, textvariable=self.noise_var, width=6).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(detect, text="最短(秒)").grid(row=0, column=3, padx=(12, 0))
        self.min_silence_var = tk.StringVar(
            value=f'{self.prefs.get("silence_min_seconds", audio.DEFAULT_SILENCE_MIN_SECONDS):g}'
        )
        ttk.Entry(detect, textvariable=self.min_silence_var, width=6).grid(row=0, column=4, padx=(6, 0))
        self.detect_note = ttk.Label(detect, text="", foreground="#666")
        self.detect_note.grid(row=0, column=5, padx=(12, 0))

        # --- イントロ（3 本目の印）と歌詞 ---
        #
        # **区間と同じ流儀で扱う。** イントロの終わりは「開始」「終了」と並ぶ
        # 3 本目の印で、ドラッグでも矢印キー（Tab で対象切替）でも動かせる。
        # 別の画面へ隔離すると、区間を動かしたときに一緒に見えない。
        intro = ttk.Frame(root)
        intro.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(intro, text="イントロの終わり").grid(row=0, column=0, sticky="w")
        self.intro_var = tk.StringVar(value=self._intro_entry_text())
        intro_entry = ttk.Entry(intro, textvariable=self.intro_var, width=12)
        intro_entry.grid(row=0, column=1, sticky="w", padx=(6, 0))
        intro_entry.bind("<Return>", lambda _e: self._apply_intro_entry())
        intro_entry.bind("<FocusOut>", lambda _e: self._apply_intro_entry())
        ttk.Button(intro, text="ここに置く", command=self._set_intro_here).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Button(intro, text="イントロを外す", command=self._clear_intro).grid(
            row=0, column=3, padx=(6, 0)
        )
        # **イントロを付けて一番不安になるのがこの繋ぎ目。** 耳でしか判断できず、
        # これが無いと実機に入るまで分からない（ループの繋ぎ目と同じ事情）。
        ttk.Button(
            intro, text="イントロ→本体の繋ぎ目を試聴", command=self._play_intro_seam
        ).grid(row=0, column=4, padx=(16, 0))
        # 歌詞はここから。区間と同じ画面に置くのは、打刻が再生位置に乗るため。
        self.lyrics_button = ttk.Button(intro, text="歌詞…", command=self._open_lyrics)
        self.lyrics_button.grid(row=0, column=5, padx=(16, 0))
        self.intro_note = ttk.Label(intro, text="", foreground="#666")
        self.intro_note.grid(row=1, column=0, columnspan=6, sticky="w", pady=(4, 0))
        self._refresh_intro_note()
        self._refresh_lyrics_button()

        # --- 音づくり（仕切りの下側。イコライザとエフェクト） ---
        self._build_sound_panel(self.panes)

        # --- ボタン ---
        buttons = ttk.Frame(outer)
        buttons.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        buttons.columnconfigure(3, weight=1)
        # 曲を跨いで詰める作業が途切れないように、隣の曲へ直接移れるようにする。
        self.prev_button = ttk.Button(
            buttons, text="← 前の曲（保存）", command=lambda: self._navigate(-1)
        )
        self.prev_button.grid(row=0, column=0)
        self.next_button = ttk.Button(
            buttons, text="次の曲へ（保存）→", command=lambda: self._navigate(1)
        )
        self.next_button.grid(row=0, column=1, padx=(6, 0))
        ttk.Button(buttons, text="元に戻す (Ctrl+Z)", command=self._undo).grid(
            row=0, column=2, padx=(20, 0)
        )

        ttk.Button(buttons, text="編集を解除", command=self._clear_edits).grid(row=0, column=4, padx=(0, 12))
        ttk.Button(buttons, text="取り消して閉じる", command=self._cancel).grid(row=0, column=5)
        ttk.Button(buttons, text="保存して閉じる", command=self._save).grid(row=0, column=6, padx=(8, 0))

        # --- 曲を選ぶ・写す・書き出す ---
        #
        # **隣へ 1 曲ずつだけでは足りない。** 50 曲あるカタログで
        # 「20 番目に戻る」のに 20 回押させるのは無理がある。ここから
        # 直接飛べるようにする（飛ぶ前に保存するのは「次の曲へ」と同じ）。
        tools = ttk.Frame(outer)
        tools.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        tools.columnconfigure(2, weight=1)
        ttk.Label(tools, text="曲:").grid(row=0, column=0, sticky="w")
        self.song_choice_var = tk.StringVar()
        self.song_combo = ttk.Combobox(
            tools, textvariable=self.song_choice_var, state="readonly", width=44, values=[]
        )
        self.song_combo.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self.song_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_song_selected())

        copy_row = ttk.Frame(tools)
        copy_row.grid(row=0, column=2, sticky="e")
        ttk.Button(copy_row, text="この曲の設定をコピー", command=self._copy_settings).grid(
            row=0, column=0
        )
        self.paste_button = ttk.Button(
            copy_row, text="貼り付け", command=self._paste_settings
        )
        self.paste_button.grid(row=0, column=1, padx=(6, 0))
        ttk.Button(copy_row, text="この曲を複製…", command=self._duplicate_song).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Button(copy_row, text="書き出し…", command=self._export_song).grid(
            row=0, column=3, padx=(16, 0)
        )
        self.copy_note = ttk.Label(tools, text="", foreground="#666")
        self.copy_note.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

        self._update_navigation()
        self._refresh_paste_button()

        self._update_length_label()

    # --- イコライザ ---------------------------------------------------------

    def _build_sound_panel(self, panes) -> None:
        """音づくり（イコライザとエフェクト）を仕切りの下側に置く。

        **2 つはタブで分ける。** 並べて置くと縦がもう一段要り、その場所は
        波形から取るしかない（一度そうして波形が潰れた）。一方で、
        **波形とは分けない** — 切る作業と音づくりは行き来するので、
        別の画面にすると却って手間が増える。

        エフェクトのほうは、掛かっていればタブの名前で分かるようにする
        （閉じているタブの中で音が変わっていると気づけない）。
        """
        panel = ttk.Frame(panes)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        panes.add(panel, weight=2)

        self.sound_tabs = ttk.Notebook(panel)
        self.sound_tabs.grid(row=0, column=0, sticky="nsew")
        self._build_equalizer_panel(self.sound_tabs)
        self._build_effects_panel(self.sound_tabs)
        self._build_pedal_panel(self.sound_tabs)
        self._build_routing_panel(self.sound_tabs)
        self._refresh_effects_tab_title()

    def _build_equalizer_panel(self, parent) -> None:
        """イコライザ一式。左に操作、右にいま出ている帯域を並べる。

        タブの 1 枚目に入る。素の `grid` で縦に積んでいたころは、
        窓に入り切らないと**波形のほうが先に潰れていた**。
        """
        tab = ttk.Frame(parent, padding=8)
        parent.add(tab, text="イコライザ")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(3, weight=1)

        # --- 形の切り替え ---
        head = ttk.Frame(tab)
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text="形:").grid(row=0, column=0, sticky="w")
        self.eq_mode_var = tk.StringVar(value=self.eq.mode)
        for index, (value, label) in enumerate(
            (
                (equalizer.MODE_OFF, "使わない"),
                (equalizer.MODE_GRAPHIC, "10バンド"),
                (equalizer.MODE_PARAMETRIC, "パラメトリック"),
            )
        ):
            ttk.Radiobutton(
                head,
                text=label,
                value=value,
                variable=self.eq_mode_var,
                command=self._on_eq_mode_changed,
            ).grid(row=0, column=index + 1, padx=(8, 0))

        ttk.Label(head, text="低域カット:").grid(row=0, column=5, sticky="w", padx=(24, 0))
        self.highpass_var = tk.StringVar(
            value="なし" if self.eq.highpass == 0 else f"{self.eq.highpass}Hz"
        )
        highpass = ttk.Combobox(
            head,
            textvariable=self.highpass_var,
            state="readonly",
            width=8,
            values=["なし"] + [f"{hz}Hz" for hz in equalizer.HIGHPASS_CHOICES if hz],
        )
        highpass.grid(row=0, column=6, padx=(6, 0))
        highpass.bind("<<ComboboxSelected>>", lambda _e: self._on_highpass_changed())
        ttk.Label(
            head,
            text="※ 低域カットは「使わない」でも効きます",
            foreground="#666",
        ).grid(row=0, column=7, padx=(12, 0))
        # **「動かしたのに掛かっていない」を目立たせる。**
        # スライダーを動かしても形が「使わない」なら音は変わらない（設計どおり）。
        # 小さな注記だけでは気づかれず、「アナライザーが反応しない」という
        # 遠い形で報告された。掛かっていないときは赤で言い切る。
        self.eq_inactive_note = ttk.Label(head, text="", foreground="#c00")
        self.eq_inactive_note.grid(row=1, column=0, columnspan=8, sticky="w", pady=(4, 0))

        # --- プリセット ---
        presets = ttk.Frame(tab)
        presets.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(presets, text="プリセット:").grid(row=0, column=0, sticky="w")
        for index, (name, description, settings) in enumerate(equalizer.PRESETS):
            button = ttk.Button(
                presets,
                text=name,
                command=lambda s=settings: self._apply_preset_with_undo(s),
            )
            button.grid(row=0, column=index + 1, padx=(6, 0))
            _Tooltip(button, description)
        ttk.Button(presets, text="平らに戻す", command=self._flatten_eq).grid(
            row=0, column=len(equalizer.PRESETS) + 1, padx=(20, 0)
        )

        # --- 自分で作ったプリセット ---
        #
        # **組み込みのプリセットだけでは足りない。** 同じ素材から 50 曲を作ると、
        # 「この素材にはこの EQ」が決まってくる。それを毎回スライダーで組み直すのは
        # 割に合わないし、組み直すたびに少しずつ違うものになる。
        #
        # **プロジェクトではなくアプリ側に持つ**（`settings.load_eq_presets`）。
        # 好みは作るアドオンが変わっても持ち越したい。
        mine = ttk.Frame(tab)
        mine.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ttk.Label(mine, text="自分のプリセット:").grid(row=0, column=0, sticky="w")
        self.user_preset_var = tk.StringVar()
        self.user_preset_combo = ttk.Combobox(
            mine, textvariable=self.user_preset_var, state="readonly", width=22, values=[]
        )
        self.user_preset_combo.grid(row=0, column=1, padx=(6, 0))
        self.user_preset_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._apply_user_preset()
        )
        ttk.Button(mine, text="呼び出す", command=self._apply_user_preset).grid(
            row=0, column=2, padx=(6, 0)
        )
        ttk.Button(mine, text="今の設定を保存…", command=self._save_user_preset).grid(
            row=0, column=3, padx=(6, 0)
        )
        ttk.Button(mine, text="削除", command=self._delete_user_preset).grid(
            row=0, column=4, padx=(6, 0)
        )
        ttk.Label(
            mine,
            text="※ パラメトリックのバンドごと保存されます",
            foreground="#666",
        ).grid(row=0, column=5, sticky="w", padx=(12, 0))
        self._reload_user_presets()

        # --- バンドの操作（左）と分布（右）を横に並べる ---
        body = ttk.Frame(tab)
        body.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self.eq_body = ttk.Frame(body)
        self.eq_body.grid(row=0, column=0, sticky="nw")

        self.graphic_frame = ttk.Frame(self.eq_body)
        self.graphic_frame.grid(row=0, column=0, sticky="ew")
        self._build_graphic_sliders(self.graphic_frame)

        self.parametric_frame = ttk.Frame(self.eq_body)
        self.parametric_frame.grid(row=0, column=0, sticky="ew")
        self._build_parametric_table(self.parametric_frame)

        # --- 周波数の分布 ---
        #
        # **2 つを同時に出す。** どちらか一方では足りない:
        #
        # * 折れ線（10 バンド）… スライダーと同じ並びなので、どのつまみが
        #   どこに効くかが対応付く。ただし曲全体をならした値なので、
        #   「サビだけ低音が出る」といった時間の変化は消える
        # * スペクトログラム（時間×周波数）… 時間の変化は見えるが、
        #   「どの帯域が全体として大きいか」は読み取りにくい
        #
        # 以前は切り替え式で折れ線だけを既定にしていたが、切り替えるたびに
        # ffmpeg を待つことになり、見比べられなかった。両方描いても
        # 実測 3 分で 732ms + 166ms なので、裏で回すぶんには待たされない。
        self.spectrogram_var = tk.BooleanVar(
            value=bool(self.prefs.get("editor_spectrogram", True))
        )
        spectrum_box = ttk.LabelFrame(body, text="いま出ている音の帯域（EQ を掛けたあと）", padding=6)
        spectrum_box.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        spectrum_box.columnconfigure(0, weight=1)
        spectrum_box.rowconfigure(0, weight=2)
        spectrum_box.rowconfigure(1, weight=3)

        # **高さは「最低これだけ」の意味で小さく取る。** キャンバスの `height` は
        # 要求値で、重み付きの行に置けば余っているぶんだけ伸びる。大きく要求すると、
        # 窓が狭いときに**波形のほうから場所を奪う**（実際そうなっていた）。
        self.spectrum = tk.Canvas(
            spectrum_box, height=80, width=420,
            background=waveform.BACKGROUND_COLOR, highlightthickness=0,
        )
        self.spectrum.grid(row=0, column=0, sticky="nsew")
        self.spectrum.bind("<Configure>", lambda _e: self._schedule_spectrum())

        self.spectrogram = tk.Canvas(
            spectrum_box, height=70, width=420,
            background=waveform.BACKGROUND_COLOR, highlightthickness=0,
        )
        self.spectrogram.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.spectrogram.bind("<Configure>", lambda _e: self._schedule_spectrum())

        footer = ttk.Frame(spectrum_box)
        footer.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(
            footer,
            text="時間ごとの分布（スペクトログラム）も出す",
            variable=self.spectrogram_var,
            command=self._on_spectrogram_toggled,
        ).grid(row=0, column=0, sticky="w")
        self.spectrum_note = ttk.Label(footer, text="", foreground="#666")
        self.spectrum_note.grid(row=0, column=1, sticky="w", padx=(16, 0))

        # **スペクトルアナライザーは別の窓に出す。**
        #
        # 最初はここへ並べたが、**波形が潰れた**（縦は有限で、下段の編集領域から
        # 取るしかない）。切る作業の主役は波形なので、そちらを削るのは順序が逆。
        # 別窓なら好きな大きさにできるし、要らないときは閉じておける。
        # 開いているかどうかは覚えるので、毎回開き直す手間も無い。

        self._sync_eq_mode()

    # --- エフェクト ---------------------------------------------------------

    def _make_scroll_tab(self, parent, title: str) -> ttk.Frame:
        """縦に積んだだけで済むタブを、はみ出しても操作できる形で作る。

        エフェクト/ペダルタブはつまみが縦に積み重なる一方で、上下の仕切り
        （波形とのペインの境目）はユーザーがドラッグでいくらでも狭くできる。
        中身の高さが窓の高さを超えると、詰め込むタブほど**下のほうが
        見切れて掴めなくなる**（実際に報告された）。Canvas+Scrollbar で
        包み、中身はいつもどおり `grid` するだけで済むようにする。
        イコライザ/繋ぎ替えタブは中に伸縮するキャンバス（分布グラフ・
        ボード）を持ち、スクロールと「余った分だけ伸びる」が競合するので
        対象に含めない。
        """
        outer = ttk.Frame(parent)
        parent.add(outer, text=title)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        canvas = tk.Canvas(outer, highlightthickness=0)
        scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        inner = ttk.Frame(canvas, padding=8)
        inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind(
            "<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        canvas.bind(
            "<Configure>", lambda e: canvas.itemconfigure(inner_id, width=e.width)
        )

        def _on_wheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", _on_wheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

        return inner

    def _build_effects_panel(self, parent) -> None:
        """速さ・高さ。タブの 2 枚目。

        **残響・音圧・歪み等はここには無い。** それらはすべて「ペダル」タブ
        （繋ぎ替えタブのボードに挿した箱をクリックして編集する）へ移した
        — 同じ種類を重ねがけできるようにしたので、値が1種類しか持てない
        このタブの形とは合わなくなったため。速さと高さだけは曲全体に1つ
        しか意味を持たないので、ここに残してある。

        速さと高さは**曲の長さに関わる**ので、注意書きを添える。
        """
        tab = self._make_scroll_tab(parent, "エフェクト")
        tab.columnconfigure(0, weight=1)

        self.fx_vars = {}

        frame = ttk.LabelFrame(tab, text="速さと高さ", padding=8)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(1, weight=1)

        self._add_fx_slider(
            frame, row=0, key="speed", label="速さ",
            low=effects_module.MIN_SPEED, high=effects_module.MAX_SPEED,
            unit="倍", digits=2,
        )
        self._add_fx_slider(
            frame, row=1, key="pitch", label="高さ",
            low=-effects_module.MAX_PITCH, high=effects_module.MAX_PITCH,
            unit="半音", digits=1,
        )
        ttk.Label(
            frame,
            text=(
                "※ 速さを変えると曲の長さが変わります（カタログの長さは生成時に測り直します）\n"
                "※ 高さは半音単位。速さは変わりません（12 で 1 オクターブ）"
            ),
            foreground="#666",
            wraplength=420,
            justify="left",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # --- プリセットと今の状態 ---
        footer = ttk.Frame(tab)
        footer.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(footer, text="プリセット:").grid(row=0, column=0, sticky="w")
        for index, (name, description, apply_fn) in enumerate(effects_module.PRESETS):
            button = ttk.Button(
                footer,
                text=name,
                command=lambda f=apply_fn: self._apply_effects_preset(f),
            )
            button.grid(row=0, column=index + 1, padx=(6, 0))
            _Tooltip(button, description)
        ttk.Button(footer, text="全部掛けない", command=self._clear_effects).grid(
            row=0, column=len(effects_module.PRESETS) + 1, padx=(20, 0)
        )
        self.fx_summary = ttk.Label(tab, text="", foreground="#0a6")
        self.fx_summary.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self._refresh_effects_labels()

    def _build_pedal_panel(self, parent) -> None:
        """歪み・アンプ・ブースター・コーラス・フランジャー・フェイザー・トレモロ・
        ビブラート・ディレイ・スライサー・ロータリー・音圧・残響。タブの 3 枚目。

        **ここでは値を直接編集しない。** 「繋ぎ替え」タブのボードに挿した箱を
        クリックすると、その箱ぶんのつまみがここに出てくる（`_render_pedal_properties`）。
        同じ種類を何個重ねがけしても、箱ごとに別々の値を持てる ―
        つまみを種類の数だけ並べる旧方式だと「同じ種類を2個挿す」が
        表現できないので、この形にしてある。
        """
        tab = self._make_scroll_tab(parent, "ペダル")
        tab.columnconfigure(1, weight=1)

        self.pedal_placeholder = ttk.Label(
            tab,
            text=(
                "「繋ぎ替え」タブでパレットの箱をボードへドラッグし、\n"
                "ボード上の箱をクリックすると、ここでつまみを編集できます。"
            ),
            foreground="#666", wraplength=440, justify="left",
        )
        self.pedal_placeholder.grid(row=0, column=0, columnspan=3, sticky="w")

        self.pedal_props_frame = ttk.Frame(tab)
        self.pedal_props_frame.grid(row=1, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
        self.pedal_props_frame.columnconfigure(1, weight=1)
        self._pedal_prop_vars = {}
        self._pedal_syncing = False

        footer = ttk.Frame(tab)
        footer.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        ttk.Label(footer, text="よく使う組み合わせ（ボードの末尾へ追加）:").grid(
            row=0, column=0, columnspan=4, sticky="w"
        )
        col = 0
        preset_row = 1
        for name, description, kind, params in effects_module.PEDAL_PRESETS:
            button = ttk.Button(
                footer, text=name,
                command=lambda k=kind, p=params: self._add_pedal_preset(k, p),
            )
            button.grid(row=preset_row, column=col, padx=(0, 6), pady=(2, 0), sticky="w")
            _Tooltip(button, description)
            col += 1
            if col >= 4:
                col = 0
                preset_row += 1

        self._render_pedal_properties()

    def _find_selected_pedal_node(self) -> Optional[effects_module.Node]:
        node_id = self.routing_canvas.get_selected_id() if hasattr(self, "routing_canvas") else None
        if node_id is None:
            return None
        for branch in self.fx.effective_board():
            for node in branch:
                if node.id == node_id:
                    return node
        return None

    def _on_pedal_node_selected(self, _node_id) -> None:
        self._render_pedal_properties()
        if _node_id is not None and hasattr(self, "sound_tabs"):
            self.sound_tabs.select(2)

    def _render_pedal_properties(self) -> None:
        """選ばれている箱のつまみを組み立て直す。**箱ごとに種類が違うので、
        毎回いったん空にしてから `PEDAL_PARAM_SPECS` を見て作り直す。**
        """
        for child in self.pedal_props_frame.winfo_children():
            child.destroy()
        self._pedal_prop_vars = {}

        node = self._find_selected_pedal_node()
        if node is None:
            self.pedal_placeholder.grid()
            return
        self.pedal_placeholder.grid_remove()

        frame = self.pedal_props_frame
        label = effects_module.BOARD_KIND_LABELS.get(node.kind, node.kind)
        ttk.Label(frame, text=f"{label}を編集中", font=("", 10, "bold")).grid(
            row=0, column=0, columnspan=3, sticky="w"
        )
        self._pedal_enabled_var = tk.BooleanVar(value=node.enabled)
        ttk.Checkbutton(
            frame, text="有効", variable=self._pedal_enabled_var, command=self._on_pedal_enabled_toggle,
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 8))

        row = 2
        for key, prop_label, param_type, choices in effects_module.PEDAL_PARAM_SPECS[node.kind]:
            if param_type == "variant":
                row = self._add_pedal_variant_picker(frame, row, node, key, prop_label, choices)
            else:
                low, high = (-50.0, 50.0) if param_type == "bipolar" else (0.0, effects_module.MAX_AMOUNT)
                self._add_pedal_slider(frame, row, node, key, prop_label, low, high)
                row += 1

        ttk.Button(frame, text="ボードから外す", command=self._remove_selected_pedal).grid(
            row=row, column=0, sticky="w", pady=(10, 0)
        )

    def _add_pedal_variant_picker(self, parent, row, node, key, label, choices) -> int:
        options, labels_map = choices
        ttk.Label(parent, text=f"{label}:").grid(row=row, column=0, sticky="w", pady=(4, 0))
        option_labels = [labels_map.get(v, v) for v in options]
        combo = ttk.Combobox(parent, state="readonly", width=22, values=option_labels)
        combo.grid(row=row, column=1, sticky="w", padx=(6, 0), pady=(4, 0))
        try:
            combo.current(list(options).index(node.params.get(key)))
        except ValueError:
            combo.current(0)

        def _on_selected(_event=None, key=key, combo=combo, options=options):
            index = combo.current()
            if 0 <= index < len(options):
                self._on_pedal_param_changed(key, options[index])

        combo.bind("<<ComboboxSelected>>", _on_selected)
        return row + 1

    def _add_pedal_slider(self, parent, row, node, key, label, low: float, high: float) -> None:
        ttk.Label(parent, text=f"{label}:").grid(row=row, column=0, sticky="w", pady=(4, 0))
        value = float(node.params.get(key, 0.0))
        variable = tk.DoubleVar(value=value)
        scale = ttk.Scale(
            parent, from_=low, to=high, variable=variable,
            command=lambda _v, k=key: self._on_pedal_slider(k),
        )
        scale.grid(row=row, column=1, sticky="ew", padx=(6, 0), pady=(4, 0))
        display = ttk.Label(parent, text=f"{value:.0f}", width=8, anchor="e")
        display.grid(row=row, column=2, sticky="e", padx=(6, 0), pady=(4, 0))
        self._pedal_prop_vars[key] = (variable, display)

    def _on_pedal_slider(self, key: str) -> None:
        if self._pedal_syncing:
            return
        variable, display = self._pedal_prop_vars[key]
        value = float(variable.get())
        display.configure(text=f"{value:.0f}")
        self._on_pedal_param_changed(key, value)

    def _on_pedal_param_changed(self, key: str, value) -> None:
        node = self._find_selected_pedal_node()
        if node is None:
            return
        self._push_undo()
        params = dict(node.params)
        params[key] = value
        self._replace_selected_pedal_node(params=params)

    def _on_pedal_enabled_toggle(self) -> None:
        node = self._find_selected_pedal_node()
        if node is None:
            return
        self._push_undo()
        self._replace_selected_pedal_node(enabled=self._pedal_enabled_var.get())

    def _replace_selected_pedal_node(self, params=None, enabled=None) -> None:
        node_id = self.routing_canvas.get_selected_id()
        branches = []
        for branch in self.fx.effective_board():
            new_branch = []
            for node in branch:
                if node.id == node_id:
                    node = effects_module.Node(
                        kind=node.kind, id=node.id,
                        enabled=node.enabled if enabled is None else enabled,
                        params=node.params if params is None else params,
                    )
                new_branch.append(node)
            branches.append(tuple(new_branch))
        self.fx = self.fx.with_values(board=tuple(branches))
        self.routing_canvas.set_chain(self.fx.effective_board())
        self._refresh_effects_labels()
        self._refresh_effects_tab_title()
        self._update_length_label()
        self._schedule_spectrum()
        self._schedule_eq_restart()

    def _remove_selected_pedal(self) -> None:
        node_id = self.routing_canvas.get_selected_id()
        if node_id is None:
            return
        self._push_undo()
        branches = tuple(
            tuple(n for n in branch if n.id != node_id)
            for branch in self.fx.effective_board()
        )
        branches = tuple(branch for branch in branches if branch)
        self.fx = self.fx.with_values(board=branches or None)
        self.routing_canvas.set_chain(self.fx.effective_board())
        self.routing_canvas.clear_selection()
        self._render_pedal_properties()
        self._refresh_effects_labels()
        self._refresh_effects_tab_title()
        self._update_length_label()
        self._schedule_spectrum()
        self._schedule_eq_restart()

    def _add_pedal_preset(self, kind: str, params: dict) -> None:
        self._push_undo()
        self.fx = effects_module.apply_pedal_preset(self.fx, kind, params)
        self.routing_canvas.set_chain(self.fx.effective_board())
        self._on_effects_changed()

    def _build_routing_panel(self, parent) -> None:
        """繋ぎ替え（ペダルボード式）。タブの4枚目。

        **パレットの箱は挿しても減らない。** 同じ種類を何個でもドラッグして
        重ねがけできる。クリックした箱の中身（量・種類・つまみ）は
        「ペダル」タブに出てくる（`_on_pedal_node_selected`）。ここが決めるのは
        「挿してあるか」「並び」「直列か並列か」の3つだけ
        （`bgm_tool/ui/pedalboard_canvas.py`）。
        """
        tab = ttk.Frame(parent, padding=8)
        parent.add(tab, text="繋ぎ替え")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        ttk.Label(
            tab,
            text=(
                "ドラッグでボードへ挿す・並べ替え・別の段へ移動できます（重ねがけ可）。\n"
                "ボード上の箱をクリックすると「ペダル」タブでつまみを編集できます。\n"
                "段を分けると並列（asplit + amix）で混ざります。"
            ),
            foreground="#666", wraplength=520, justify="left",
        ).grid(row=0, column=0, columnspan=2, sticky="w")

        # **縦スクロール付き。** 箱の種類が増えたぶんパレットが複数行に
        # 折り返すようになった（`pedalboard_canvas._palette_columns`）ので、
        # 段を並列にたくさん作った場合と合わせて縦に伸びうる。
        canvas_scrollbar = ttk.Scrollbar(tab, orient="vertical")
        self.routing_canvas = pedalboard_canvas.PedalboardCanvas(
            tab, chain=self.fx.effective_board(), on_change=self._on_routing_changed,
            on_select=self._on_pedal_node_selected,
            width=560, height=220, yscrollcommand=canvas_scrollbar.set,
        )
        canvas_scrollbar.configure(command=self.routing_canvas.yview)
        self.routing_canvas.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        canvas_scrollbar.grid(row=1, column=1, sticky="ns", pady=(6, 0))

        ttk.Button(tab, text="既定の並びに戻す", command=self._reset_routing).grid(
            row=2, column=0, sticky="w", pady=(8, 0)
        )

    def _on_routing_changed(self) -> None:
        """板を並べ替えた／挿した／外した。つまみと違って離散的な操作なので、
        動かすたびに元に戻せる記録を残す（プリセット適用等と同じ扱い）。
        """
        self._push_undo()
        self.fx = self.fx.with_values(board=self.routing_canvas.get_chain())
        self._render_pedal_properties()  # 選ばれていた箱が外れていれば空欄に戻す
        self._refresh_effects_labels()
        self._refresh_effects_tab_title()
        self._update_length_label()  # 残響・ディレイの増減で見積もりの長さが変わりうる
        self._schedule_spectrum()
        self._schedule_eq_restart()

    def _reset_routing(self) -> None:
        self._push_undo()
        self.fx = self.fx.with_values(board=None)
        self.routing_canvas.set_chain(self.fx.effective_board())
        self.routing_canvas.clear_selection()
        self._render_pedal_properties()
        self._on_effects_changed()

    def _add_fx_slider(
        self, parent, row: int, key: str, label: str,
        low: float, high: float, unit: str, digits: int = 0,
    ) -> None:
        """エフェクトのつまみ 1 本。値の表示も一緒に作る。"""
        ttk.Label(parent, text=f"{label}:").grid(row=row, column=0, sticky="w", pady=(8, 0))
        variable = tk.DoubleVar(value=float(getattr(self.fx, key)))
        scale = ttk.Scale(
            parent, from_=low, to=high, variable=variable,
            command=lambda _v, k=key: self._on_fx_slider(k),
        )
        scale.grid(row=row, column=1, sticky="ew", padx=(6, 0), pady=(8, 0))
        display = ttk.Label(parent, text="", width=8, anchor="e")
        display.grid(row=row, column=2, sticky="e", padx=(6, 0), pady=(8, 0))
        self.fx_vars[key] = (variable, unit, digits, display)

    def _on_fx_slider(self, key: str) -> None:
        """つまみを動かした。

        **画面へ値を書き戻している最中は無視する。** `DoubleVar` を `set` すると
        `ttk.Scale` の command が呼ばれるので、そのまま処理すると
        「書き戻す → 呼ばれる → 書き戻す」で回り続ける。
        """
        if self._fx_syncing:
            return
        variable = self.fx_vars[key][0]
        self.fx = self.fx.with_values(**{key: float(variable.get())})
        self._on_effects_changed()

    def _on_effects_changed(self) -> None:
        """エフェクトが変わったとき。EQ と同じく、描き直して音も作り直す。

        `self.fx` は呼び出し元がすでに更新済み — ボードの箱ごとの
        プロパティ編集も速さ/高さのスライダーも、自分で `self.fx` を
        書き換えてからここを呼ぶ。
        """
        self._refresh_effects_labels()
        self._refresh_effects_tab_title()
        self._update_length_label()
        self._schedule_spectrum()
        self._schedule_eq_restart()

    def _refresh_effects_labels(self) -> None:
        """つまみの右の数字と、いま掛かっているものの要約を書き直す。"""
        if not hasattr(self, "fx_vars"):
            return
        self._fx_syncing = True
        try:
            for key, (variable, unit, digits, display) in self.fx_vars.items():
                value = float(getattr(self.fx, key))
                if abs(variable.get() - value) > 1e-6:
                    variable.set(value)
                display.configure(text=f"{value:.{digits}f}{unit}")
        finally:
            self._fx_syncing = False
        if hasattr(self, "fx_summary"):
            summary = self.fx.summary()
            self.fx_summary.configure(
                text=f"掛かっているもの: {summary}" if summary else "エフェクトは掛かっていません"
            )

    def _refresh_effects_tab_title(self) -> None:
        """掛かっていればタブの名前に印を付ける。**閉じたタブの中でも分かるように。**"""
        if not hasattr(self, "sound_tabs"):
            return
        # タブ 1（エフェクト）の印は速さ・高さだけを見る。ペダル系（残響・音圧
        # 含め全部ボードへ移した）は別タブなので、そちらだけ掛かっていても
        # ここは印を付けない（閉じたタブの中で何が変わっているかを見分けられる
        # ようにするため）。
        core_active = self.fx.changes_speed() or self.fx.changes_pitch()
        try:
            self.sound_tabs.tab(1, text="エフェクト ●" if core_active else "エフェクト")
        except tk.TclError:  # pragma: no cover - タブがまだ無い
            pass
        try:
            self.sound_tabs.tab(2, text="ペダル ●" if self.fx.has_pedal_effects() else "ペダル")
        except tk.TclError:  # pragma: no cover - タブがまだ無い
            pass
        try:
            self.sound_tabs.tab(3, text="繋ぎ替え ●" if self.fx.board is not None else "繋ぎ替え")
        except tk.TclError:  # pragma: no cover - タブがまだ無い
            pass

    def _apply_effects_preset(self, apply_fn) -> None:
        """`effects.PRESETS` の1件を適用（速さ・高さの置き換えのみ）。"""
        self._push_undo()
        self.fx = apply_fn(self.fx)
        self._pull_effects_into_widgets()
        self._on_effects_changed()

    def _clear_effects(self) -> None:
        self._push_undo()
        self.fx = effects_module.Effects()
        self._pull_effects_into_widgets()
        self._on_effects_changed()

    def _pull_effects_into_widgets(self) -> None:
        """`self.fx` の値を画面へ戻す（元に戻す・プリセット・貼り付けのあと）。

        **選ばれていた箱は解除する。** 別の状態（undo・貼り付け・別の曲）に
        丸ごと入れ替わった時点で、その id がまだ存在するとは限らないため。
        """
        if not hasattr(self, "fx_vars"):
            return
        if hasattr(self, "routing_canvas"):
            self.routing_canvas.set_chain(self.fx.effective_board())
            self.routing_canvas.clear_selection()
        if hasattr(self, "pedal_props_frame"):
            self._render_pedal_properties()
        self._refresh_effects_labels()
        self._refresh_effects_tab_title()

    def _build_graphic_sliders(self, parent) -> None:
        """31Hz〜16kHz の 10 本。上が持ち上げ、下が削り。"""
        self.graphic_vars = []
        for index, frequency in enumerate(equalizer.GRAPHIC_FREQUENCIES):
            column = ttk.Frame(parent)
            column.grid(row=0, column=index, padx=6)

            variable = tk.DoubleVar(value=self.eq.graphic[index] if index < len(self.eq.graphic) else 0.0)
            self.graphic_vars.append(variable)
            label = ttk.Label(column, text="0.0", width=5, anchor="center")
            label.grid(row=0, column=0)

            scale = ttk.Scale(
                column,
                from_=equalizer.GAIN_LIMIT,
                to=-equalizer.GAIN_LIMIT,
                orient="vertical",
                length=110,
                variable=variable,
                command=lambda _v, i=index: self._on_graphic_changed(i),
            )
            scale.grid(row=1, column=0)
            ttk.Label(
                column,
                text=f"{frequency}" if frequency < 1000 else f"{frequency // 1000}k",
                anchor="center",
            ).grid(row=2, column=0)
            column.gain_label = label  # 値の表示を更新するために覚えておく

        self.graphic_columns = [parent.winfo_children()[i] for i in range(len(equalizer.GRAPHIC_FREQUENCIES))]
        self._refresh_graphic_labels()

    def _build_parametric_table(self, parent) -> None:
        parent.columnconfigure(0, weight=1)
        columns = ("frequency", "gain", "q")
        self.band_list = ttk.Treeview(parent, columns=columns, show="headings", height=6)
        for column, heading, width in (
            ("frequency", "周波数 (Hz)", 120),
            ("gain", "ゲイン (dB)", 120),
            ("q", "Q（狭さ）", 120),
        ):
            self.band_list.heading(column, text=heading)
            self.band_list.column(column, width=width, anchor="e")
        self.band_list.grid(row=0, column=0, sticky="ew")
        self.band_list.bind("<Double-1>", lambda _e: self._edit_band())

        buttons = ttk.Frame(parent)
        buttons.grid(row=0, column=1, sticky="n", padx=(8, 0))
        for index, (label, command) in enumerate(
            (
                ("バンドを追加", self._add_band),
                ("編集", self._edit_band),
                ("削除", self._remove_band),
            )
        ):
            ttk.Button(buttons, text=label, width=12, command=command).grid(
                row=index, column=0, pady=(0 if index == 0 else 4, 0)
            )
        ttk.Label(
            parent,
            text=f"※ Q は大きいほど狭い範囲だけを動かします（1.0 前後が扱いやすい）。"
            f"最大 {equalizer.MAX_PARAMETRIC_BANDS} バンド。",
            foreground="#666",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._refresh_band_list()

    # --- イコライザの状態 ---------------------------------------------------

    def _sync_eq_mode(self) -> None:
        """モードに応じて中身を出し分ける。"""
        mode = self.eq.mode
        if mode == equalizer.MODE_PARAMETRIC:
            self.graphic_frame.grid_remove()
            self.parametric_frame.grid()
        elif mode == equalizer.MODE_GRAPHIC:
            self.parametric_frame.grid_remove()
            self.graphic_frame.grid()
        else:
            # 「使わない」でも、何が入っているかは見えたほうがいい。
            # 触れないようにはせず、そのまま出しておく（切り替えれば戻る）。
            self.parametric_frame.grid_remove()
            self.graphic_frame.grid()
        self._on_eq_changed()

    def _on_eq_mode_changed(self) -> None:
        self.eq = replace(self.eq, mode=self.eq_mode_var.get())
        self._sync_eq_mode()

    def _on_highpass_changed(self) -> None:
        text = self.highpass_var.get()
        value = 0 if text == "なし" else int(text.replace("Hz", ""))
        self.eq = replace(self.eq, highpass=value)
        self._on_eq_changed()

    def _on_graphic_changed(self, index: int) -> None:
        self.eq = self.eq.with_graphic_gain(index, self.graphic_vars[index].get())
        self._refresh_graphic_labels()
        self._on_eq_changed()

    def _refresh_graphic_labels(self) -> None:
        for index, column in enumerate(self.graphic_columns):
            gain = self.graphic_vars[index].get()
            column.gain_label.configure(text=f"{gain:+.1f}" if abs(gain) >= 0.05 else "0.0")

    def _refresh_band_list(self) -> None:
        self.band_list.delete(*self.band_list.get_children())
        for index, band in enumerate(self.eq.parametric):
            self.band_list.insert(
                "",
                "end",
                iid=str(index),
                values=(f"{band.frequency:.0f}", f"{band.gain:+.1f}", f"{band.q:.2f}"),
            )

    def _selected_band_index(self):
        selection = self.band_list.selection()
        return int(selection[0]) if selection else None

    def _add_band(self) -> None:
        if len(self.eq.parametric) >= equalizer.MAX_PARAMETRIC_BANDS:
            messagebox.showinfo(
                "これ以上増やせません",
                f"バンドは最大 {equalizer.MAX_PARAMETRIC_BANDS} 個までです。",
                parent=self,
            )
            return
        band = _ask_band(self, equalizer.Band())
        if band is None:
            return
        self.eq = self.eq.with_band_added(band)
        self._refresh_band_list()
        self._on_eq_changed()

    def _edit_band(self) -> None:
        index = self._selected_band_index()
        if index is None:
            return
        band = _ask_band(self, self.eq.parametric[index])
        if band is None:
            return
        self.eq = self.eq.with_band_replaced(index, band)
        self._refresh_band_list()
        self._on_eq_changed()

    def _remove_band(self) -> None:
        index = self._selected_band_index()
        if index is None:
            return
        self.eq = self.eq.with_band_removed(index)
        self._refresh_band_list()
        self._on_eq_changed()

    def _apply_preset_with_undo(self, settings) -> None:
        self._push_undo()
        self._apply_preset(settings)

    def _apply_preset(self, settings) -> None:
        """プリセットは 10バンド側とハイパスだけ入れ替える。

        パラメトリックのバンドは**消さない**。プリセットを試したせいで
        自分で組んだバンドが消えるのは割に合わない。
        """
        self.eq = replace(
            self.eq,
            mode=settings.mode,
            highpass=settings.highpass,
            graphic=settings.graphic,
        )
        self._pull_eq_into_widgets()
        self._on_eq_changed()

    # --- 自分のプリセット ---------------------------------------------------

    def _reload_user_presets(self, select: str = "") -> None:
        self._user_presets = settings_module.load_eq_presets()
        names = [name for name, _payload in self._user_presets]
        self.user_preset_combo.configure(values=names)
        if select and select in names:
            self.user_preset_var.set(select)
        elif self.user_preset_var.get() not in names:
            self.user_preset_var.set("")

    def _selected_user_preset(self):
        name = self.user_preset_var.get()
        for item in getattr(self, "_user_presets", []):
            if item[0] == name:
                return item
        return None

    def _apply_user_preset(self) -> None:
        """**中身を丸ごと入れ替える。** 組み込みのプリセットと違ってバンドも含む。

        組み込みのほうは「試しに押すもの」なので自分で組んだバンドを消さないが、
        自分のプリセットは**その形ごと呼び出したいもの**なので全部を入れ替える。
        取り違えても Ctrl+Z で戻せるように、先に履歴へ積む。
        """
        item = self._selected_user_preset()
        if item is None:
            messagebox.showinfo(
                "選ばれていません", "呼び出すプリセットを選んでください。", parent=self
            )
            return
        self._push_undo()
        self.eq = equalizer.Equalizer.from_json(item[1])
        self._pull_eq_into_widgets()
        self._on_eq_changed()

    def _save_user_preset(self) -> None:
        name = simpledialog.askstring(
            "プリセットの名前",
            "今のイコライザに名前を付けて保存します。\n"
            "同じ名前があれば上書きします。",
            parent=self,
            initialvalue=self.user_preset_var.get(),
        )
        if name is None:
            return
        try:
            presets = settings_module.save_eq_preset(name, self.eq.to_json())
        except ValueError as err:
            messagebox.showerror("保存できません", str(err), parent=self)
            return
        self._reload_user_presets(select=name.strip())
        if len(presets) >= settings_module.MAX_USER_PRESETS:
            messagebox.showinfo(
                "保存しました",
                f"プリセットは {settings_module.MAX_USER_PRESETS} 個までです。\n"
                "これ以上増やすと、古いものから落ちていきます。",
                parent=self,
            )

    def _delete_user_preset(self) -> None:
        item = self._selected_user_preset()
        if item is None:
            return
        if not messagebox.askyesno(
            "削除しますか", f"プリセット「{item[0]}」を削除します。", parent=self
        ):
            return
        settings_module.delete_eq_preset(item[0])
        self._reload_user_presets()

    def _flatten_eq(self) -> None:
        """今のモードのぶんだけ平らに戻す（もう片方は触らない）。"""
        if self.eq.mode == equalizer.MODE_PARAMETRIC:
            self.eq = replace(self.eq, parametric=())
        else:
            self.eq = replace(self.eq, graphic=tuple(0.0 for _ in equalizer.GRAPHIC_FREQUENCIES))
        self._pull_eq_into_widgets()
        self._on_eq_changed()

    def _pull_eq_into_widgets(self) -> None:
        """`self.eq` の中身を画面へ反映する。"""
        self.eq_mode_var.set(self.eq.mode)
        self.highpass_var.set("なし" if self.eq.highpass == 0 else f"{self.eq.highpass}Hz")
        for index, variable in enumerate(self.graphic_vars):
            variable.set(self.eq.graphic[index] if index < len(self.eq.graphic) else 0.0)
        self._refresh_graphic_labels()
        self._refresh_band_list()
        self._sync_eq_mode()

    def _eq_filter_chain(self) -> str:
        """再生や描画に掛ける EQ のフィルタ文字列。"""
        return self.eq.filter_chain() if self.eq.is_active() else ""

    def _analysis_filter_chain(self) -> str:
        """波形とスペクトルを描くときに掛けるフィルタ。

        **時間軸を変えるもの（速さ・高さ）は入れない。** 波形の横軸は
        「元の曲の何秒目か」で、そこにハンドルを置いている。速さを掛けて
        描かせると絵だけが縮み、**掴んだ位置と切れる位置がずれる**。

        残響と音圧は帯域も振幅も変えるので入れる（描いた絵と鳴る音を合わせる）。
        """
        parts = self.eq.filters() if self.eq.is_active() else []
        parts += self.fx.sound_filters()
        return ",".join(parts)

    def _time_scale(self) -> float:
        """鳴らしているファイルの 1 秒が、元の曲の何秒にあたるか。

        速さを 1.5 倍にすれば、切り出したファイルの 1 秒には元の 1.5 秒ぶんが
        入っている。再生カーソルを元の曲の時間で動かすために要る。
        """
        scale = self.fx.duration_scale()
        return 1.0 / scale if scale > 0 else 1.0

    def _on_packed_sound_changed(self) -> None:
        self._schedule_eq_restart()

    def _toggle_packed_sound(self) -> None:
        """素の音 ⇄ パックに入る音。**その場で切り替える。**

        チェックを押すのと結果は同じだが、待ちが違う。スライダー用の
        まとめ（`EQ_RESTART_DELAY_MS` = 220ms）を通さない。つまみを動かしている
        最中は何度も作り直さないようまとめる意味があるが、
        **A/B は 1 回押して 1 回切り替わるもの**で、まとめる相手がいない。
        位置は前から保たれている（`_restart_playback_for_eq` がカーソルから
        鳴らし直す）ので、ここで縮むのは待ち時間だけ。
        """
        self.packed_sound_var.set(not self.packed_sound_var.get())
        which = "パックに入る音" if self.packed_sound_var.get() else "素の音 + EQ"
        self._cancel_after("_eq_restart_after_id")
        if self._playing:
            self._restart_playback_for_eq()
            self.playback_note.configure(text=f"{which}で再生中")
        else:
            self.playback_note.configure(text=f"{which}に切り替えました")

    def _on_ab_key(self, event):
        if not self._keys_are_for_canvas(event):
            return None
        self._toggle_packed_sound()
        return "break"

    def _playback_filter_chain(self) -> str:
        """再生に掛けるフィルタ。

        **既定は「パックに入る音」**。モノラル化・ラウドネス正規化・曲ごとの
        音量まで掛けて、実際に配る音に寄せる。チェックを外すと EQ だけになり、
        素の音に対する EQ の効きを確かめられる。

        **フェードは掛けない。** 窓で切り出して鳴らしているので、曲全体の長さを
        基準にしたフェードの位置がその窓には当てはまらない
        （フェードは「選択範囲を試聴」と「繋ぎ目を試聴」で聞ける）。

        **ラウドネス正規化は目安**。窓ぶんだけを測って掛けるので、
        曲全体を測る本番とは値が変わる。

        **エフェクトはどちらでも掛ける。** 素の音と比べたいのはモノラル化や
        ラウドネス正規化のほうで、残響や速さを外してしまうと
        「掛けたのに聞こえない」になる。
        """
        if not self.packed_sound_var.get():
            parts = self.eq.filters() if self.eq.is_active() else []
            parts += self.fx.filters()
            return ",".join(parts + self._distance_filters())

        options = builder.song_audio_options(self.addon, self.song)
        options = replace(
            options,
            equalizer=self.eq,
            effects=self.fx,
            volume=float(self.volume_var.get()),
            start=0.0,
            end=None,
            cuts=(),
            fade_in=0.0,
            fade_out=0.0,
            trim_silence=False,
        )
        # 切り出しは 22050Hz モノラルで行うので、pan は掛からない前提にする。
        # 距離の減衰は**最後**に掛ける（パックへ入る音を作ってから、それを
        # 遠くで聞いたらどうなるかを見るので、順番が逆だと正規化で戻される）。
        packed = options.filter_chain(source_channels=1)
        return ",".join(
            part for part in [packed] + self._distance_filters() if part
        )

    def _distance_filters(self) -> list:
        """距離の減衰。**減衰なしなら 1 つも足さない。**

        足すと切り出しのキャッシュ（`playcache`）の鍵が変わるので、
        既定（手元）のときに `volume=1` を混ぜると鍵が無駄に変わる。
        """
        gain = self._distance_gain()
        if gain >= 1.0:
            return []
        return [f"volume={gain:.4f}"]

    # --- スペクトラム -------------------------------------------------------

    def _schedule_spectrum(self) -> None:
        """**画面を描き直すだけ。** 音には一切触らない。

        **波形も一緒に描き直す。** 波形は EQ を掛けた結果を出しているので、
        片方だけ更新すると画面の中で食い違う。

        ここで再生を作り直してはいけない。この関数はキャンバスの `<Configure>`
        からも呼ばれるので、**窓の大きさを変えるたびに音が切れる**ことになる
        （実際そう報告された）。音を作り直すのは `_on_eq_changed` の役目。
        """
        if self._closing:
            return
        self._later("_spectrum_after_id", 250, self._request_spectrum)
        # まとめている 250ms のあいだも無反応にしない（下の `_request_spectrum` を参照）。
        self.spectrum_note.configure(text="帯域を測っています…")
        self._schedule_render()

    def _refresh_eq_inactive_note(self) -> None:
        """「動かしたのに掛かっていない」を赤で言う。

        形が「使わない」でもスライダーは触れる（切り替えたときに値が残るように）。
        そのぶん、**動かしたのに音が変わらない**状態が作れてしまう。
        """
        if not hasattr(self, "eq_inactive_note"):
            return
        touched = any(abs(gain) >= equalizer.GAIN_EPSILON for gain in self.eq.graphic)
        bands = any(abs(band.gain) >= equalizer.GAIN_EPSILON for band in self.eq.parametric)
        message = ""
        if self.eq.mode == equalizer.MODE_OFF and (touched or bands):
            message = (
                "⚠ スライダーを動かしていますが、形が「使わない」なので音には掛かりません"
                "（「10バンド」か「パラメトリック」を選んでください）"
            )
        elif self.eq.mode == equalizer.MODE_GRAPHIC and bands and not touched:
            message = "※ パラメトリックのバンドは、形が「10バンド」の間は掛かりません"
        elif self.eq.mode == equalizer.MODE_PARAMETRIC and touched and not bands:
            message = "※ 10バンドのつまみは、形が「パラメトリック」の間は掛かりません"
        self.eq_inactive_note.configure(text=message)

    def _on_eq_changed(self) -> None:
        """イコライザの値が変わったとき。**描き直しに加えて音も作り直す。**

        鳴らしている最中に変えたら、その場で掛け直して鳴らし直す。
        止めるまで反映されないと、耳で確かめながら詰められない。

        **「画面を描き直す」と分けてあるのが肝。** 一緒にしていたころは、
        窓の大きさを変えただけで再生が作り直されて音が途切れていた。
        """
        self._refresh_eq_inactive_note()
        self._schedule_spectrum()
        self._schedule_eq_restart()

    def _request_spectrum(self) -> None:
        self._spectrum_after_id = None
        if self.duration <= 0 or not self.source.is_file():
            return
        self._spectrum_generation += 1
        generation = self._spectrum_generation

        width = max(200, self.spectrogram.winfo_width())
        height = max(80, self.spectrogram.winfo_height())
        chain = self._analysis_filter_chain()
        source = self.source
        # **編集区間の全体を測る。** 頭の 30 秒だけだと、間奏で傾向が変わる曲や
        # 静かに始まる曲で判断を誤る。3 分で 732ms（実測）なので、
        # ワーカーで回すぶんには待たされない。
        span = max(1.0, self.end - self.start)
        start = self.start
        with_image = self.spectrogram_var.get()
        queue_ = self._queue

        # **測っている間もそう言う。** 数百 ms とはいえ無反応の時間があり、
        # そこで画面が前のままだと「効いていない」ようにしか見えない
        # （実際その報告を受けた）。
        self.spectrum_note.configure(text="帯域を測っています…")

        def worker() -> None:
            # 折れ線は常に要る。スペクトログラムは出しているときだけ描く。
            try:
                levels = waveform.measure_band_levels(
                    source, equalizer.GRAPHIC_FREQUENCIES, start, span, chain
                )
            except Exception as err:  # noqa: BLE001 - 8-2: 黙って終わらせない
                queue_.put(("spectrum_error", (generation, str(err))))
                return
            image = None
            if with_image:
                try:
                    image = waveform.render_spectrum(
                        source, start, span, width, height, filter_chain=chain
                    )
                except Exception as err:  # noqa: BLE001
                    # 折れ線は描けているので、ここで全部を捨てない。
                    # 描けなかったことは下の注記に出す。
                    queue_.put(("spectrum", (generation, levels, None, str(err))))
                    return
            queue_.put(("spectrum", (generation, levels, image, "")))

        threading.Thread(target=worker, daemon=True).start()

    def _on_spectrogram_toggled(self) -> None:
        if not self.spectrogram_var.get():
            self.spectrogram.grid_remove()
        else:
            self.spectrogram.grid()
        self._schedule_spectrum()

    def _on_spectrum_rendered(self, generation: int, levels, image, failure: str) -> None:
        if generation != self._spectrum_generation:
            return
        self._draw_band_levels(levels)
        if image is not None:
            try:
                self._images["spectrum"] = tk.PhotoImage(file=str(image))
            except tk.TclError:
                pass
            else:
                self.spectrogram.delete("all")
                self.spectrogram.create_image(0, 0, image=self._images["spectrum"], anchor="nw")

        if failure:
            self.spectrum_note.configure(text=f"時間ごとの分布は描けません: {failure}")
            return

        chain = self._analysis_filter_chain()
        self.spectrum_note.configure(
            text=f"掛けている加工: {chain}"
            if chain
            else "イコライザもエフェクトも掛かっていません"
        )

    def _draw_band_levels(self, levels: list) -> None:
        """バンドごとのレベルを滑らかな線で描く。スライダーと同じ並び・同じ本数。

        **0dB を中心に、上下の振れとして描く。** 絶対値そのものは曲の音量で
        上下してしまい比べられないので、**全バンドの平均を 0dB** と置いて
        「どの帯域が出ていて、どの帯域が凹んでいるか」だけを見せる。
        中心線があるほうが、どちらへ振れているか一目で分かる。

        線を滑らかにするのは Tk の `create_line(smooth=True)` に任せる
        （自分で補間を書くと、numpy を入れない方針と噛み合わない）。
        """
        canvas = self.spectrum
        canvas.delete("all")
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())

        usable = [value for value in levels if value is not None]
        if not usable:
            canvas.create_text(
                width / 2, height / 2, text="測れませんでした", fill="#94a3b8"
            )
            return

        middle = sum(usable) / len(usable)
        base = height - 20
        top = 12
        center_y = (base + top) / 2
        # 中心から上下 SCALE dB ぶんを描く。これ以上広げると線が中央に潰れる。
        scale = 18.0
        half = (base - top) / 2
        slot = width / max(1, len(levels))

        def level_to_y(value: float) -> float:
            offset = max(-scale, min(value - middle, scale))
            return center_y - offset / scale * half

        # 目盛り。0dB は太く、±6/±12 は細く。
        for decibel in (-12, -6, 0, 6, 12):
            y = center_y - decibel / scale * half
            canvas.create_line(
                0, y, width, y,
                fill="#475569" if decibel == 0 else "#1f2937",
                width=2 if decibel == 0 else 1,
            )
            canvas.create_text(
                3, y - 7,
                text="0dB" if decibel == 0 else f"{decibel:+d}",
                fill="#64748b" if decibel == 0 else "#374151",
                anchor="w",
                font=("", 7),
            )

        points = []
        for index, value in enumerate(levels):
            x = slot * index + slot / 2
            if value is not None:
                points.extend((x, level_to_y(value)))

        if len(points) >= 4:
            # 中心線までを薄く塗ると、どちらへ振れているかが読みやすい。
            area = [points[0], center_y] + points + [points[-2], center_y]
            canvas.create_polygon(
                area, fill=waveform.WAVE_COLOR, stipple="gray12", outline=""
            )
            canvas.create_line(
                points, fill=waveform.WAVE_COLOR, width=2, smooth=True, splinesteps=16
            )

        for index, value in enumerate(levels):
            x = slot * index + slot / 2
            frequency = (
                equalizer.GRAPHIC_FREQUENCIES[index]
                if index < len(equalizer.GRAPHIC_FREQUENCIES)
                else 0
            )
            label = f"{frequency}" if frequency < 1000 else f"{frequency // 1000}k"
            canvas.create_text(
                x, height - 8, text=label, fill="#94a3b8", font=("", 8)
            )
            if value is None:
                continue
            # EQ で触ったバンドは点の色を変えて、スライダーとの対応を付ける。
            gain = self.eq.graphic[index] if index < len(self.eq.graphic) else 0.0
            touched = self.eq.mode == equalizer.MODE_GRAPHIC and abs(gain) >= 0.05
            color = ("#4ade80" if gain > 0 else "#f87171") if touched else "#e2e8f0"
            y = level_to_y(value)
            canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=color, outline="")

    # --- 座標と時間の対応 ---------------------------------------------------

    def _view_span(self) -> float:
        return max(1e-6, self.view_end - self.view_start)

    def _time_to_x(self, seconds: float, width: int) -> float:
        return (seconds - self.view_start) / self._view_span() * width

    def _x_to_time(self, x: float, width: int) -> float:
        width = max(1, width)
        return self.view_start + (x / width) * self._view_span()

    def _clamp(self, seconds: float) -> float:
        return max(0.0, min(float(seconds), self.duration))

    # --- 描画 ---------------------------------------------------------------

    def _schedule_render(self) -> None:
        """連続したリサイズ・ズームで ffmpeg を何度も叩かないようまとめる。

        **閉じている最中は取らない。** ウィジェットを壊すと `<Configure>` が
        飛んでここへ来るので、そこで予約すると誰も取り消せない
        （`destroy` の説明を参照）。
        """
        self._later("_render_after_id", 60, self._request_render)

    def _request_render(self) -> None:
        self._render_after_id = None
        if self.duration <= 0 or not self.source.is_file():
            return
        self._render_generation += 1
        generation = self._render_generation

        overview_width = max(200, self.overview.winfo_width())
        edit_width = max(200, self.edit.winfo_width())
        edit_height = max(60, self.edit.winfo_height())
        # **先読みが同じ幅で描けるように控えておく。** 幅はキャッシュの鍵に
        # 入っているので、当てずっぽうの幅で先読みしても 1 枚も当たらない。
        #
        # **変わったときだけ書く。** ここはズームやリサイズのたびに通るので、
        # 毎回 settings.json を読み書きすると、つまみを動かしている間じゅう
        # ディスクを叩き続けることになる。
        if int(overview_width) != self._remembered_overview_width:
            self._remembered_overview_width = int(overview_width)
            settings_module.update(editor_overview_width=int(overview_width))
        view_start = self.view_start
        view_span = self._view_span()
        source = self.source
        # 波形も EQ を掛けた結果を出す。触っているものが目に見えないと、
        # 何をしているのか分からないまま数字だけ動かすことになる。
        chain = self._analysis_filter_chain()
        queue_ = self._queue

        duration = self.duration
        jobs = {
            "overview": (0.0, duration, overview_width, self._overview_height),
            "edit": (view_start, view_span, edit_width, edit_height),
        }

        def worker() -> None:
            # **2 枚を並べて描く。** 順番に描くと足し算になるが、ffmpeg は別プロセスなので
            # 並べれば長いほう 1 枚ぶんで済む（実測 1,555ms -> 902ms。モノラル化と
            # 合わせて 296ms）。
            #
            # **描いている間は先読みを止める。** 先読みは急がない仕事なので、
            # 手を動かしている人の描画に道を譲る（`prefetch.py` の説明を参照）。
            prefetcher = prefetch.shared()
            prefetcher.pause()
            try:
                with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
                    futures = {
                        name: pool.submit(
                            waveform.render, source, begin, span, width_, height_,
                            filter_chain=chain,
                        )
                        for name, (begin, span, width_, height_) in jobs.items()
                    }
                    results = {name: future.result() for name, future in futures.items()}
            except Exception as err:  # noqa: BLE001 - 8-2: 黙って終わらせない
                # ここを限定した型だけにすると、想定外の例外でスレッドが黙って死に、
                # 結果が永久に返らない＝「描き直されない画面」になる。
                queue_.put(("render_error", (generation, str(err))))
                return
            finally:
                prefetcher.resume()
            # 何ピクセル幅で描いたかを一緒に返す。窓の大きさを変えた直後、
            # 新しい絵が届くまでの間に**古い絵と目盛りがずれる**のを防ぐために使う。
            widths = {name: job[2] for name, job in jobs.items()}
            queue_.put(("render", (generation, results, widths)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_rendered(self, generation: int, results: dict, widths: dict) -> None:
        # 最新の要求以外は捨てる（連続ズームで古い絵が後から出るのを防ぐ）。
        if generation != self._render_generation:
            return
        for name, canvas in (("overview", self.overview), ("edit", self.edit)):
            path = results.get(name)
            if not path:
                continue
            try:
                self._images[name] = tk.PhotoImage(file=str(path))
            except tk.TclError:
                self._images.pop(name, None)
                self._image_widths.pop(name, None)
            else:
                self._image_widths[name] = widths.get(name)
        self._redraw()

    def _drawing_width(self, name: str, canvas) -> int:
        """目盛り（ハンドル・カーソル・網掛け）を描くときの基準幅。

        **今出ている絵の幅に合わせる。** 窓の大きさを変えると、新しい絵が
        届くまでの数百 ms は**古い幅の絵**が貼られたままになる。その間に
        キャンバスの幅で線を引くと、絵と線がずれて「開始位置が動いた」ように
        見える（実際そう報告された）。位置そのものは動いていないので、
        **絵に合わせて描けばずれない**。
        """
        width = max(1, canvas.winfo_width())
        drawn = self._image_widths.get(name)
        if drawn and self._images.get(name) is not None:
            return max(1, int(drawn))
        return width

    def _redraw(self) -> None:
        self._draw_overview()
        self._draw_edit()

    def _draw_overview(self) -> None:
        canvas = self.overview
        canvas.delete("all")
        width = self._drawing_width("overview", canvas)
        image = self._images.get("overview")
        if image is not None:
            canvas.create_image(0, 0, image=image, anchor="nw")
        if self.duration <= 0:
            return

        # いま下段に出している範囲を帯で示す。
        left = self.view_start / self.duration * width
        right = self.view_end / self.duration * width
        canvas.create_rectangle(
            left, 0, right, self._overview_height, outline="#fbbf24", width=2, fill="#fbbf24",
            stipple="gray12",
        )
        for seconds, color in ((self.start, START_COLOR), (self.end, END_COLOR)):
            x = seconds / self.duration * width
            canvas.create_line(x, 0, x, self._overview_height, fill=color, width=1)

    def _draw_edit(self) -> None:
        canvas = self.edit
        canvas.delete("all")
        width = self._drawing_width("edit", canvas)
        height = max(1, canvas.winfo_height())
        image = self._images.get("edit")
        if image is not None:
            canvas.create_image(0, 0, image=image, anchor="nw")

        # 切り落とす範囲を暗くする。「切った結果どう残るか」を一目で分かるようにする。
        start_x = self._time_to_x(self.start, width)
        end_x = self._time_to_x(self.end, width)
        if start_x > 0:
            canvas.create_rectangle(0, 0, start_x, height, fill="#000000", stipple="gray50", outline="")
        if end_x < width:
            canvas.create_rectangle(end_x, 0, width, height, fill="#000000", stipple="gray50", outline="")

        # カットする範囲は赤の斜線で塗る。「ここは残らない」が一目で分かるように。
        for cut_start, cut_end in self.cuts:
            left = self._time_to_x(cut_start, width)
            right = self._time_to_x(cut_end, width)
            if right < 0 or left > width:
                continue
            canvas.create_rectangle(
                left, 0, right, height, fill=END_COLOR, stipple="gray25", outline=END_COLOR
            )
            if right - left > 30:
                canvas.create_text(
                    (left + right) / 2, height / 2, text="カット", fill="#fee2e2"
                )

        # ドラッグ中の選択範囲。
        if self.selection:
            left = self._time_to_x(self.selection[0], width)
            right = self._time_to_x(self.selection[1], width)
            canvas.create_rectangle(
                left, 0, right, height, fill="#fbbf24", stipple="gray12", outline="#fbbf24"
            )

        # フェードの掛かる範囲を斜めの線で示す。
        if self.fade_in > 1e-6:
            fade_x = self._time_to_x(self.start + self.fade_in, width)
            canvas.create_line(start_x, height, fade_x, 0, fill=START_COLOR, dash=(3, 3))
        if self.fade_out > 1e-6:
            fade_x = self._time_to_x(self.end - self.fade_out, width)
            canvas.create_line(fade_x, 0, end_x, height, fill=END_COLOR, dash=(3, 3))

        handles = [
            ("start", start_x, START_COLOR, "開始"),
            ("end", end_x, END_COLOR, "終了"),
        ]
        if self.intro_end is not None:
            # イントロの終わり。**区間と同じ見た目の印**にして、同じように
            # 掴めることが分かるようにする（色だけ変える）。
            handles.append(
                ("intro", self._time_to_x(self.intro_end, width), INTRO_COLOR, "イントロ終")
            )
        for name, x, color, label in handles:
            active = name == self._active_handle
            canvas.create_line(x, 0, x, height, fill=color, width=3 if active else 2)
            # 掴める幅を四角で見せる。細い線をぴったり狙わせないため。
            for top, bottom in ((0, 18), (height - 18, height)):
                canvas.create_rectangle(
                    x - self._grab_pixels // 2,
                    top,
                    x + self._grab_pixels // 2,
                    bottom,
                    fill=color,
                    outline="#0b0f14" if active else "",
                )
            canvas.create_text(
                min(max(x + self._grab_pixels, 24), width - 24),
                10,
                text=label,
                fill=color,
                anchor="w",
            )

        # 再生バー。**掴めることが見えるように頭を付ける。**
        # 1px の線だけだと、掴んで動かせるものだと思わない（DAW の再生ヘッドは
        # どれも頭が付いている）。掴める幅は GRAB_PIXELS なので、頭もその幅に合わせる。
        cursor_x = self._time_to_x(self._cursor_time, width)
        if 0 <= cursor_x <= width:
            canvas.create_line(
                cursor_x, 0, cursor_x, height,
                fill=CURSOR_COLOR, width=2 if self._scrubbing else 1,
            )
            canvas.create_polygon(
                cursor_x - self._grab_pixels // 2, 0,
                cursor_x + self._grab_pixels // 2, 0,
                cursor_x, 12,
                fill=CURSOR_COLOR,
                outline="#0b0f14" if self._scrubbing else "",
            )

        # 目盛り。1 画面に 6 本くらい出るように間隔を選ぶ。
        span = self._view_span()
        step = self._tick_step(span)
        tick = (int(self.view_start / step) + 1) * step
        while tick < self.view_end:
            x = self._time_to_x(tick, width)
            canvas.create_line(x, height - 12, x, height, fill="#94a3b8")
            canvas.create_text(x + 2, height - 20, text=format_time(tick)[:-2], fill="#94a3b8", anchor="w")
            tick += step

    @staticmethod
    def _tick_step(span: float) -> float:
        for candidate in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300):
            if span / candidate <= 8:
                return float(candidate)
        return 600.0

    # --- 操作 ---------------------------------------------------------------

    def _on_overview_click(self, event) -> None:
        if self.duration <= 0:
            return
        width = self._drawing_width("overview", self.overview)
        center = max(0.0, min(event.x / width, 1.0)) * self.duration
        span = self._view_span()
        self.view_start = max(0.0, min(center - span / 2, self.duration - span))
        self.view_end = self.view_start + span
        self._schedule_render()
        self._redraw()

    def _grab_target(self, x: float, width: int) -> Optional[str]:
        """その x で掴めるハンドル。近いほうを優先する。

        **再生バーは区間のハンドルより後に見る。** 止めている間、再生バーは
        開始位置の上に重なっている（`_cursor_time` の初期値が `start`）ので、
        先に見ると開始位置を掴めなくなる。区間を切るほうが主な作業なので、
        重なったときは区間のハンドルに譲る。
        """
        distances = {
            "start": abs(x - self._time_to_x(self.start, width)),
            "end": abs(x - self._time_to_x(self.end, width)),
        }
        # イントロの印も同じ流儀で掴める。置いていなければ無い印として扱う。
        if self.intro_end is not None:
            distances["intro"] = abs(x - self._time_to_x(self.intro_end, width))
        nearest = min(distances, key=distances.get)
        if distances[nearest] <= self._grab_pixels:
            return nearest
        if abs(x - self._time_to_x(self._cursor_time, width)) <= self._grab_pixels:
            return "cursor"
        return None

    def _on_edit_press(self, event) -> None:
        width = self._drawing_width("edit", self.edit)
        target = self._grab_target(event.x, width)
        if target == "cursor":
            # **元に戻す履歴には積まない。** 再生バーは曲の内容ではないので、
            # 動かしたことを Ctrl+Z で戻せてしまうと履歴が本題で埋まらなくなる。
            self._drag = "cursor"
            self._scrubbing = True
            self._drag_offset = self._cursor_time - self._x_to_time(event.x, width)
            return
        if target is not None:
            # ドラッグの前の位置を覚えておく（Ctrl+Z で戻せるように）。
            self._push_undo()
            self._drag = target
            self._set_active_handle(target)
            # **掴んだ位置とハンドルの差を覚えておく。**
            # これを持たずにドラッグ先へ直接合わせると、掴んだ瞬間に
            # ハンドルがクリック位置へ飛ぶ。ズームインしていると 1px が
            # 数ミリ秒なので気づかないが、ズームアウトすると 1px が 0.3 秒に
            # なり、線の近くを掴んだだけで数秒ずれる
            # （「ズームアウトすると開始地点がずれる」の正体がこれ）。
            handle_time = {"start": self.start, "end": self.end}.get(
                target, self.intro_end if self.intro_end is not None else self.start
            )
            self._drag_offset = handle_time - self._x_to_time(event.x, width)
        else:
            # ハンドルから離れた場所は、ドラッグなら範囲選択・クリックなら再生位置。
            # どちらかは離すときに決まるので、ここでは起点だけ覚えておく。
            self._drag = "select"
            self._drag_offset = 0.0
            self._select_anchor = self._clamp(self._x_to_time(event.x, width))
            self._select_moved = False

    def _on_edit_drag(self, event) -> None:
        if self._drag is None:
            return
        width = self._drawing_width("edit", self.edit)
        if self._drag == "cursor":
            seconds = self._clamp(self._x_to_time(event.x, width) + self._drag_offset)
            self._cursor_time = seconds
            self._redraw()
            self._scrub_to(seconds)
            return
        if self._drag == "select":
            current = self._clamp(self._x_to_time(event.x, width))
            if abs(current - self._select_anchor) > 0.01:
                self._select_moved = True
                self.selection = (
                    min(self._select_anchor, current),
                    max(self._select_anchor, current),
                )
                self._update_selection_label()
            self._redraw()
            return

        seconds = self._clamp(self._x_to_time(event.x, width) + self._drag_offset)
        if self._drag == "intro":
            low, high = self._intro_limits()
            self.intro_end = min(max(seconds, low), high)
            self.intro_var.set(self._intro_entry_text())
            self._refresh_intro_note()
            self._redraw()
            return
        if self._drag == "start":
            self.start = min(seconds, self.end - 0.05)
        else:
            self.end = max(seconds, self.start + 0.05)
        self._sync_entries()
        self._redraw()

    def _on_edit_motion(self, event) -> None:
        """ハンドルの上ではカーソルを変えて、掴めることを見せる。"""
        width = self._drawing_width("edit", self.edit)
        target = self._grab_target(event.x, width)
        # 再生バーは掴むと横に「運ぶ」ものなので、区間のハンドルとは形を変える。
        cursor = {"cursor": "hand2"}.get(target, "sb_h_double_arrow" if target else "")
        if cursor != self._hover_cursor:
            self._hover_cursor = cursor
            try:
                self.edit.configure(cursor=cursor)
            except tk.TclError:  # pragma: no cover - カーソル名が無い環境
                pass

    def _on_edit_release(self, _event) -> None:
        if self._drag is None:
            return
        if self._drag == "cursor":
            # **離した場所から続ける。** 鳴らしていれば飛んで続き、
            # 止めていればバーが動くだけ（`_seek_to` がどちらも面倒を見る）。
            self._drag = None
            self._scrubbing = False
            self._seek_to(self._cursor_time)
            return
        if self._drag == "select":
            # 動かしていなければ、ただのクリック＝再生位置の指定。
            if not self._select_moved:
                self.selection = None
                self._update_selection_label()
                self._drag = None
                anchor, self._select_anchor = self._select_anchor, None
                # **鳴らしている最中ならそこへ飛ぶ。** 止めてから押し直させると、
                # 「今の一小節をもう一度」が毎回 3 手になる。
                self._seek_to(anchor)
                return
            self._drag = None
            self._select_anchor = None
            self._redraw()
            return
        self._drag = None
        self._clamp_fades()
        self._sync_entries()
        self._redraw()

    # --- キー操作 -----------------------------------------------------------

    @staticmethod
    def _keys_are_for_canvas(event) -> bool:
        """数値欄に入力中はキーを横取りしない。

        これをやらないと、開始位置を打ち込もうとした矢印キーで
        ハンドルが動いてしまう（何が起きたのか分からない挙動になる）。

        判定に `focus_get()` ではなく **イベントを受けたウィジェット**を使う。
        キーイベントはフォーカスのあるウィジェットから bindtags を辿って
        上がってくるので `event.widget` が本来の宛先で、
        `focus_get()` はアプリ自体が前面に無いと None を返してしまう。
        """
        return not isinstance(getattr(event, "widget", None), (ttk.Entry, tk.Entry))

    #: 矢印キーで動かせる印。Tab はこの順に回る。
    HANDLE_LABELS = {"start": "開始", "end": "終了", "intro": "イントロの終わり"}

    def _set_active_handle(self, which: str) -> None:
        self._active_handle = which
        if hasattr(self, "handle_label"):
            label = self.HANDLE_LABELS.get(which, "開始")
            self.handle_label.configure(text=f"矢印キーで動かす対象: {label}")
        if hasattr(self, "edit"):
            self._redraw()

    def _handle_order(self) -> list:
        """Tab で回る順。**イントロは置いてあるときだけ挟む。**

        置いていない曲で空振りの段が挟まると、Tab を 2 回押さないと
        終了位置へ行けなくなる（イントロを使うのは一部の曲だけ）。
        """
        order = ["start", "end"]
        if self.intro_end is not None:
            order.append("intro")
        return order

    def _on_tab(self, event):
        """Tab で動かす印を切り替える（開始 → 終了 → イントロ → 開始）。"""
        if not self._keys_are_for_canvas(event):
            return None
        order = self._handle_order()
        try:
            index = order.index(self._active_handle)
        except ValueError:
            index = -1
        self._set_active_handle(order[(index + 1) % len(order)])
        self._redraw()
        return "break"

    def _on_space(self, event):
        if not self._keys_are_for_canvas(event):
            return None
        self._toggle_playback()
        return "break"

    def _nudge(self, direction: int, event):
        """矢印キーでハンドルを細かく動かす。Shift でさらに細かく。"""
        if not self._keys_are_for_canvas(event):
            return None
        # event.state のビット 0 が Shift。押されていれば細かい刻みにする。
        fine = bool(getattr(event, "state", 0) & 0x0001)
        step = self._nudge_step(fine) * direction

        if self._active_handle == "intro":
            if self.intro_end is None:
                return "break"
            low, high = self._intro_limits()
            self.intro_end = min(max(self.intro_end + step, low), high)
            self.intro_var.set(self._intro_entry_text())
            self._refresh_intro_note()
            self._ensure_handle_visible()
            self._redraw()
            return "break"
        if self._active_handle == "start":
            self.start = self._clamp(min(self.start + step, self.end - 0.05))
        else:
            self.end = self._clamp(max(self.end + step, self.start + 0.05))
        self._clamp_fades()
        self._sync_entries()
        self._ensure_handle_visible()
        self._redraw()
        return "break"

    def _ensure_handle_visible(self) -> None:
        """動かしているハンドルが表示範囲の外へ出たら追いかける。

        見えない場所で値だけ動くと、何をしているか分からなくなる。
        """
        target = {
            "start": self.start,
            "end": self.end,
            "intro": self.intro_end if self.intro_end is not None else self.start,
        }.get(self._active_handle, self.start)
        span = self._view_span()
        if self.view_start <= target <= self.view_end:
            return
        self.view_start = max(0.0, min(target - span / 2, self.duration - span))
        self.view_end = self.view_start + span
        self._schedule_render()

    def _on_wheel(self, event) -> None:
        width = self._drawing_width("edit", self.edit)
        anchor = self._x_to_time(event.x, width)
        self._zoom(0.8 if event.delta > 0 else 1.25, anchor)

    def _on_shift_wheel(self, event) -> None:
        span = self._view_span()
        delta = span * (-0.2 if event.delta > 0 else 0.2)
        self.view_start = max(0.0, min(self.view_start + delta, self.duration - span))
        self.view_end = self.view_start + span
        self._schedule_render()
        self._redraw()

    def _zoom(self, factor: float, anchor: Optional[float] = None) -> None:
        if self.duration <= 0:
            return
        span = self._view_span()
        if anchor is None:
            anchor = self.view_start + span / 2
        new_span = max(MIN_VIEW_SECONDS, min(span * factor, self.duration))
        ratio = (anchor - self.view_start) / span
        self.view_start = max(0.0, min(anchor - new_span * ratio, self.duration - new_span))
        self.view_end = self.view_start + new_span
        self._schedule_render()
        self._redraw()

    def _zoom_all(self) -> None:
        self.view_start = 0.0
        self.view_end = self.duration
        self._schedule_render()
        self._redraw()

    # --- 数値欄 -------------------------------------------------------------

    def _sync_entries(self) -> None:
        # 区間が動いたぶんイントロの印を収め直す（ここを通せば、ドラッグでも
        # 矢印キーでも数値欄でも取りこぼさない）。
        self._clamp_intro()
        self.start_var.set(format_time(self.start))
        self.end_var.set(format_time(self.end))
        self.fade_in_var.set(f"{self.fade_in:.1f}")
        self.fade_out_var.set(f"{self.fade_out:.1f}")
        self._update_length_label()

    def _apply_entries(self) -> None:
        """数値欄からハンドルへ反映する。読めない値は元に戻すだけで騒がない。"""
        try:
            start = self._clamp(parse_time(self.start_var.get()))
            end = self._clamp(parse_time(self.end_var.get()))
            fade_in = max(0.0, float(self.fade_in_var.get() or 0))
            fade_out = max(0.0, float(self.fade_out_var.get() or 0))
        except ValueError:
            self._sync_entries()
            return
        if end <= start:
            self._sync_entries()
            return
        self.start, self.end = start, end
        self.fade_in, self.fade_out = fade_in, fade_out
        self._clamp_fades()
        self._sync_entries()
        self._redraw()

    def _clamp_fades(self) -> None:
        """フェードの合計が編集後の長さを超えないようにする。

        超えたまま保存させると `set_song_edit` で弾かれるので、その手前で詰める。
        """
        length = max(0.0, self.end - self.start)
        self.fade_in = min(self.fade_in, length)
        self.fade_out = min(self.fade_out, max(0.0, length - self.fade_in))

    def _update_length_label(self) -> None:
        """長さはカットを引いた「実際に鳴る長さ」を出す。

        区間の引き算だけを出すと、カットしたのに数字が変わらず
        「効いていない」ように見える。

        **速さを変えていればそのぶんも掛ける。** 実際に鳴る長さを出すのが
        ここの役目なので、1.5 倍速にしたら数字も 1/1.5 にならないと嘘になる。
        """
        raw = max(0.0, self.end - self.start)
        kept = raw - sum(
            max(0.0, min(self.end, b) - max(self.start, a)) for a, b in self.cuts
        )
        scale = self.fx.duration_scale()
        speed_note = f"・速さ×{self.fx.speed:.2f}" if self.fx.changes_speed() else ""
        if self.cuts:
            self.length_var.set(
                f"長さ {format_time(max(0.0, kept) * scale)}"
                f"（カット前 {format_time(raw * scale)}{speed_note}）"
            )
        else:
            self.length_var.set(f"長さ {format_time(raw * scale)}{speed_note}")

    def _update_selection_label(self) -> None:
        if not hasattr(self, "cut_label"):
            return
        pieces = []
        if self.selection:
            begin, finish = self.selection
            pieces.append(f"選択 {format_time(begin)}〜{format_time(finish)}")
        if self.cuts:
            total = sum(b - a for a, b in self.cuts)
            pieces.append(f"カット {len(self.cuts)} 箇所 / 計 {total:.1f} 秒")
        self.cut_label.configure(text="　".join(pieces))

    # --- カット -------------------------------------------------------------

    def _cut_selection(self) -> None:
        if not self.selection:
            messagebox.showinfo(
                "範囲が選ばれていません",
                "波形の上をドラッグして、取り除きたい範囲を選んでください。",
                parent=self,
            )
            return
        begin, finish = self.selection
        # 区間の外は切っても意味がないので、内側へ丸める。
        begin = max(begin, self.start)
        finish = min(finish, self.end)
        if finish - begin < 0.02:
            messagebox.showinfo("範囲が短すぎます", "もう少し広く選んでください。", parent=self)
            return

        kept = (self.end - self.start) - sum(
            max(0.0, min(self.end, b) - max(self.start, a)) for a, b in self.cuts
        ) - (finish - begin)
        if kept < 0.1:
            messagebox.showerror(
                "カットできません", "これ以上カットすると曲が残りません。", parent=self
            )
            return

        self._push_undo()
        self.cuts.append((begin, finish))
        self.cuts.sort()
        self.selection = None
        self._after_cut_changed()

    def _undo_cut(self) -> None:
        if not self.cuts:
            return
        self.cuts.pop()
        self._after_cut_changed()

    def _clear_cuts(self) -> None:
        if not self.cuts:
            return
        self.cuts = []
        self._after_cut_changed()

    def _after_cut_changed(self) -> None:
        self._clamp_fades()
        self._sync_entries()
        self._update_selection_label()
        self._redraw()

    def _update_volume_label(self) -> None:
        self.volume_label.configure(text=f"{self.volume_var.get() * 100:.0f}%")

    # --- イントロ -----------------------------------------------------------

    def _intro_entry_text(self) -> str:
        return format_time(self.intro_end) if self.intro_end is not None else ""

    def _intro_limits(self) -> tuple:
        """イントロの終わりを置ける範囲 `(下限, 上限)`。

        妥当なのは `edit_start < intro_end < edit_end` のあいだだけ
        （`models.Song.has_intro` と `db.set_song_intro` が同じ判定をしている）。
        印が重なると掴めないので、区間のハンドル同士と同じだけ間を空ける。
        """
        return (self.start + MIN_INTRO_MARGIN, self.end - MIN_INTRO_MARGIN)

    def _intro_is_valid(self) -> bool:
        if self.intro_end is None:
            return False
        low, high = self._intro_limits()
        return low - 1e-9 <= self.intro_end <= high + 1e-9

    def _refuse_intro(self, reason: str) -> None:
        """**画面で断る。** 例外を素通しさせず、なぜ置けないかをその場に出す。"""
        self.intro_note.configure(text=reason, foreground="#b91c1c")
        self.intro_var.set(self._intro_entry_text())

    def _refresh_intro_note(self) -> None:
        if self.intro_end is None:
            text = (
                "イントロ無し（曲は 1 本で鳴ります）。"
                "置くと、イントロを鳴らし終えてから本体をループします"
            )
        else:
            main = max(0.0, self.end - self.intro_end)
            text = (
                f"イントロ {format_time(max(0.0, self.intro_end - self.start))}"
                f" → 本体 {format_time(main)}（本体だけがループします）"
            )
        self.intro_note.configure(text=text, foreground="#666")

    def _set_intro_end(self, seconds: Optional[float]) -> bool:
        """イントロの終わりを置く。置けたら True。**置けない理由は画面に出す。**"""
        if seconds is None:
            self._push_undo()
            self.intro_end = None
            self.intro_var.set("")
            self._refresh_intro_note()
            self._redraw()
            return True
        low, high = self._intro_limits()
        if high <= low:
            self._refuse_intro(
                "使う区間が短すぎて、イントロの切れ目を置けません。"
            )
            return False
        seconds = float(seconds)
        if seconds < low:
            self._refuse_intro(
                f"イントロの終わりは開始位置（{format_time(self.start)}）より"
                "後ろにしてください。"
            )
            return False
        if seconds > high:
            self._refuse_intro(
                f"イントロの終わりは終了位置（{format_time(self.end)}）より"
                "手前にしてください。"
            )
            return False
        self._push_undo()
        self.intro_end = seconds
        self.intro_var.set(self._intro_entry_text())
        self._set_active_handle("intro")
        self._refresh_intro_note()
        self._redraw()
        return True

    def _apply_intro_entry(self) -> None:
        """数値欄からイントロの印へ。空なら「イントロ無し」。"""
        text = (self.intro_var.get() or "").strip()
        if not text:
            if self.intro_end is not None:
                self._set_intro_end(None)
            return
        try:
            seconds = parse_time(text)
        except ValueError as err:
            self._refuse_intro(str(err))
            return
        if self.intro_end is not None and abs(seconds - self.intro_end) < 1e-6:
            return
        self._set_intro_end(seconds)

    def _set_intro_here(self) -> None:
        """再生バーの位置をイントロの終わりにする。"""
        self._set_intro_end(self._cursor_time)

    def _clear_intro(self) -> None:
        if self.intro_end is None:
            self._refresh_intro_note()
            return
        self._set_intro_end(None)
        if self._active_handle == "intro":
            self._set_active_handle("start")

    def _clamp_intro(self) -> None:
        """区間を動かしたとき、イントロの印を中に収め直す。

        **落とさずに詰める。** 開始位置を行き過ぎて戻しただけでイントロが
        消えると、置き直させることになる。収まる幅が無くなったときだけ外す
        （そのままだと保存が `db.set_song_intro` に弾かれる）。
        """
        if self.intro_end is not None:
            low, high = self._intro_limits()
            if high <= low:
                self.intro_end = None
            else:
                self.intro_end = min(max(self.intro_end, low), high)
        # 印が無くなった場合も含めて、いつでも画面と一致させる
        # （`_undo` から戻ってきたときもここを通る）。
        if hasattr(self, "intro_var"):
            self.intro_var.set(self._intro_entry_text())
            self._refresh_intro_note()

    def _play_intro_seam(self) -> None:
        """イントロ→本体の繋ぎ目を鳴らす（イントロの終わり → 本体の頭）。

        **ループの繋ぎ目（`_play_loop_seam`）と同じ作り**にしてある。
        ワーカーで WAV を用意して `seam` と同じ道でキューへ返し、
        カーソルは動かさずに注記だけ出す。

        違うのは切り出し方だけ。イントロと本体は**元の音では続きの音**で、
        フェードインはイントロ側・フェードアウトは本体側へ割り振ってあるので
        （`builder.song_audio_options`）繋ぎ目には何も掛からない。
        だから 2 区間を繋ぐ必要がなく、印をまたいでそのまま切り出せば
        パックの 2 本を続けて鳴らしたのと同じ音になる。
        **実機と違うのは切り替わる瞬間の間合いだけ**（そこは画面では作れない）。
        """
        if not HAS_WINSOUND:
            messagebox.showinfo(
                "再生できません",
                "この環境では音を鳴らせません（Windows 以外）。",
                parent=self,
            )
            return
        if not self._intro_is_valid():
            messagebox.showinfo(
                "イントロがありません",
                "先に「ここに置く」でイントロの終わりを決めてください。",
                parent=self,
            )
            return
        self._stop_playback()

        intro_end = float(self.intro_end)
        span = max(
            0.05,
            min(
                INTRO_SEAM_SECONDS,
                intro_end - self.start,
                self.end - intro_end,
            ),
        )
        target = paths.editor_temp_dir() / f"{self.addon.slug}_{self.song.slug}_intro_seam.wav"
        self.playback_note.configure(text="イントロの繋ぎ目を作っています…")
        queue_ = self._queue
        source = self.source
        chain = self._playback_filter_chain()

        def worker() -> None:
            try:
                waveform.extract_wav(
                    source,
                    target,
                    start=max(0.0, intro_end - span),
                    duration=span * 2,
                    filter_chain=chain,
                )
            except (waveform.WaveformError, audio.AudioError, OSError) as err:
                queue_.put(("play_error", str(err)))
                return
            queue_.put(("intro_seam", (target, span)))

        threading.Thread(target=worker, daemon=True).start()

    def _start_intro_seam_playback(self, payload) -> None:
        path, span = payload
        self._start_seam_playback(
            path,
            note=(
                f"イントロの繋ぎ目を試聴中（イントロの終わり {span:.1f} 秒 → "
                f"本体の頭 {span:.1f} 秒。実機との違いは切り替わる瞬間の間合いだけ）"
            ),
            seconds=span * 2,
        )

    # --- 歌詞 ---------------------------------------------------------------

    def _lyric_position(self) -> Optional[float]:
        """歌詞に打刻する時刻（**本体が鳴り始めてからの秒**）。

        アドオンが歌詞を出すのは本体の段だけで、経過秒は本体が鳴り始めた
        ところから数える（イントロ中は歌詞を出さない）。だから基準は
        イントロがあれば `intro_end`、無ければ開始位置になる。
        カットと速さのぶんも引く／掛ける — ここを素の秒で渡すと、
        カットした曲では歌詞が丸ごとずれる。

        本体より手前を指しているときは `None`（打てる時刻が無い）。
        """
        base = float(self.intro_end) if self._intro_is_valid() else self.start
        cursor = self._cursor_time
        if cursor < base - 1e-6:
            return None
        kept = (cursor - base) - sum(
            max(0.0, min(cursor, b) - max(base, a)) for a, b in self.cuts
        )
        return max(0.0, kept * self.fx.duration_scale())

    def _refresh_lyrics_button(self) -> None:
        """歌詞が入っているかをボタンで分かるようにする（開かないと分からないと困る）。"""
        mark = " ●" if self.lyrics_text.strip() else ""
        self.lyrics_button.configure(text=f"歌詞…{mark}")

    def _open_lyrics(self) -> None:
        """歌詞の打ち込み画面を開く。

        **他の窓を掴まない（`grab_set` しない）。** 打刻は鳴らしている音を
        聞きながらやるもので、再生を触れなくなると使えない。
        代わりに**二重には開かせない**（片方の保存がもう片方に消される）。
        """
        from . import lyrics_dialog

        if self._lyrics_dialog is not None:
            try:
                if self._lyrics_dialog.winfo_exists():
                    self._lyrics_dialog.deiconify()
                    self._lyrics_dialog.lift()
                    self._lyrics_dialog.focus_set()
                    return
            except tk.TclError:  # pragma: no cover - 既に壊れている場合
                pass
            self._lyrics_dialog = None
        self._lyrics_dialog = lyrics_dialog.open_lyrics(
            self,
            self.db,
            # **開き直したときに前の保存が見えるように。** `self.song` は
            # 画面を開いたときの写しなので、歌詞だけ今の値に差し替えて渡す。
            replace(self.song, lyrics=self.lyrics_text),
            position_provider=self._lyric_position,
            on_saved=self._on_lyrics_saved,
        )

    def _on_lyrics_saved(self, text: str) -> None:
        self.lyrics_text = str(text or "")
        self._refresh_lyrics_button()

    # --- 離れて聞いた音 -----------------------------------------------------

    @staticmethod
    def _distance_label(blocks: float) -> str:
        return "手元" if not blocks else f"{blocks:g} ブロック"

    def _distance_blocks(self) -> float:
        """選ばれている距離（ブロック）。「手元」は 0。"""
        text = (self.distance_var.get() or "").strip()
        if not text or text == "手元":
            return 0.0
        try:
            return max(0.0, float(text.split()[0]))
        except ValueError:  # pragma: no cover - 読み取り専用の一覧なので来ない
            return 0.0

    def _hear_range(self) -> float:
        try:
            value = float((self.hear_range_var.get() or "").strip())
        except ValueError:
            return DEFAULT_HEAR_RANGE
        return value if value > 0 else DEFAULT_HEAR_RANGE

    def _distance_gain(self) -> float:
        """距離で落ちる音量。**近似**（`1 - 距離 / 聞こえる範囲`）。

        🔴 **Minecraft は距離で音がこもらない。** 低域だけ残るような変化は
        起きず、距離で変わるのは音量だけ。だからフィルタは掛けない。
        """
        blocks = self._distance_blocks()
        if blocks <= 0:
            return 1.0
        return max(0.0, 1.0 - blocks / self._hear_range())

    def _refresh_distance_note(self) -> None:
        blocks = self._distance_blocks()
        if blocks <= 0:
            self.distance_note.configure(
                text="手元で聞いています（減衰なし）", foreground="#666"
            )
            return
        gain = self._distance_gain()
        if gain <= 0:
            self.distance_note.configure(
                text=f"聞こえる範囲（{self._hear_range():g} ブロック）の外なので聞こえません",
                foreground="#b91c1c",
            )
            return
        self.distance_note.configure(
            text=f"音量 {gain * 100:.0f}%（近似。実機の減衰そのままではありません）",
            foreground="#666",
        )

    def _on_distance_changed(self) -> None:
        self._refresh_distance_note()
        self._schedule_eq_restart()

    # --- 再生 ---------------------------------------------------------------

    def _play(self, begin: float, end: Optional[float]) -> None:
        if not HAS_WINSOUND:
            messagebox.showinfo(
                "再生できません",
                "この環境では音を鳴らせません（Windows 以外）。\n"
                "波形の編集と保存は使えます。",
                parent=self,
            )
            return
        self._stop_playback()
        self._play_generation += 1
        self._play_end = end
        self._prefetched = None
        self._playing = True
        self.playback_note.configure(text="再生の準備をしています…")
        self._request_window(begin, self._play_generation, play_now=True)

    def _playback_key(self, begin: float, length: float, chain: str):
        """その窓の置き場（中身から決まる名前）と、もう切り出してあるか。

        以前は 2 つの名前を交互に使い回していたので、**戻ってきたときには
        もう上書きされていた**。A/B の切り替えや頭出しの繰り返しで、同じ窓を
        何度も切り直していたことになる（1 窓 157ms）。
        """
        rate = int(self.prefs.get("preview_sample_rate", waveform.PREVIEW_SAMPLE_RATE))
        target = playcache.path_for(self.source, begin, length, chain, rate)
        return target, playcache.find(self.source, begin, length, chain, rate)

    def _window_length(self, begin: float) -> Optional[float]:
        """この窓で鳴らす長さ。終わりまで届くなら残りぶん。無ければ None。"""
        limit = self._play_end if self._play_end is not None else self.duration
        remaining = limit - begin
        if remaining <= 0.01:
            return None
        return min(float(self.prefs.get("play_window_seconds", PLAY_WINDOW_SECONDS)), remaining)

    def _request_window(self, begin: float, generation: int, play_now: bool) -> None:
        length = self._window_length(begin)
        if length is None:
            if play_now:
                self._stop_playback()
            return
        queue_ = self._queue
        source = self.source
        chain = self._playback_filter_chain()
        target, cached = self._playback_key(begin, length, chain)

        if cached is not None:
            # **もう切り出してある。** ffmpeg を起こさずにその場で渡す
            # （A/B の切り替えや頭出しの繰り返しがここで効く）。
            queue_.put(("play", (generation, cached, begin, length, play_now)))
            return

        rate = int(self.prefs.get("preview_sample_rate", waveform.PREVIEW_SAMPLE_RATE))

        def worker() -> None:
            try:
                waveform.extract_wav(
                    source, target, begin, length, sample_rate=rate, filter_chain=chain
                )
            except (waveform.WaveformError, audio.AudioError, OSError) as err:
                queue_.put(("play_error", str(err)))
                return
            queue_.put(("play", (generation, target, begin, length, play_now)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_window_ready(
        self, generation: int, path: Path, begin: float, length: float, play_now: bool
    ) -> None:
        # 作り直しの途中で条件が変わったぶんは捨てる。
        if generation != self._play_generation or not self._playing:
            return
        if play_now:
            self._start_window(path, begin, length)
        else:
            self._prefetched = (path, begin, length)

    def _start_window(self, path: Path, begin: float, length: float) -> None:
        try:
            # **速さを変えていれば倍率も渡す。** 切り出した窓は元の曲より
            # 短い（長い）ので、装置の言う位置をそのまま使うと
            # 再生カーソルが音から離れていく。
            self._player.open(path, origin=begin, scale=self._time_scale())
            self._player.play(0)
        except player.PlayerError as err:
            self.playback_note.configure(text=f"再生できません: {err}")
            self._playing = False
            return
        self.playback_note.configure(text="再生中")
        self._paused = False
        self._play_origin = begin
        self._play_limit = begin + length
        self._playing = True
        self._play_path = path
        # スペクトルアナライザーは**鳴らしているファイルそのもの**を読む。
        # 別に作った音を測ると、EQ を触った瞬間だけ絵と音が食い違う。
        self._analyzer_reader.open(path)

        # 次の窓は鳴らしている間に用意しておく。繋ぎ目の間を詰めるため。
        self._prefetched = None
        self._request_window(begin + length, self._play_generation, play_now=False)
        self._schedule_cursor()
        if self._analyzer_window is not None:
            self._analyzer_window.set_note("")
        self._schedule_analyzer()
        self._prune_playcache()

    def _prune_playcache(self) -> None:
        """溜まりすぎた切り出しを捨てる。**裏でやる。**

        いま鳴らしている窓と先読みした窓は残す（消せないだけでなく、
        次に使うものを捨てるのは無駄）。
        """
        keep = [path for path in (self._play_path,) if path is not None]
        if self._prefetched is not None:
            keep.append(self._prefetched[0])
        threading.Thread(
            target=lambda: playcache.prune(tuple(keep)), daemon=True
        ).start()

    def _prefetch_first_window(self) -> None:
        """開始位置の 1 窓を裏で用意しておく。

        「▶ 開始位置から」は頭出しの確認で何度も押すもの。押してから
        0.2 秒待たされるのは、1 回なら気にならないが繰り返すと効いてくる。

        **鳴らし始めはしない。** 勝手に音が出るのは驚くだけ。
        """
        if not HAS_WINSOUND or not self.prefs.get("playback_prefetch", True):
            return
        if self.duration <= 0 or not self.source.is_file():
            return
        begin = self.start
        length = self._window_length(begin)
        if length is None:
            return
        chain = self._playback_filter_chain()
        target, cached = self._playback_key(begin, length, chain)
        if cached is not None:
            return
        source = self.source
        rate = int(self.prefs.get("preview_sample_rate", waveform.PREVIEW_SAMPLE_RATE))

        def worker() -> None:
            try:
                waveform.extract_wav(
                    source, target, begin, length, sample_rate=rate, filter_chain=chain
                )
            except Exception:  # noqa: BLE001 - 先読みの失敗で本体を止めない
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _advance_window(self) -> None:
        """窓の終わりまで来たので次へ繋ぐ。

        **時計ではなく、装置が鳴り終わったかで判断する**（`_tick_cursor` から呼ぶ）。
        以前は「窓の長さぶん後」に予約したタイマーで切り替えていたが、
        一時停止するとタイマーだけ進んでしまう。
        """
        if not self._playing:
            return
        next_begin = self._play_limit
        if self._window_length(next_begin) is None:
            self._stop_playback()
            self._cursor_time = self._clamp(next_begin)
            self._redraw()
            return
        if self._prefetched is not None:
            self._start_window(*self._prefetched)
        else:
            # 先読みが間に合わなかったら、その場で作る（少し間が空く）。
            self._request_window(next_begin, self._play_generation, play_now=True)

    def _restart_playback_for_eq(self) -> None:
        """イコライザを変えたので、いまの位置から鳴らし直す。

        `winsound` は鳴っている音にフィルタを掛け直せないので、
        **作り直して掛け直す**しかない。窓に区切ってあるので待ちは 0.2 秒ほど。
        """
        self._eq_restart_after_id = None
        if not self._playing:
            return
        position = self._cursor_time
        limit = self._play_end if self._play_end is not None else self.duration
        if position >= limit - 0.05:
            return
        self._play(position, self._play_end)

    def _schedule_eq_restart(self) -> None:
        """スライダーを動かしている最中に何度も作り直さないようまとめる。"""
        if not self._playing:
            return
        self._later(
            "_eq_restart_after_id",
            int(self.prefs.get("eq_restart_delay_ms", EQ_RESTART_DELAY_MS)),
            self._restart_playback_for_eq,
        )

    def _cancel_after(self, attribute: str) -> None:
        after_id = getattr(self, attribute, None)
        if after_id is None:
            return
        try:
            self.after_cancel(after_id)
        except tk.TclError:
            pass
        setattr(self, attribute, None)

    def _later(self, attribute: str, delay_ms: int, callback) -> None:
        """`attribute` に覚えた予約を取り直す。**閉じている最中は取らない。**

        予約を 1 本ずつしか持たない形にしておかないと、追えなくなったものが
        画面の消えたあとに発火する（`destroy` の説明を参照）。
        """
        self._cancel_after(attribute)
        if self._closing:
            return
        setattr(self, attribute, self.after(delay_ms, callback))

    def _schedule_cursor(self) -> None:
        """カーソルの見張りを 1 本だけ予約する。

        **予約する前に必ず前のものを消す。** 窓を繋ぐたびに `_tick_cursor` を
        呼ぶので、消さずに予約すると 2 本目以降が id で追えなくなり、
        画面を閉じたあとに発火して Tcl が `invalid command name` を投げる。
        """
        self._later(
            "_cursor_after_id",
            int(self.prefs.get("cursor_interval_ms", CURSOR_INTERVAL_MS)),
            self._tick_cursor,
        )

    def _tick_cursor(self) -> None:
        """**装置に今の位置を聞く。** 経過時間からの推測ではない。

        推測していたころは、一時停止も作れなかったし、ずれていても
        気づけなかった（画面のカーソルと聞こえる音が食い違う）。
        """
        if not self._playing:
            return
        self._schedule_cursor()

        position = self._player.position()
        # 掴んでいる最中は装置の値で上書きしない（手で動かしているほうが正）。
        if position is not None and not self._scrubbing:
            self._cursor_time = self._clamp(position)
        self._follow_playhead()
        self._redraw()

        if self._paused:
            return
        # 鳴り終わっていれば次の窓へ。装置が「もう鳴っていない」と言うまで待つので、
        # 一時停止した時間ぶんズレることがない。
        if self._player.mode() not in ("playing", None):
            self._advance_window()

    def _play_from_cursor(self) -> None:
        self._play(self._cursor_time, None)

    def _play_from_start(self) -> None:
        """**開始位置から**鳴らす。終わりまで止めない。

        「選択範囲を試聴」は開始〜終了で止まるが、
        「その曲が実際にどう始まるか」を頭出しして確かめたいことが多い。
        """
        self._cursor_time = self.start
        self._play(self.start, None)

    def _play_selection(self) -> None:
        self._cursor_time = self.start
        self._play(self.start, self.end)

    def _toggle_playback(self) -> None:
        """Space。鳴っていれば一時停止 / 止まっていれば再開または再生。"""
        if self._playing:
            self._toggle_pause()
        else:
            self._play_from_cursor()

    def _toggle_pause(self) -> None:
        if not self._playing:
            self._play_from_cursor()
            return
        if self._paused:
            self._player.resume()
            self._paused = False
            self.playback_note.configure(text="再生中")
            self._tick_cursor()
            self._schedule_analyzer()
        else:
            self._player.pause()
            self._paused = True
            self.playback_note.configure(text="一時停止中")

    def _seek_to(self, seconds: float) -> None:
        """鳴らしたまま位置を変える。窓の中なら作り直さずに飛べる。"""
        seconds = self._clamp(seconds)
        self._cursor_time = seconds
        if not self._playing:
            self._redraw()
            return
        inside = (
            self._play_limit is not None
            and self._play_origin <= seconds < self._play_limit
        )
        if inside and self._player.is_open:
            # 元の曲の時刻 → ファイルの中の位置（速さを変えていれば縮む）。
            self._player.play(self._player.offset_ms(seconds))
            self._paused = False
            self.playback_note.configure(text="再生中")
            self._redraw()
            return
        # 窓の外なら作り直す（0.2 秒ほど）。
        self._play(seconds, self._play_end)

    # --- スペクトルアナライザー ---------------------------------------------

    def _toggle_analyzer_window(self) -> None:
        """スペクトルアナライザーの窓を出し入れする。

        **開いているかどうかを覚える。** 使う人は「出しっぱなしにするか、
        まったく使わないか」のどちらかで、開くたびに押し直したくはない。
        """
        if self._analyzer_window is not None:
            self._analyzer_window.close()
            return
        self._open_analyzer_window()
        settings_module.update(analyzer_open=True)

    def _open_analyzer_window(self) -> None:
        if self._analyzer_window is not None:
            return
        window = analyzer_window.AnalyzerWindow(self, on_close=self._on_analyzer_closed)
        self._analyzer_window = window
        self.analyzer_button.configure(text="いま鳴っている音を閉じる")
        window.set_note("再生すると出ます" if not self._playing else "")
        self._schedule_analyzer()

    def _on_analyzer_closed(self) -> None:
        self._analyzer_window = None
        self._cancel_after("_analyzer_after_id")
        if self.analyzer_button.winfo_exists():
            self.analyzer_button.configure(text="いま鳴っている音…")
        settings_module.update(analyzer_open=False)

    def _schedule_analyzer(self) -> None:
        if self._analyzer_window is None or not self._playing:
            return
        self._later(
            "_analyzer_after_id",
            int(self.prefs.get("analyzer_interval_ms", 50)),
            self._tick_analyzer,
        )

    def _tick_analyzer(self) -> None:
        """鳴っている音のその瞬間を測って描く。

        **鳴らしているファイルそのものを読む。** MCI に位置を聞いて
        （推定ではない実測値）、その場所のサンプルを取る。だから
        **見えている絵と聞こえている音が必ず一致する**。

        測るのは実測 2.57ms（N=2048）なので、ワーカーへ回さずここで済ませる。
        スレッドとキューを 1 本増やすほうが、この規模では割に合わない。
        """
        self._analyzer_after_id = None
        if self._analyzer_window is None or not self._playing:
            return
        self._schedule_analyzer()

        now = time.monotonic()
        elapsed = min(0.5, now - self._analyzer_at) if self._analyzer_at else 0.05
        self._analyzer_at = now

        values = None
        if not self._paused and self._analyzer_reader.is_open:
            size = int(self.prefs.get("analyzer_fft_size", analyzer.DEFAULT_FFT_SIZE))
            bands = int(self.prefs.get("analyzer_bands", analyzer.DEFAULT_BANDS))
            # 窓の中の位置（ファイルの先頭からの秒数）。速さを変えていれば
            # ファイルのほうが縮んでいるので、倍率で割って合わせる。
            offset = (self._cursor_time - self._play_origin) / max(1e-6, self._time_scale())
            samples = self._analyzer_reader.read_at(offset, size)
            if samples is not None:
                try:
                    values = analyzer.levels(
                        samples, self._analyzer_reader.rate, bands
                    )
                except (ValueError, ZeroDivisionError):  # pragma: no cover
                    values = None

        self._apply_analyzer_decay(values, elapsed)
        self._draw_analyzer()

    def _apply_analyzer_decay(self, values, elapsed: float) -> None:
        """**上がるのは即座、下がるのはゆっくり。** メーターの定石。

        両方即座にすると、速い曲で棒がちらついて何も読み取れない。
        測れなかったフレーム（一時停止・窓の切り替わり）は、値が無いだけなので
        落とすだけにする — 0 に落とすと「音が消えた」という嘘の絵になる。
        """
        floor = analyzer.FLOOR_DB
        if values is not None and len(values) != len(self._analyzer_levels):
            self._analyzer_levels = list(values)
            self._analyzer_peaks = list(values)
            return
        if not self._analyzer_levels:
            return
        fall = ANALYZER_FALL_DB_PER_SECOND * elapsed
        peak_fall = ANALYZER_PEAK_FALL_DB_PER_SECOND * elapsed
        for index in range(len(self._analyzer_levels)):
            target = values[index] if values is not None else floor
            current = self._analyzer_levels[index]
            self._analyzer_levels[index] = (
                target if target >= current else max(target, current - fall)
            )
            peak = self._analyzer_peaks[index]
            self._analyzer_peaks[index] = (
                self._analyzer_levels[index]
                if self._analyzer_levels[index] >= peak
                else max(floor, peak - peak_fall)
            )

    def _draw_analyzer(self) -> None:
        """値を窓へ渡すだけ。**描き方は窓が持つ**（`ui/analyzer_window.py`）。"""
        if self._analyzer_window is None:
            return
        try:
            self._analyzer_window.update_levels(
                self._analyzer_levels, self._analyzer_peaks
            )
        except tk.TclError:  # pragma: no cover - 閉じられた直後
            self._on_analyzer_closed()

    def _scrub_to(self, seconds: float) -> None:
        """再生バーを掴んで動かしている最中に、その場所の音を出す。

        **窓の外へは出ない。** 窓（30 秒）の外へ動かすと切り出しからやり直しに
        なり、0.2 秒ごとに ffmpeg を叩きながらドラッグすることになる。外へ出た
        ぶんは離したときに `_seek_to` がまとめて面倒を見るので、
        ここでは黙って何もしない。

        **間引く。** マウスを動かすと 1 秒に数十回この関数へ来る。そのたびに
        装置へシークを投げると、シークのやり直しばかりで音が前に進まない。
        """
        if not self._playing or self._paused:
            return
        if not self.prefs.get("editor_scrub", True):
            return
        inside = (
            self._play_limit is not None
            and self._play_origin <= seconds < self._play_limit
        )
        if not inside or not self._player.is_open:
            return
        now = time.monotonic()
        if now - self._last_scrub_at < self.prefs.get("scrub_interval_ms", 100) / 1000.0:
            return
        self._last_scrub_at = now
        try:
            self._player.play(int((seconds - self._play_origin) * 1000))
        except player.PlayerError:  # pragma: no cover - 装置が落ちた場合
            pass

    def _follow_playhead(self) -> None:
        """再生バーが画面の右端まで来たら、表示のほうを送る。

        ズームして細かく詰めているときに、バーだけ画面の外へ出ていくと
        「今どこを聴いているか」が分からなくなる。

        **掴んでいる最中は動かさない。** 表示が動くと掴んでいるバーが手に
        付いてこなくなり、追いかけっこになる。
        """
        if self._scrubbing or self._drag is not None:
            return
        if not self.prefs.get("editor_follow_cursor", True):
            return
        span = self._view_span()
        if span >= self.duration - 1e-6:
            return  # 全体が見えているなら送る先がない
        # 右の 1 割に入ったら送る。端に着いてから送ると毎フレーム動くことになる。
        if self.view_start <= self._cursor_time < self.view_end - span * 0.1:
            return
        start = max(0.0, min(self._cursor_time - span * 0.1, self.duration - span))
        if abs(start - self.view_start) < 1e-6:
            return
        self.view_start = start
        self.view_end = start + span
        self._schedule_render()

    def _play_loop_seam(self) -> None:
        """曲の終わり → 曲の頭 を繋いで鳴らす（ループの繋ぎ目の確認）。

        **カーソルは動かさない。** 鳴っているのは離れた 2 区間を繋いだものなので、
        1 本の時間軸の上を進むカーソルでは嘘になる。
        """
        if not HAS_WINSOUND:
            messagebox.showinfo(
                "再生できません",
                "この環境では音を鳴らせません（Windows 以外）。",
                parent=self,
            )
            return
        self._stop_playback()

        target = paths.editor_temp_dir() / f"{self.addon.slug}_{self.song.slug}_seam.wav"
        self.playback_note.configure(text="繋ぎ目を作っています…")
        queue_ = self._queue
        source = self.source
        start, end = self.start, self.end
        fade_in, fade_out = self.fade_in, self.fade_out
        chain = self._playback_filter_chain()

        def worker() -> None:
            try:
                waveform.extract_loop_seam_wav(
                    source, target, start, end, fade_in, fade_out, filter_chain=chain
                )
            except (waveform.WaveformError, audio.AudioError, OSError) as err:
                queue_.put(("play_error", str(err)))
                return
            queue_.put(("seam", target))

        threading.Thread(target=worker, daemon=True).start()

    def _find_loop_seam(self) -> None:
        """ループの終了位置を総当たりで探し、候補を選ばせる。

        耳で探すと 1 回の確認に数秒 × 数十回かかる。**曲の頭と一番よく似た
        場所**を機械に当てさせたほうが速く、しかも当てられる（loopfinder の
        実測: 1.70 秒ずれた入力から正解に一致度 100% で到達）。

        数秒かかるので裏で回す。押した本人が固まったと思わないよう、
        探している間は注記を出しておく。
        """
        if self._seam_searching:
            return
        if not self.song.loop:
            if not messagebox.askyesno(
                "ループしない曲です",
                "この曲はループしない設定です。\n"
                "それでも繋ぎ目を探しますか？（ループを ON にすると使えます）",
                parent=self,
            ):
                return

        self._seam_searching = True
        self.playback_note.configure(text="繋ぎ目を探しています（数秒かかります）…")
        queue_ = self._queue
        source = self.source
        start, end = self.start, self.end

        def worker() -> None:
            try:
                found = loopfinder.find_loop_end(source, start, end)
            except (waveform.WaveformError, audio.AudioError, OSError) as err:
                queue_.put(("seam_search_error", str(err)))
                return
            queue_.put(("seam_search", found))

        threading.Thread(target=worker, daemon=True).start()

    def _on_seam_found(self, candidates: list) -> None:
        self._seam_searching = False
        self.playback_note.configure(text="")

        threshold = loopfinder.good_score()
        good = [item for item in candidates if item.score >= threshold]
        if not good:
            # **見つからなかったことを隠さない。** 一致度の低い候補を出すと、
            # 「機械が選んだのだから正しい」と思わせてしまう（8-2）。
            best = candidates[0] if candidates else None
            detail = (
                f"\n\n一番近かったのは {loopfinder.describe(best)} でしたが、"
                f"{threshold * 100:.0f}% に届きません。"
                if best
                else ""
            )
            messagebox.showinfo(
                "繋ぎ目が見つかりません",
                "曲の頭とよく似た場所が、今の終了位置の近くにありませんでした。"
                + detail
                + "\n\n終了位置を曲の区切りの近くまで手で動かしてから、"
                "もう一度試してください。",
                parent=self,
            )
            return

        best = good[0]
        others = "\n".join(f"・{loopfinder.describe(item)}" for item in good[1:4])
        message = (
            f"一番よく繋がるのは\n\n  {loopfinder.describe(best)}\n\n"
            "ここへ終了位置を動かしますか？\n"
            "（動かしたあと「↻ 繋ぎ目を試聴」で耳でも確かめられます）"
        )
        if others:
            message += f"\n\nほかの候補:\n{others}"
        if not messagebox.askyesno("繋ぎ目が見つかりました", message, parent=self):
            return

        self._push_undo()
        self.end = self._clamp(best.end)
        self._clamp_fades()
        self._sync_entries()
        self._schedule_render()
        self._schedule_spectrum()
        self._redraw()
        self.playback_note.configure(
            text=f"終了位置を {best.end:.2f} 秒へ動かしました（一致度 {best.percent}%）"
        )

    def _start_seam_playback(
        self, path: Path, note: str = "", seconds: float = 0.0
    ) -> None:
        """繋ぎ目の WAV を鳴らす。ループの繋ぎ目とイントロの繋ぎ目で共用する。

        `note` と `seconds` を渡さなければループの繋ぎ目（終わり → 頭）として
        自分で長さを測る。
        """
        try:
            self._player.open(path)
            self._player.play(0)
        except player.PlayerError as err:
            self.playback_note.configure(text=f"再生できません: {err}")
            return
        if not note:
            (_tail_start, tail_len), (_head_start, head_len) = waveform.loop_seam_segments(
                self.start, self.end
            )
            note = f"繋ぎ目を試聴中（終わり {tail_len:.1f} 秒 → 頭 {head_len:.1f} 秒）"
            seconds = tail_len + head_len
        self.playback_note.configure(text=note)
        # 鳴り終わったら表示を戻す。カーソルは動かさないので after 1 本で足りる。
        self._cursor_after_id = self.after(
            int(seconds * 1000) + 200, self._on_seam_finished
        )

    def _on_seam_finished(self) -> None:
        self._cursor_after_id = None
        if self.playback_note.winfo_exists():
            self.playback_note.configure(text="")

    def _stop_playback(self) -> None:
        for attribute in (
            "_cursor_after_id", "_window_after_id", "_eq_restart_after_id",
            "_analyzer_after_id",
        ):
            self._cancel_after(attribute)
        self._analyzer_reader.close()
        self._play_path = None
        # 棒は残さず消す。止めたのに何か出ていると、鳴っているように見える。
        self._analyzer_levels = []
        self._analyzer_peaks = []
        if self._analyzer_window is not None:
            try:
                self._analyzer_window.set_note("再生すると出ます")
                self._analyzer_window.update_levels([], [])
            except tk.TclError:  # pragma: no cover - 閉じられた直後
                self._analyzer_window = None
        self._play_started_at = None
        self._play_limit = None
        self._playing = False
        self._paused = False
        self._prefetched = None
        # 途中で用意し終わった窓を鳴らさないよう、世代を進めておく。
        self._play_generation += 1
        self._player.stop()
        # **閉じるところまでやる。** 開いたままだと再生用 WAV を掴み続け、
        # 次に同じ名前で書き出せなくなる。
        self._player.close()
        if self.playback_note.winfo_exists():
            self.playback_note.configure(text="")

    # --- 無音の検出 ---------------------------------------------------------

    def _detect_silence(self) -> None:
        """先頭と末尾の無音を候補として**入れるだけ**。勝手には適用しない。

        自動で確定させると「なぜそこが消えたのか」が分からなくなるので、
        ハンドルを動かして見せるところまでにとどめる。
        """
        try:
            noise = float(self.noise_var.get())
            min_seconds = float(self.min_silence_var.get())
        except ValueError:
            messagebox.showerror("入力エラー", "しきい値と最短時間は数値で入力してください。", parent=self)
            return

        self.detect_note.configure(text="調べています…")
        queue_ = self._queue
        source = self.source
        duration = self.duration

        def worker() -> None:
            try:
                begin, finish = audio.suggest_trim_range(source, duration, noise, min_seconds)
            except (audio.AudioError, OSError) as err:
                queue_.put(("detect_error", str(err)))
                return
            queue_.put(("detect", (begin, finish)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_detected(self, begin: float, finish: float) -> None:
        if abs(begin - 0.0) < 0.01 and abs(finish - self.duration) < 0.01:
            self.detect_note.configure(text="前後に無音は見つかりませんでした")
            return
        self.start = self._clamp(begin)
        self.end = self._clamp(finish)
        self._clamp_fades()
        self._sync_entries()
        self._redraw()
        self.detect_note.configure(
            text=f"候補を入れました（{format_time(begin)} 〜 {format_time(finish)}）"
        )

    # --- 保存 ---------------------------------------------------------------

    def _clear_edits(self) -> None:
        """区間・フェード・カット・イコライザ・イントロをまとめて元に戻す。

        タブが分かれていても「編集を解除」は 1 つ。片方だけ残ると
        「解除したのに音が違う」になる（エフェクトも一緒に外す）。

        **イントロも外す。** 残すと、区間を戻したのに .ogg が 2 本のままで、
        「解除したのに鳴り方が違う」になる（Ctrl+Z で戻せる）。
        """
        self._push_undo()
        self.start = 0.0
        self.end = self.duration
        self.fade_in = 0.0
        self.fade_out = 0.0
        self.intro_end = None
        self.cuts = []
        self.selection = None
        self.eq = equalizer.Equalizer()
        self.fx = effects_module.Effects()
        self._sync_entries()
        self._update_selection_label()
        self._pull_eq_into_widgets()
        self._pull_effects_into_widgets()
        self._redraw()

    def _save(self, close: bool = True) -> bool:
        self._apply_entries()
        # 末尾ぴったりなら「最後まで」として保存する（元ファイルを差し替えたときに
        # 素直に付いてくるように）。畳む判断そのものは DB 側にも入れてある。
        end = None if self.end >= self.duration - 0.01 else self.end
        # **エフェクトを先に保存する。** `set_song_edit` はフェードの長さを
        # 「速さを掛けたあとの長さ」と突き合わせるので、先に区間を保存すると
        # 1 つ前の速さで検査されることになる。
        self.db.set_song_equalizer(self.song.id, self.eq)
        self.db.set_song_effects(self.song.id, self.fx)
        try:
            self.db.set_song_edit(
                self.song.id,
                edit_start=self.start,
                edit_end=end,
                fade_in=self.fade_in,
                fade_out=self.fade_out,
                volume=float(self.volume_var.get()),
                cuts=self.cuts,
            )
        except ValueError as err:
            messagebox.showerror("保存できません", str(err), parent=self)
            return False
        # **イントロは区間を保存したあとに。** `db.set_song_intro` は DB の
        # `edit_start` / `edit_end` と突き合わせるので、先に入れると 1 つ前の
        # 区間で検査されて、いま画面で見えている位置が弾かれる。
        try:
            self.db.set_song_intro(self.song.id, self.intro_end)
        except ValueError as err:
            messagebox.showerror("保存できません", str(err), parent=self)
            return False
        self.saved = True
        if close:
            self.destroy()
        return True

    def _cancel(self) -> None:
        self.destroy()

    # --- 曲の移動 -----------------------------------------------------------

    def _sibling_songs(self) -> list:
        """カタログ全体の曲を並び順に。カテゴリを跨いで隣へ行けるようにする。"""
        return [song for category in self.addon.categories for song in category.songs]

    def _neighbour(self, delta: int):
        songs = self._sibling_songs()
        index = next(
            (i for i, song in enumerate(songs) if song.id == self.song.id), None
        )
        if index is None:
            return None
        target = index + delta
        return songs[target] if 0 <= target < len(songs) else None

    def _update_navigation(self) -> None:
        for button, delta in ((self.prev_button, -1), (self.next_button, 1)):
            state = "!disabled" if self._neighbour(delta) else "disabled"
            button.state([state])
        self._reload_song_list()

    def _song_label(self, song, category_name: str) -> str:
        """一覧に出す 1 行。**編集してあるかが分かるようにする。**

        どれを触ったか覚えていられないので、印が無いと同じ曲を二度開くことになる。
        """
        mark = " ●" if song.has_any_edit() else ""
        return f"{category_name} / {song.display_name}{mark}"

    def _reload_song_list(self) -> None:
        """曲を選ぶ一覧を作り直す。並びはカタログと同じ。"""
        if not hasattr(self, "song_combo"):
            return
        labels = []
        self._song_ids = []
        current = ""
        for category in self.addon.categories:
            for song in category.songs:
                label = self._song_label(song, category.name)
                # 同じ名前が並ぶと選べないので、後ろに番号を足して必ず一意にする。
                if label in labels:
                    label = f"{label} ({len(labels) + 1})"
                labels.append(label)
                self._song_ids.append(song.id)
                if song.id == self.song.id:
                    current = label
        self.song_combo.configure(values=labels)
        self.song_choice_var.set(current)

    def _on_song_selected(self) -> None:
        """一覧から選ばれた曲へ移る（**移る前に保存する**）。

        「次の曲へ」と同じ扱いにしてある。ここだけ保存しないでおくと、
        選び直した拍子に編集が消える。
        """
        try:
            index = list(self.song_combo.cget("values")).index(self.song_choice_var.get())
        except ValueError:  # pragma: no cover - 一覧の作り直しと競合した場合
            return
        target_id = self._song_ids[index]
        if target_id == self.song.id:
            return
        if not self._save(close=False):
            # 保存できなければ移らない。選択も戻す（移った気にさせない）。
            self._reload_song_list()
            return
        self.navigate_to = target_id
        self.destroy()

    def _navigate(self, delta: int) -> None:
        """保存して隣の曲へ。55 曲を詰めるのに 55 回開き直すのは無理がある。"""
        target = self._neighbour(delta)
        if target is None:
            return
        if not self._save(close=False):
            return
        self.navigate_to = target.id
        self.destroy()

    # --- コピーと貼り付け ---------------------------------------------------

    def _copy_settings(self) -> None:
        """この曲の音づくりを控える。**アプリを閉じても残る**（`settings.json`）。

        **区間とカットも一緒に控える。** 別の曲へ貼るときは使わないが、
        「同じ元ファイルから作った曲」へ貼るときは、そこが一番写したい部分になる
        （貼るときに訊く）。
        """
        self._apply_entries()
        payload = {
            "song": self.song.display_name,
            "source": str(self.song.source_file_path),
            "eq": self.eq.to_json(),
            "fx": self.fx.to_json(),
            "fade_in": float(self.fade_in),
            "fade_out": float(self.fade_out),
            "volume": float(self.volume_var.get()),
            "start": float(self.start),
            "end": float(self.end),
            "cuts": [[float(a), float(b)] for a, b in self.cuts],
        }
        settings_module.update(edit_clipboard=payload)
        self._refresh_paste_button()
        self.copy_note.configure(
            text=f"「{self.song.display_name}」の音づくりをコピーしました（別の曲を開いても貼り付けられます）"
        )

    def _clipboard(self) -> dict:
        raw = settings_module.load().get("edit_clipboard")
        return raw if isinstance(raw, dict) and raw.get("song") else {}

    def _refresh_paste_button(self) -> None:
        if not hasattr(self, "paste_button"):
            return
        clip = self._clipboard()
        self.paste_button.state(["!disabled" if clip else "disabled"])
        if clip:
            self.paste_button.configure(text=f"「{clip['song']}」を貼り付け")

    def _paste_settings(self) -> None:
        """控えた音づくりをこの曲へ写す。

        **区間とカットは既定で写さない。** 別の曲に貼ると、まったく違う場所が
        切られる（同じ長さの曲でも位置は揃わない）。**元ファイルが同じときだけ**
        訊いてから写す — そこが一番写したい場合だからである。
        """
        clip = self._clipboard()
        if not clip:
            return
        self._push_undo()

        self.eq = equalizer.Equalizer.from_json(clip.get("eq"))
        self.fx = effects_module.Effects.from_json(clip.get("fx"))
        self.volume_var.set(float(clip.get("volume", self.volume_var.get())))

        same_source = str(clip.get("source") or "") == str(self.song.source_file_path)
        copied_span = False
        if same_source and (clip.get("cuts") or float(clip.get("start", 0.0)) > 0):
            copied_span = messagebox.askyesno(
                "区間も貼り付けますか？",
                "元ファイルが同じ曲です。\n"
                "区間（開始・終了）とカットも貼り付けますか？\n\n"
                "「いいえ」なら、音づくり（EQ・エフェクト・フェード・音量）だけを貼り付けます。",
                parent=self,
            )
        if copied_span:
            self.start = self._clamp(float(clip.get("start", 0.0)))
            self.end = self._clamp(float(clip.get("end", self.duration)))
            if self.end <= self.start:
                self.end = self.duration
            self.cuts = [
                (float(a), float(b))
                for a, b in clip.get("cuts", ())
                if self.start <= float(a) < float(b) <= self.end
            ]

        # **フェードは貼り先の長さに収める。** はみ出したまま保存すると弾かれる。
        length = max(0.0, self.end - self.start) * self.fx.duration_scale()
        self.fade_in = min(float(clip.get("fade_in", 0.0)), length)
        self.fade_out = min(float(clip.get("fade_out", 0.0)), max(0.0, length - self.fade_in))

        self.selection = None
        self._sync_entries()
        self._update_volume_label()
        self._update_selection_label()
        self._pull_eq_into_widgets()
        self._pull_effects_into_widgets()
        self._refresh_eq_inactive_note()
        self._redraw()
        self._schedule_spectrum()
        self._schedule_eq_restart()
        what = "音づくりと区間" if copied_span else "音づくり"
        self.copy_note.configure(text=f"「{clip['song']}」の{what}を貼り付けました")

    def _duplicate_song(self) -> None:
        """この曲を複製して、複製したほうを開く。

        **先に保存する。** 複製は DB の今の値を写すので、保存していない編集は
        複製に乗らない。「複製したのに中身が違う」は説明が付かない。
        """
        if not self._save(close=False):
            return
        name = simpledialog.askstring(
            "曲を複製",
            "複製したあとの曲名を入力してください。",
            initialvalue=f"{self.song.display_name} のコピー",
            parent=self,
        )
        if not name:
            return
        try:
            created = self.db.duplicate_song(self.song.id, name)
        except (ValueError, LimitError) as err:
            # カテゴリの曲数の上限（FR-7）に当たることがある。
            messagebox.showerror("複製できません", str(err), parent=self)
            return
        self.saved = True
        self.navigate_to = created.id
        self.destroy()

    # --- 書き出し -----------------------------------------------------------

    def _export_song(self) -> None:
        """編集した音を、指定した場所へ 1 本のファイルとして書き出す。

        **パックに入るのと同じ経路で作る**（`audio.export_audio` は
        `convert_to_ogg` と同じ `_encode` を通る）。区間・カット・フェード・
        EQ・エフェクト・モノラル化・ラウドネス正規化・音量まで、生成と同じ順で
        掛かる。.ogg で出せば**パックの中身と同じ音**になる。

        **保存していない編集も書き出す。** 画面に見えているものが出るのが
        自然で、そのために一度保存させるのは筋が悪い（保存したくないから
        書き出して確かめたい、ということもある）。
        """
        self._apply_entries()
        state = settings_module.load()
        suffix = str(state.get("export_format") or ".ogg").lower()
        if suffix not in audio.EXPORT_FORMATS:
            suffix = ".ogg"
        # 既定のファイル名は曲名から。使えない文字だけ落とす。
        stem = "".join(
            character
            for character in self.song.display_name
            if character not in '\\/:*?"<>|'
        ).strip() or self.song.slug

        target = filedialog.asksaveasfilename(
            parent=self,
            title="編集した音を書き出す",
            initialdir=state.get("export_dir") or state.get("output_dir") or "",
            initialfile=f"{stem}{suffix}",
            defaultextension=suffix,
            filetypes=[
                (label, f"*{extension}")
                for extension, (_args, label) in audio.EXPORT_FORMATS.items()
            ],
        )
        if not target:
            return
        path = Path(target)
        if path.suffix.lower() not in audio.EXPORT_FORMATS:
            messagebox.showerror(
                "書き出せません",
                "拡張子は " + " / ".join(sorted(audio.EXPORT_FORMATS)) + " のどれかにしてください。",
                parent=self,
            )
            return
        settings_module.update(export_dir=str(path.parent), export_format=path.suffix.lower())

        options = replace(
            builder.song_audio_options(self.addon, self.song),
            equalizer=self.eq,
            effects=self.fx,
            volume=float(self.volume_var.get()),
            start=float(self.start),
            end=None if self.end >= self.duration - 0.01 else float(self.end),
            fade_in=float(self.fade_in),
            fade_out=float(self.fade_out),
            cuts=tuple(self.cuts),
            # 区間を自分で決めてあるので、全体の無音カットは掛けない
            # （`builder.song_audio_options` と同じ考え方）。
            trim_silence=False,
        )
        source = self.source
        queue_ = self._queue
        self.copy_note.configure(text=f"書き出しています… {path.name}")

        def worker() -> None:
            try:
                audio.export_audio(source, path, options)
            except (audio.AudioError, OSError) as err:
                queue_.put(("export_error", str(err)))
                return
            queue_.put(("export", path))

        threading.Thread(target=worker, daemon=True).start()

    def _on_exported(self, path: Path) -> None:
        try:
            size_mb = path.stat().st_size / (1024 * 1024)
        except OSError:  # pragma: no cover - 直後に消された場合
            size_mb = 0.0
        self.copy_note.configure(text=f"書き出しました: {path}（{size_mb:.1f} MB）")

    # --- 元に戻す -----------------------------------------------------------

    def _snapshot(self) -> dict:
        return {
            "start": self.start,
            "end": self.end,
            "fade_in": self.fade_in,
            "fade_out": self.fade_out,
            "cuts": list(self.cuts),
            "eq": self.eq,
            "fx": self.fx,
            "volume": float(self.volume_var.get()),
            "intro_end": self.intro_end,
        }

    def _push_undo(self) -> None:
        """変更する**前**に呼ぶ。深すぎても使わないので上限を切る。"""
        self._undo_stack.append(self._snapshot())
        del self._undo_stack[:-self._undo_limit]

    def _undo(self, _event=None):
        if not self._undo_stack:
            return "break"
        state = self._undo_stack.pop()
        self.start = state["start"]
        self.end = state["end"]
        self.fade_in = state["fade_in"]
        self.fade_out = state["fade_out"]
        self.cuts = list(state["cuts"])
        self.eq = state["eq"]
        # 古い履歴（エフェクトやイントロを入れる前に積んだもの）でも落ちないようにする。
        self.fx = state.get("fx", self.fx)
        self.intro_end = state.get("intro_end", self.intro_end)
        self.selection = None
        self.volume_var.set(state["volume"])
        self._update_volume_label()
        self._sync_entries()
        self._update_selection_label()
        self._pull_eq_into_widgets()
        self._pull_effects_into_widgets()
        self._redraw()
        return "break"

    # --- キューの処理 -------------------------------------------------------

    def _poll_queue(self) -> None:
        """ワーカーからの結果を受け取る。**60ms ごとに必ず次を予約する。**

        予約を `finally` に置いてあるのは、途中で 1 つ例外が出ただけで
        **以後この画面の更新が全部止まる**のを防ぐため。波形もグラフも再生も
        すべてこの 1 本のループに乗っているので、ここが止まると
        「操作しても何も変わらない画面」になり、しかも Tk は例外を握るので
        画面には何も出ない。原因は注記に出して、ループは続ける（8-2）。
        """
        try:
            self._drain_queue()
        except Exception as err:  # noqa: BLE001 - 止めないことが目的
            self.playback_note.configure(text=f"内部エラー: {err}")
        finally:
            self._later("_poll_after_id", 60, self._poll_queue)

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "render":
                    self._on_rendered(*payload)
                elif kind == "render_error":
                    generation, message = payload
                    if generation == self._render_generation:
                        self.playback_note.configure(text=f"波形を描けません: {message}")
                elif kind == "play":
                    self._on_window_ready(*payload)
                elif kind == "seam":
                    self._start_seam_playback(payload)
                elif kind == "intro_seam":
                    self._start_intro_seam_playback(payload)
                elif kind == "seam_search":
                    self._on_seam_found(payload)
                elif kind == "seam_search_error":
                    self._seam_searching = False
                    self.playback_note.configure(text="")
                    messagebox.showinfo("探せません", payload, parent=self)
                elif kind == "play_error":
                    self.playback_note.configure(text=f"再生できません: {payload}")
                elif kind == "detect":
                    self._on_detected(*payload)
                elif kind == "detect_error":
                    self.detect_note.configure(text=f"検出できません: {payload}")
                elif kind == "export":
                    self._on_exported(payload)
                elif kind == "export_error":
                    self.copy_note.configure(text=f"書き出せません: {payload}")
                    messagebox.showerror("書き出せません", payload, parent=self)
                elif kind == "spectrum":
                    self._on_spectrum_rendered(*payload)
                elif kind == "spectrum_error":
                    generation, message = payload
                    if generation == self._spectrum_generation:
                        self.spectrum_note.configure(text=f"分布を描けません: {message}")
        except queue.Empty:
            pass

    def destroy(self) -> None:
        """予約を全部畳んでから壊す。

        **畳む前に「閉じている」印を立てるのが肝。** ウィジェットを壊すと
        キャンバスに `<Configure>` が飛び、そこから描き直しが**新しく予約される**。
        取り消したあとに増えるので、`after_cancel` を並べるだけでは追いつかない。
        残った予約は画面が消えたあとに発火し、Tcl が
        `invalid command name "..._request_render"` を投げる。

        これを放置すると、**Tk を作れなくなることがある**（実測: エディタを
        60 回開き閉じすると途中で `init.tcl` を読めなくなる。素の Tk だけなら
        60 回とも作れる）。テストが時々 1 件スキップされていたのはこれ。
        """
        # **二重起動よけの参照を手放す。**
        #
        # `edit_waveform` は「既に開いていれば前に出すだけ」にするため、開いている
        # エディタをモジュール変数に覚えている。その経路で早く返ったときは
        # `finally` を通らないので、**閉じたあとも参照が残り続ける**。
        # エディタは Tk の Variable を 23 個ぶら下げているので、これが残ると
        # ffmpeg を回しているワーカースレッドで GC が走ったときに、そこで
        # `Variable.__del__` が動いて騒がしくなる（テストでは 3 回に 1 回
        # プロセスごと落ちていた。詳しくは tests/test_ui_smoke.py の `_close_tk`）。
        global _OPEN_EDITOR
        if _OPEN_EDITOR is self:
            _OPEN_EDITOR = None

        self._closing = True
        # **壊す前に窓の姿を控える。** 壊れたあとでは geometry を訊けない。
        self._remember_window_state()
        self._stop_playback()
        for attribute in (
            "_poll_after_id",
            "_render_after_id",
            "_spectrum_after_id",
            "_cursor_after_id",
            "_window_after_id",
            "_eq_restart_after_id",
            "_analyzer_after_id",
            "_sash_after_id",
        ):
            self._cancel_after(attribute)
        self._analyzer_reader.close()
        # 歌詞の窓も畳む。**残すと、親の消えた窓が一人で立っている**ことになり、
        # そこで保存しても誰も印（歌詞…●）を直せない。
        if self._lyrics_dialog is not None:
            dialog, self._lyrics_dialog = self._lyrics_dialog, None
            try:
                # **打ちかけを捨てない。** 歌詞は中身を弾かない設計なので
                # （`db.set_song_lyrics`）、そのまま置いて帰れる。
                if dialog.winfo_exists() and dialog.current_text() != dialog._saved_text:
                    dialog._save()
                dialog.destroy()
            except tk.TclError:  # pragma: no cover
                pass
        # 別窓は親と一緒に壊れるが、**閉じた印を書かせない**（次に開いたときも
        # 出したいので、`analyzer_open` はそのまま残す）。
        if self._analyzer_window is not None:
            window, self._analyzer_window = self._analyzer_window, None
            try:
                window.destroy()
            except tk.TclError:  # pragma: no cover
                pass
        self._player.close()
        super().destroy()


class _Tooltip:
    """ボタンに説明を出す。プリセットは名前だけだと何をするか分からない。"""

    def __init__(self, widget, text: str):
        self.widget = widget
        self.text = text
        self.window = None
        widget.bind("<Enter>", self._show)
        widget.bind("<Leave>", self._hide)

    def _show(self, _event=None) -> None:
        if self.window is not None:
            return
        try:
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.window = tk.Toplevel(self.widget)
            self.window.wm_overrideredirect(True)
            self.window.wm_geometry(f"+{x}+{y}")
            tk.Label(
                self.window,
                text=self.text,
                background="#fffbe6",
                relief="solid",
                borderwidth=1,
                padx=6,
                pady=3,
                justify="left",
            ).pack()
        except tk.TclError:  # pragma: no cover - 表示できない環境
            self.window = None

    def _hide(self, _event=None) -> None:
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None


def _ask_band(master, band):
    """パラメトリックの 1 バンドを入力させる。キャンセルなら None。"""
    dialog = tk.Toplevel(master)
    dialog.title("バンドの設定")
    dialog.resizable(False, False)
    dialog.transient(master)
    dialog.grab_set()

    frame = ttk.Frame(dialog, padding=16)
    frame.grid()
    result = {"band": None}

    variables = {}
    for row, (key, label, value, hint) in enumerate(
        (
            ("frequency", "周波数 (Hz)", f"{band.frequency:.0f}", "20〜20000"),
            ("gain", "ゲイン (dB)", f"{band.gain:.1f}", f"±{equalizer.GAIN_LIMIT:.0f}"),
            ("q", "Q（狭さ）", f"{band.q:.2f}", "0.1〜10。大きいほど狭い"),
        )
    ):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=(0 if row == 0 else 6, 0))
        variable = tk.StringVar(value=value)
        variables[key] = variable
        ttk.Entry(frame, textvariable=variable, width=12).grid(
            row=row, column=1, sticky="w", padx=(8, 0), pady=(0 if row == 0 else 6, 0)
        )
        ttk.Label(frame, text=hint, foreground="#666").grid(
            row=row, column=2, sticky="w", padx=(8, 0), pady=(0 if row == 0 else 6, 0)
        )

    def accept() -> None:
        try:
            candidate = equalizer.Band(
                frequency=float(variables["frequency"].get()),
                gain=float(variables["gain"].get()),
                q=float(variables["q"].get()),
            )
        except ValueError:
            messagebox.showerror("入力エラー", "数値で入力してください。", parent=dialog)
            return
        # 範囲外は弾かずに丸める。端の値を打ったときに保存できないと困る。
        result["band"] = candidate.normalized()
        dialog.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=3, column=0, columnspan=3, sticky="e", pady=(14, 0))
    ttk.Button(buttons, text="キャンセル", command=dialog.destroy).grid(row=0, column=0)
    ttk.Button(buttons, text="OK", command=accept).grid(row=0, column=1, padx=(8, 0))

    master.wait_window(dialog)
    return result["band"]


#: いま開いている音源エディタ。二重に開かせないために覚えておく。
_OPEN_EDITOR = None


def edit_waveform(master, db, addon: Addon, song: Song) -> bool:
    """音源エディタを開く。保存されたら True。

    「次の曲へ」で閉じた場合は、その曲で開き直して続ける。
    55 曲を詰めるのに 55 回開き直させないため。

    **二重に開かせない。** 他の窓を触れなくする `grab_set` を外した
    （最大化・最小化できるようにするため）ので、開いている間にもう一度
    「波形編集」を押せてしまう。2 つ開くと、片方で保存した内容を
    もう片方が古い値で上書きする。既に開いていればそれを前に出すだけにする。
    """
    global _OPEN_EDITOR

    if _OPEN_EDITOR is not None:
        try:
            if _OPEN_EDITOR.winfo_exists():
                _OPEN_EDITOR.deiconify()
                _OPEN_EDITOR.lift()
                _OPEN_EDITOR.focus_set()
                return False
        except tk.TclError:  # pragma: no cover - 既に壊れている場合
            pass
        _OPEN_EDITOR = None

    saved = False
    current = song
    try:
        while current is not None:
            editor = WaveformEditor(master, db, addon, current)
            _OPEN_EDITOR = editor
            master.wait_window(editor)
            saved = saved or editor.saved
            if editor.navigate_to is None:
                break
            # 隣の曲は、保存した内容を読み直してから開く。
            addon = db.load_addon(addon.id)
            try:
                current = db.get_song(editor.navigate_to)
            except KeyError:  # pragma: no cover - 途中で消された場合
                break
    finally:
        # 例外で抜けても必ず外す。残ると二度と開けなくなる。
        _OPEN_EDITOR = None
    return saved
