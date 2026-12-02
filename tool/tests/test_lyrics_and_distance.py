# -*- coding: utf-8 -*-
"""音源エディタに足した 3 つ（イントロの印・歌詞の打ち込み・離れて聞いた音）。

見るのは**画面が組み上がるか**と**値が正しく往復するか**まで。
LRC の解釈そのものは `test_intro_lyrics_data.py`（担当 A）が見ているので、
ここでは「画面が `lyrics.py` の言うことをそのまま出しているか」を確かめる。

ffmpeg は呼ばせない（`waveform.extract_wav` を差し替える）。
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

from helpers import ToolTestCase, close_tk

from bgm_tool import effects, lyrics as lyrics_module

try:
    import tkinter as tk
except ImportError:  # pragma: no cover - tkinter 無しの環境
    tk = None


class _FakeKey:
    """キーイベントの代わり。`state` のビット 0 が Shift。"""

    def __init__(self, state: int = 0, widget=None):
        self.state = state
        self.widget = widget


def _fake_extract(calls):
    """`waveform.extract_wav` の代わり。呼ばれた区間を控えて空のファイルを置く。"""

    def extract(source, destination, start=0.0, duration=None, **kwargs):
        calls.append((float(start), duration))
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        Path(destination).write_bytes(b"RIFF")
        return Path(destination)

    return extract


class _EditorCase(ToolTestCase):
    """音源エディタを 1 つ開く下ごしらえ。**検査はここに置かない**
    （置くと継いでいる先で何度も同じ検査が走る）。"""

    def setUp(self):
        super().setUp()
        if tk is None:
            self.skipTest("tkinter が利用できません")
        try:
            self.root = tk.Tk()
        except tk.TclError as err:  # pragma: no cover - 画面が無い環境
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        self.addCleanup(self._close_tk)

        from bgm_tool.ui import waveform_editor as module

        self.module = module
        patcher = mock.patch.object(
            module.WaveformEditor, "_request_render", lambda _self: None
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.addon = self.make_addon("イントロ")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def _close_tk(self) -> None:
        close_tk(self, "dialog", "editor", "root")

    def _open(self):
        self.editor = self.module.WaveformEditor(
            self.root,
            self.db,
            self.db.load_addon(self.addon.id),
            self.db.get_song(self.song.id),
        )
        self.root.update_idletasks()
        return self.editor


class EditorIntroTest(_EditorCase):
    """イントロの終わり（3 本目の印）。"""

    # --- 置く・外す ---------------------------------------------------------

    def test_置いていなければイントロ無し(self):
        editor = self._open()
        self.assertIsNone(editor.intro_end)
        self.assertEqual(editor.intro_var.get(), "")
        self.assertIn("イントロ無し", editor.intro_note.cget("text"))

    def test_再生バーの位置に置いて保存できる(self):
        editor = self._open()
        editor._cursor_time = 8.5
        editor._set_intro_here()
        self.assertAlmostEqual(editor.intro_end, 8.5)
        editor._save(close=False)
        self.assertAlmostEqual(self.db.get_song(self.song.id).intro_end, 8.5)
        self.assertTrue(self.db.get_song(self.song.id).has_intro())

    def test_外すとイントロ無しに戻る(self):
        self.db.set_song_intro(self.song.id, 8.5)
        editor = self._open()
        self.assertAlmostEqual(editor.intro_end, 8.5)
        editor._clear_intro()
        editor._save(close=False)
        self.assertIsNone(self.db.get_song(self.song.id).intro_end)

    def test_開始位置より手前は画面で断る(self):
        # 例外を素通しさせないのがここの肝（保存時に弾かれて初めて分かる、をやらない）。
        editor = self._open()
        editor.start = 10.0
        editor._sync_entries()
        self.assertFalse(editor._set_intro_end(5.0))
        self.assertIsNone(editor.intro_end)
        self.assertIn("開始位置", editor.intro_note.cget("text"))
        self.assertEqual(str(editor.intro_note.cget("foreground")), "#b91c1c")

    def test_終了位置より後ろは画面で断る(self):
        editor = self._open()
        editor.end = 40.0
        editor._sync_entries()
        self.assertFalse(editor._set_intro_end(50.0))
        self.assertIsNone(editor.intro_end)
        self.assertIn("終了位置", editor.intro_note.cget("text"))

    def test_数値欄から入れられる(self):
        editor = self._open()
        editor.intro_var.set("0:12.5")
        editor._apply_intro_entry()
        self.assertAlmostEqual(editor.intro_end, 12.5)
        # 空にすると外れる（「なし」を別の言葉で入れさせない）。
        editor.intro_var.set("")
        editor._apply_intro_entry()
        self.assertIsNone(editor.intro_end)

    def test_読めない値は画面で断る(self):
        editor = self._open()
        editor.intro_var.set("あとで")
        editor._apply_intro_entry()
        self.assertIsNone(editor.intro_end)
        self.assertEqual(str(editor.intro_note.cget("foreground")), "#b91c1c")

    # --- 区間と同じ流儀 -----------------------------------------------------

    def test_Tabはイントロを置いたときだけ挟む(self):
        editor = self._open()
        editor._set_active_handle("start")
        editor._on_tab(_FakeKey())
        self.assertEqual(editor._active_handle, "end")
        # 置いていなければ開始へ戻る（空振りの段を挟まない）。
        editor._on_tab(_FakeKey())
        self.assertEqual(editor._active_handle, "start")

        editor._set_intro_end(8.0)
        editor._set_active_handle("start")
        editor._on_tab(_FakeKey())
        editor._on_tab(_FakeKey())
        self.assertEqual(editor._active_handle, "intro")
        self.assertIn("イントロ", editor.handle_label.cget("text"))

    def test_矢印キーでイントロを動かせる(self):
        editor = self._open()
        editor._set_intro_end(8.0)
        editor._set_active_handle("intro")
        editor._nudge(1, _FakeKey(state=0))
        self.assertAlmostEqual(editor.intro_end, 8.1, places=3)
        editor._nudge(1, _FakeKey(state=1))  # Shift は細かい刻み
        self.assertAlmostEqual(editor.intro_end, 8.11, places=3)
        editor._nudge(-1, _FakeKey(state=0))
        self.assertAlmostEqual(editor.intro_end, 8.01, places=3)

    def test_イントロは区間の外へ出ない(self):
        editor = self._open()
        editor.start, editor.end = 5.0, 10.0
        editor._sync_entries()
        editor._set_intro_end(6.0)
        editor._set_active_handle("intro")
        for _ in range(200):
            editor._nudge(-1, _FakeKey(state=0))
        self.assertGreater(editor.intro_end, editor.start)
        for _ in range(400):
            editor._nudge(1, _FakeKey(state=0))
        self.assertLess(editor.intro_end, editor.end)

    def test_イントロの印も掴める(self):
        editor = self._open()
        editor.view_start, editor.view_end = 0.0, editor.duration
        editor._set_intro_end(30.0)
        width = 1000
        self.assertEqual(
            editor._grab_target(editor._time_to_x(30.0, width), width), "intro"
        )

    def test_区間を動かしても落とさずに詰める(self):
        # 行き過ぎて戻しただけでイントロが消えると、置き直させることになる。
        editor = self._open()
        editor._set_intro_end(8.0)
        editor.start = 20.0
        editor._sync_entries()
        self.assertIsNotNone(editor.intro_end)
        self.assertGreater(editor.intro_end, 20.0)

    def test_元に戻せる(self):
        editor = self._open()
        editor._set_intro_end(8.0)
        editor._undo()
        self.assertIsNone(editor.intro_end)
        self.assertEqual(editor.intro_var.get(), "")

    def test_編集を解除するとイントロも外れる(self):
        self.db.set_song_intro(self.song.id, 8.5)
        editor = self._open()
        editor._clear_edits()
        self.assertIsNone(editor.intro_end)
        editor._save(close=False)
        self.assertIsNone(self.db.get_song(self.song.id).intro_end)

    # --- 繋ぎ目の試聴 -------------------------------------------------------

    def test_イントロが無ければ繋ぎ目は試聴できない(self):
        editor = self._open()
        with mock.patch.object(self.module, "HAS_WINSOUND", True), mock.patch.object(
            self.module.messagebox, "showinfo"
        ) as told:
            editor._play_intro_seam()
        self.assertTrue(told.called)

    def test_繋ぎ目はイントロの終わりをまたいで切り出す(self):
        editor = self._open()
        editor._set_intro_end(20.0)
        calls = []
        with mock.patch.object(self.module, "HAS_WINSOUND", True), mock.patch.object(
            self.module.waveform, "extract_wav", _fake_extract(calls)
        ):
            editor._play_intro_seam()
            kind, payload = editor._queue.get(timeout=10)

        self.assertEqual(kind, "intro_seam")
        span = payload[1]
        self.assertAlmostEqual(span, self.module.INTRO_SEAM_SECONDS)
        # イントロの終わりの前後を同じだけ（ループの繋ぎ目と同じ考え方）。
        self.assertAlmostEqual(calls[0][0], 20.0 - span)
        self.assertAlmostEqual(calls[0][1], span * 2)

    def test_短い区間では繋ぎ目も短くなる(self):
        editor = self._open()
        editor.start, editor.end = 10.0, 12.0
        editor._sync_entries()
        editor._set_intro_end(11.0)
        calls = []
        with mock.patch.object(self.module, "HAS_WINSOUND", True), mock.patch.object(
            self.module.waveform, "extract_wav", _fake_extract(calls)
        ):
            editor._play_intro_seam()
            _kind, payload = editor._queue.get(timeout=10)
        # 前後で食い合わないよう、それぞれ 1 秒までに詰まる。
        self.assertAlmostEqual(payload[1], 1.0)


class EditorDistanceTest(_EditorCase):
    """「離れて聞いた音」（#7）。距離で変わるのは音量だけ。"""

    def test_既定は手元で減衰なし(self):
        editor = self._open()
        self.assertEqual(editor.distance_var.get(), "手元")
        self.assertAlmostEqual(editor._distance_gain(), 1.0)
        # 鍵が無駄に変わらないよう、減衰なしのときは 1 つも足さない。
        self.assertEqual(editor._distance_filters(), [])
        self.assertIn("減衰なし", editor.distance_note.cget("text"))

    def test_聞こえる範囲の既定は16ブロック(self):
        editor = self._open()
        self.assertAlmostEqual(editor._hear_range(), 16.0)

    def test_距離の半分で音量も半分(self):
        editor = self._open()
        editor.distance_var.set("8 ブロック")
        editor._on_distance_changed()
        self.assertAlmostEqual(editor._distance_gain(), 0.5)
        self.assertIn("volume=0.5000", editor._playback_filter_chain())

    def test_近似であることを画面に書く(self):
        # 実機の減衰そのままだと思われると、「ここで聞こえたのに実機で聞こえない」の
        # 原因を取り違える。
        editor = self._open()
        editor.distance_var.set("8 ブロック")
        editor._on_distance_changed()
        self.assertIn("近似", editor.distance_note.cget("text"))

    def test_範囲の外なら聞こえない(self):
        editor = self._open()
        editor.distance_var.set("32 ブロック")
        editor._on_distance_changed()
        self.assertAlmostEqual(editor._distance_gain(), 0.0)
        self.assertIn("聞こえません", editor.distance_note.cget("text"))

    def test_フィルタは掛けない(self):
        # Minecraft は距離で音がこもらない。落とすのは音量だけ。
        editor = self._open()
        editor.packed_sound_var.set(False)
        editor.distance_var.set("8 ブロック")
        editor._on_distance_changed()
        chain = editor._playback_filter_chain()
        for banned in ("lowpass", "highpass", "equalizer", "aecho"):
            self.assertNotIn(banned, chain)

    def test_聞こえる範囲を変えられる(self):
        editor = self._open()
        editor.distance_var.set("16 ブロック")
        editor.hear_range_var.set("64")
        editor._on_distance_changed()
        self.assertAlmostEqual(editor._distance_gain(), 0.75)

    def test_読めない範囲は既定に落とす(self):
        editor = self._open()
        editor.hear_range_var.set("とおく")
        self.assertAlmostEqual(editor._hear_range(), 16.0)


class EditorLyricPositionTest(_EditorCase):
    """打刻に使う時刻（**本体が鳴り始めてからの秒**）。"""

    def test_区間の開始からの秒になる(self):
        editor = self._open()
        editor.start = 10.0
        editor._sync_entries()
        editor._cursor_time = 25.0
        self.assertAlmostEqual(editor._lyric_position(), 15.0)

    def test_イントロがあればイントロの終わりから数える(self):
        # アドオンはイントロ中に歌詞を出さず、経過秒は本体から数える。
        editor = self._open()
        editor._set_intro_end(20.0)
        editor._cursor_time = 25.0
        self.assertAlmostEqual(editor._lyric_position(), 5.0)

    def test_本体より手前は打てない(self):
        editor = self._open()
        editor._set_intro_end(20.0)
        editor._cursor_time = 5.0
        self.assertIsNone(editor._lyric_position())

    def test_カットのぶんを引く(self):
        editor = self._open()
        editor.cuts = [(10.0, 15.0)]
        editor._cursor_time = 30.0
        self.assertAlmostEqual(editor._lyric_position(), 25.0)

    def test_速さを変えたぶんを掛ける(self):
        editor = self._open()
        editor.fx = effects.Effects(speed=2.0)
        editor._cursor_time = 30.0
        self.assertAlmostEqual(editor._lyric_position(), 15.0)

    def test_歌詞の画面を開ける(self):
        editor = self._open()
        editor._open_lyrics()
        self.dialog = editor._lyrics_dialog
        self.assertIsNotNone(self.dialog)
        # 二度押しても増えない（片方の保存がもう片方に消される）。
        editor._open_lyrics()
        self.assertIs(editor._lyrics_dialog, self.dialog)

    def test_歌詞が入っていればボタンで分かる(self):
        self.db.set_song_lyrics(self.song.id, "[00:01.00]うた")
        editor = self._open()
        self.assertIn("●", editor.lyrics_button.cget("text"))


class SongListMarksTest(_EditorCase):
    """一覧の「編集」列にイントロと歌詞の印が出るか。

    ここを出さないと、どの曲に入れたかは音源エディタを
    開くまで分からない（50 曲あれば覚えていられない）。
    """

    def _marks(self):
        from bgm_tool.ui.main import MainWindow

        self.window = MainWindow(self.root, self.db, self.db.load_addon(self.addon.id))
        self.root.update_idletasks()
        values = self.window.song_list.item(
            self.window.song_list.get_children()[0], "values"
        )
        return values[5]

    def _close_tk(self) -> None:
        close_tk(self, "window", "dialog", "editor", "root")

    def test_何も入っていなければ印は出ない(self):
        self.assertEqual(self._marks(), "")

    def test_イントロと歌詞の印が出る(self):
        self.db.set_song_intro(self.song.id, 8.5)
        self.db.set_song_lyrics(self.song.id, "[00:01.00]いち")
        marks = self._marks()
        self.assertIn("イ", marks)
        self.assertIn("詞", marks)


class LyricsDialogTest(ToolTestCase):
    """歌詞の打ち込み画面。LRC の解釈は `lyrics.py` に任せきる。"""

    def setUp(self):
        super().setUp()
        if tk is None:
            self.skipTest("tkinter が利用できません")
        try:
            self.root = tk.Tk()
        except tk.TclError as err:  # pragma: no cover - 画面が無い環境
            self.skipTest(f"Tk を作れませんでした: {err}")
        self.root.withdraw()
        self.addCleanup(self._close_tk)

        from bgm_tool.ui import lyrics_dialog as module

        self.module = module
        self.addon = self.make_addon("歌詞")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "歌もの", "song.mp3")
        self.position = 12.34

    def _close_tk(self) -> None:
        close_tk(self, "dialog", "root")

    def _open(self):
        self.saved_texts = []
        self.dialog = self.module.open_lyrics(
            self.root,
            self.db,
            self.db.get_song(self.song.id),
            position_provider=lambda: self.position,
            on_saved=self.saved_texts.append,
        )
        self.root.update_idletasks()
        return self.dialog

    def _warnings(self) -> str:
        return self.dialog.warnings.get("1.0", "end-1c")

    # --- 打刻 ---------------------------------------------------------------

    def test_今の再生位置を打刻できる(self):
        # これが無いと秒を手で数えることになる。
        dialog = self._open()
        dialog._stamp()
        self.assertEqual(dialog.current_text(), "[00:12.34]")
        # 書き出しと同じ形（`lyrics.format_lrc`）で組む。
        self.assertEqual(lyrics_module.parse_lrc(dialog.current_text())[0][0], 12.34)

    def test_カーソルの位置へ入る(self):
        dialog = self._open()
        dialog.text.insert("1.0", "うたのはじまり")
        dialog.text.mark_set("insert", "1.0")
        dialog._stamp()
        self.assertEqual(dialog.current_text(), "[00:12.34]うたのはじまり")

    def test_打てない位置なら断る(self):
        dialog = self._open()
        dialog.position_provider = lambda: None
        dialog._stamp()
        self.assertEqual(dialog.current_text(), "")
        self.assertIn("打てません", dialog.note.cget("text"))

    # --- 警告（常に出す） ---------------------------------------------------

    def test_実機で四角になる文字を名指しする(self):
        # ここを出さないと、気づけるのはワールドへ入ったあとになる。
        dialog = self._open()
        dialog._replace_text("[00:01.00]ここで→いく♪")
        text = self._warnings()
        self.assertIn("→", text)
        self.assertIn("♪", text)

    def test_問題が無ければそう言う(self):
        dialog = self._open()
        dialog._replace_text("[00:01.00]ふつうの歌詞です、「はい」。")
        self.assertIn("困るところはありません", self._warnings())

    def test_時刻の無い行を伝える(self):
        dialog = self._open()
        dialog._replace_text("うたいだし\n[00:02.00]にぎょうめ")
        self.assertIn("時刻がありません", self._warnings())

    def test_行数の上限を超えたら伝える(self):
        dialog = self._open()
        over = lyrics_module.MAX_LYRIC_LINES + 5
        dialog._replace_text(
            "\n".join(f"[{index // 60:02d}:{index % 60:02d}.00]ぎょう{index}" for index in range(over))
        )
        self.assertIn("行までなので", self._warnings())
        self.assertEqual(str(dialog.count_label.cget("foreground")), "#b91c1c")

    def test_長すぎる行を伝える(self):
        dialog = self._open()
        dialog._replace_text("[00:01.00]" + "あ" * (lyrics_module.MAX_LYRIC_LENGTH + 3))
        self.assertIn("文字で切られます", self._warnings())

    def test_行数を数えて出す(self):
        dialog = self._open()
        dialog._replace_text("[00:01.00]いち\n[00:02.00]に")
        self.assertIn("2 行", dialog.count_label.cget("text"))

    # --- 保存とファイル -----------------------------------------------------

    def test_保存するとDBに入る(self):
        dialog = self._open()
        dialog._replace_text("[00:01.00]いちぎょうめ")
        dialog._save()
        self.assertEqual(
            self.db.get_song(self.song.id).lyrics, "[00:01.00]いちぎょうめ"
        )
        self.assertEqual(self.saved_texts[-1], "[00:01.00]いちぎょうめ")

    def test_打ちかけでも保存できる(self):
        # 歌詞は数十行を行き来しながら作るもの。弾くと置いて帰れない。
        dialog = self._open()
        dialog._replace_text("じかんをまだ打っていない行\n[00:01.00]→ だめな文字")
        dialog._save()
        self.assertIn("だめな文字", self.db.get_song(self.song.id).lyrics)

    def test_開いたときに前の歌詞が出る(self):
        self.db.set_song_lyrics(self.song.id, "[00:03.00]まえの歌詞")
        dialog = self._open()
        self.assertEqual(dialog.current_text(), "[00:03.00]まえの歌詞")

    def test_時刻の順に整える(self):
        dialog = self._open()
        dialog._replace_text("[00:05.00]あと\n時刻なし\n[00:01.00]さき")
        dialog._tidy()
        self.assertEqual(dialog.current_text(), "[00:01.00]さき\n[00:05.00]あと")
        self.assertIn("1 行", dialog.note.cget("text"))

    def test_LRCを読み込める(self):
        path = self.tmp / "outside.lrc"
        path.write_text("[00:07.00]そとで作った歌詞\n", encoding="utf-8")
        dialog = self._open()
        with mock.patch.object(
            self.module.filedialog, "askopenfilename", return_value=str(path)
        ):
            dialog._load_file()
        self.assertIn("そとで作った歌詞", dialog.current_text())

    def test_ShiftJISのLRCも読める(self):
        path = self.tmp / "sjis.lrc"
        path.write_bytes("[00:08.00]しふとじす\n".encode("cp932"))
        dialog = self._open()
        with mock.patch.object(
            self.module.filedialog, "askopenfilename", return_value=str(path)
        ):
            dialog._load_file()
        self.assertIn("しふとじす", dialog.current_text())

    def test_LRCに書き出せる(self):
        path = self.tmp / "written.lrc"
        dialog = self._open()
        dialog._replace_text("[00:09.00]かきだす")
        with mock.patch.object(
            self.module.filedialog, "asksaveasfilename", return_value=str(path)
        ):
            dialog._export_file()
        self.assertEqual(path.read_bytes(), "[00:09.00]かきだす".encode("utf-8"))

    def test_閉じるときに打ちかけを確かめる(self):
        dialog = self._open()
        dialog._replace_text("[00:01.00]まだ保存していない")
        with mock.patch.object(
            self.module.messagebox, "askyesno", return_value=False
        ) as asked:
            dialog._close()
        self.assertTrue(asked.called)
        self.assertTrue(dialog.winfo_exists())

    def test_予約を残さずに閉じる(self):
        # 残った予約は窓が消えたあとに発火して Tcl の例外になる。
        dialog = self._open()
        dialog._schedule_refresh()
        self.assertIsNotNone(dialog._refresh_after_id)
        dialog.destroy()
        self.assertTrue(dialog._closing)
        self.assertIsNone(dialog._refresh_after_id)
        self.dialog = None
