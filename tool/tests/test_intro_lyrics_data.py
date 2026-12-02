# -*- coding: utf-8 -*-
"""イントロ→ループと歌詞の「データ側」（models / db / lyrics / builder）。

再生の挙動と表示はアドオン側（`tools/harness/test_playback_extras.mjs`）の
持ち分。ここで見るのは **DB に往復すること・カタログとサウンド定義に正しい形で
出ること・差分再生成の鍵が効くこと**、そして **実機で □ になる文字を拾えること**。
"""

from __future__ import annotations

import re
import sqlite3
import unittest
from pathlib import Path

from helpers import TOOL_ROOT, ToolTestCase

from bgm_tool import builder, lyrics
from bgm_tool.db import Database
from bgm_tool.models import Song

REPO_ROOT = TOOL_ROOT.parent
CONSTANTS_JS = REPO_ROOT / "addon" / "BgmJukeboxBP" / "scripts" / "constants.js"
VALIDATE_CJS = REPO_ROOT / "tools" / "validate.cjs"


# --- LRC の読み書き -----------------------------------------------------------


class LrcTest(unittest.TestCase):
    def test_時刻つきの行を秒に直す(self):
        parsed = lyrics.parse_lrc("[00:00.50]いちぎょうめ\n[01:04.25]にぎょうめ")
        self.assertEqual(parsed, ((0.5, "いちぎょうめ"), (64.25, "にぎょうめ")))

    def test_書き出して読み直すと同じ(self):
        text = "[00:00.50]あさ\n[01:04.25]ひる\n[10:00.00]よる"
        self.assertEqual(lyrics.format_lrc(lyrics.parse_lrc(text)), text)

    def test_桁の少ない書き方も読める(self):
        # [m:s] / [m:s.xxx] / 区切りがコロンの書き方。
        parsed = lyrics.parse_lrc("[0:5]ご\n[1:2.125]いちにー\n[0:10:50]じゅうごー")
        self.assertEqual(parsed, ((5.0, "ご"), (10.5, "じゅうごー"), (62.125, "いちにー")))

    def test_1行に時刻が複数あっても全部読む(self):
        # LRC の仕様。1 つしか読まないと 2 度目以降が黙って消える。
        parsed = lyrics.parse_lrc("[00:01.00][00:31.00][01:01.00]さびのはじめ")
        self.assertEqual([at for at, _ in parsed], [1.0, 31.0, 61.0])
        self.assertEqual({body for _at, body in parsed}, {"さびのはじめ"})

    def test_時刻の無い行は読み飛ばして警告する(self):
        text = "これはタイトル\n[00:02.00]いちぎょうめ"
        self.assertEqual(lyrics.parse_lrc(text), ((2.0, "いちぎょうめ"),))
        notes = lyrics.warnings_for(text)
        self.assertTrue(any("1 行目" in note for note in notes), notes)

    def test_壊れた時刻も落ちずに読み飛ばす(self):
        text = "[99:99.99]でたらめ\n[]から\n[00:03.00]いきているぎょう"
        self.assertEqual(lyrics.parse_lrc(text), ((3.0, "いきているぎょう"),))

    def test_同じ時刻は後ろの行を残す(self):
        parsed = lyrics.parse_lrc("[00:05.00]ふるいほう\n[00:05.00]あたらしいほう")
        self.assertEqual(parsed, ((5.0, "あたらしいほう"),))

    def test_カタログの形は秒と行の配列(self):
        self.assertEqual(
            lyrics.catalog_lines("[00:00.50]あ\n[00:04.25]い"),
            [[0.5, "あ"], [4.25, "い"]],
        )

    def test_行数の上限で切る(self):
        text = "\n".join(f"[{i // 60:02d}:{i % 60:02d}.00]ぎょう{i}" for i in range(260))
        notes = lyrics.warnings_for(text)
        self.assertTrue(any("260 行" in note for note in notes), notes)
        self.assertEqual(len(lyrics.catalog_lines(text)), lyrics.MAX_LYRIC_LINES)

    def test_長すぎる行は切って警告する(self):
        long_line = "あ" * (lyrics.MAX_LYRIC_LENGTH + 10)
        notes = lyrics.warnings_for(f"[00:01.00]{long_line}")
        self.assertTrue(any("文字で切られます" in note for note in notes), notes)
        self.assertEqual(
            lyrics.catalog_lines(f"[00:01.00]{long_line}"),
            [[1.0, "あ" * lyrics.MAX_LYRIC_LENGTH]],
        )

    def test_実機で四角になる文字を挙げる(self):
        notes = lyrics.warnings_for("[00:01.00]つぎは → こっち ★")
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("→", notes[0])
        self.assertIn("★", notes[0])

    def test_句読点は通して波ダッシュだけ挙げる(self):
        # 契約の追記（統合担当）: validate.cjs と同じ集合にそろえる。
        self.assertEqual(lyrics.unsupported_chars("あ、。「」〜"), ["〜"])

    def test_日本語とASCIIだけなら警告なし(self):
        self.assertEqual(
            lyrics.warnings_for("[00:01.00]Hello 世界、カタカナも漢字も「OK」です。"), []
        )

    def test_空の歌詞は何も出さない(self):
        self.assertEqual(lyrics.parse_lrc(""), ())
        self.assertEqual(lyrics.catalog_lines(None), [])
        self.assertEqual(lyrics.warnings_for(""), [])


class LimitsMatchAddonTest(unittest.TestCase):
    """上限値がアドオン側と食い違っていないか。

    ツールが 300 行まで出せてもアドオン側が 200 行で切れば、切られたことに
    気づけるのは実機だけになる。
    """

    def _constant(self, name: str) -> int:
        source = CONSTANTS_JS.read_text(encoding="utf-8")
        found = re.search(rf"export const {name}\s*=\s*(\d+)", source)
        self.assertIsNotNone(found, f"{name} が constants.js に見つかりません")
        return int(found.group(1))

    def test_上限がconstants_jsと同じ(self):
        if not CONSTANTS_JS.is_file():
            self.skipTest("constants.js が見つかりません")
        self.assertEqual(lyrics.MAX_LYRIC_LINES, self._constant("MAX_LYRIC_LINES"))
        self.assertEqual(lyrics.MAX_LYRIC_LENGTH, self._constant("MAX_LYRIC_LENGTH"))

    def test_通す文字の集合がvalidate_cjsと同じ(self):
        if not VALIDATE_CJS.is_file():
            self.skipTest("validate.cjs が見つかりません")
        source = VALIDATE_CJS.read_text(encoding="utf-8")
        found = re.search(r"const GAME_TEXT_OK\s*=\s*\n?\s*/\^\[(.+?)\]\$/", source)
        self.assertIsNotNone(found, "validate.cjs の GAME_TEXT_OK が読めません")
        js_class = re.compile("^[" + found.group(1).replace("\\x", "\\x") + "]$")
        # 代表的な文字で突き合わせる（全コードポイントは回さない）。
        for ch in "aZ 0-、。々〆〇「」あゟ゠ヿ一鿿→★♪⚙〜？！　（）":
            self.assertEqual(
                bool(js_class.match(ch)),
                not lyrics.unsupported_chars(ch),
                f"{ch!r} の扱いが validate.cjs と食い違っています",
            )


# --- intro_end の妥当性 -------------------------------------------------------


class IntroValidityTest(unittest.TestCase):
    def _song(self, **kwargs) -> Song:
        base = dict(
            id=1,
            category_id=1,
            display_name="曲",
            source_file_path="x.ogg",
            slug="song",
            sound_event_id="bgmjb.song",
            duration_seconds=100.0,
            loop=True,
            volume=1.0,
            sort_order=0,
        )
        base.update(kwargs)
        return Song(**base)

    def test_未設定ならイントロ無し(self):
        self.assertFalse(self._song().has_intro())

    def test_区間の中にあれば有効(self):
        self.assertTrue(self._song(intro_end=8.5).has_intro())
        self.assertTrue(self._song(edit_start=5.0, edit_end=60.0, intro_end=20.0).has_intro())

    def test_開始位置と同じなら無効(self):
        self.assertFalse(self._song(edit_start=5.0, intro_end=5.0).has_intro())

    def test_開始位置より手前なら無効(self):
        self.assertFalse(self._song(edit_start=5.0, intro_end=2.0).has_intro())

    def test_終了位置より後ろなら無効(self):
        self.assertFalse(self._song(edit_end=60.0, intro_end=90.0).has_intro())
        self.assertFalse(self._song(edit_end=60.0, intro_end=60.0).has_intro())

    def test_曲の長さより後ろなら無効(self):
        # 元ファイルを短いものに差し替えたときにこうなる（例外にはしない）。
        self.assertFalse(self._song(duration_seconds=10.0, intro_end=30.0).has_intro())


# --- DB ----------------------------------------------------------------------


class IntroLyricsDbTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "戦闘")
        self.song = self.add_song(self.addon, self.category_id, "ボス戦", "boss.wav")

    def test_既定はイントロ無し歌詞なし(self):
        self.assertIsNone(self.song.intro_end)
        self.assertEqual(self.song.lyrics, "")

    def test_値が往復する(self):
        self.db.set_song_intro(self.song.id, 8.5)
        self.db.set_song_lyrics(self.song.id, "[00:01.00]いちぎょうめ")
        again = self.db.get_song(self.song.id)
        self.assertEqual(again.intro_end, 8.5)
        self.assertEqual(again.lyrics, "[00:01.00]いちぎょうめ")
        self.assertTrue(again.has_intro())

        # load_addon 経路でも同じ値が来ること（読み出しが 2 経路ある）。
        loaded = self.db.load_addon(self.addon.id).categories[0].songs[0]
        self.assertEqual(loaded.intro_end, 8.5)
        self.assertEqual(loaded.lyrics, "[00:01.00]いちぎょうめ")

    def test_Noneでイントロを外せる(self):
        self.db.set_song_intro(self.song.id, 8.5)
        self.db.set_song_intro(self.song.id, None)
        self.assertIsNone(self.db.get_song(self.song.id).intro_end)

    def test_区間の外は断る(self):
        with self.assertRaises(ValueError):
            self.db.set_song_intro(self.song.id, 0.0)
        with self.assertRaises(ValueError):
            self.db.set_song_intro(self.song.id, self.song.duration_seconds + 10)
        self.assertIsNone(self.db.get_song(self.song.id).intro_end)

    def test_歌詞は壊れていても保存できる(self):
        # 打ちかけの歌詞を置いて帰れないと困る。
        self.db.set_song_lyrics(self.song.id, "まだ時刻を打っていない行")
        self.assertEqual(self.db.get_song(self.song.id).lyrics, "まだ時刻を打っていない行")

    def test_複製はイントロと歌詞を引き継ぐ(self):
        self.db.set_song_intro(self.song.id, 8.5)
        self.db.set_song_lyrics(self.song.id, "[00:01.00]あ")
        copy = self.db.duplicate_song(self.song.id)
        self.assertEqual(copy.intro_end, 8.5)
        self.assertEqual(copy.lyrics, "[00:01.00]あ")

    def test_設定の配布はイントロと歌詞を配らない(self):
        other = self.add_song(self.addon, self.category_id, "街", "town.wav")
        self.db.set_song_intro(self.song.id, 8.5)
        self.db.set_song_lyrics(self.song.id, "[00:01.00]あ")
        self.db.set_song_equalizer(self.song.id, self.song.equalizer)

        self.db.copy_song_settings(self.song.id, [other.id])

        after = self.db.get_song(other.id)
        self.assertIsNone(after.intro_end)
        self.assertEqual(after.lyrics, "")

    def test_古いDBを開くと列が足される(self):
        """移行前の DB（列が無い）を開いても落ちず、値が往復すること。"""
        old = self.tmp / "old.db"
        with sqlite3.connect(old) as conn:
            conn.executescript(
                """
                CREATE TABLE songs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category_id INTEGER NOT NULL,
                    display_name TEXT NOT NULL,
                    source_file_path TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    sound_event_id TEXT NOT NULL,
                    duration_seconds REAL NOT NULL DEFAULT 0,
                    loop INTEGER NOT NULL DEFAULT 0,
                    volume REAL NOT NULL DEFAULT 1.0,
                    sort_order INTEGER NOT NULL
                );
                """
            )
        database = Database(old)
        self.addCleanup(database.close)
        columns = {
            row["name"] for row in database.conn.execute("PRAGMA table_info(songs)")
        }
        self.assertIn("intro_end", columns)
        self.assertIn("lyrics", columns)


# --- builder ------------------------------------------------------------------


class IntroCatalogTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "戦闘")
        self.plain = self.add_song(self.addon, self.category_id, "街", "town.wav")
        self.fancy = self.add_song(self.addon, self.category_id, "ボス戦", "boss.wav")
        self.db.set_song_intro(self.fancy.id, 8.5)
        self.db.set_song_lyrics(self.fancy.id, "[00:04.25]にぎょうめ\n[00:00.50]いちぎょうめ")
        self.addon = self.db.load_addon(self.addon.id)
        self.songs = {song.slug: song for song in self.addon.categories[0].songs}

    def _catalog(self, intro_durations=None):
        included = {song.id: song for song in self.addon.categories[0].songs}
        catalog = builder.build_catalog_dict(
            self.addon, included, None, intro_durations if intro_durations is not None else {}
        )
        return {song["id"]: song for song in catalog["categories"][0]["songs"]}

    def test_イントロを持つ曲に項目が出る(self):
        entry = self._catalog({self.fancy.id: 8.4})[self.fancy.slug]
        self.assertEqual(entry["intro_sound_event"], f"{self.fancy.sound_event_id}.intro")
        self.assertEqual(
            entry["intro_solo_sound_event"], f"{self.fancy.sound_event_id}.solo.intro"
        )
        self.assertEqual(entry["intro_duration_seconds"], 8.4)

    def test_持たない曲には項目自体を出さない(self):
        entry = self._catalog({self.fancy.id: 8.4})[self.plain.slug]
        for key in ("intro_sound_event", "intro_solo_sound_event", "intro_duration_seconds", "lyrics"):
            self.assertNotIn(key, entry)

    def test_イントロが入らなかった曲には出さない(self):
        # 変換に失敗した場合。カタログに書くと定義の無いイベントを鳴らすことになる。
        entry = self._catalog({})[self.fancy.slug]
        self.assertNotIn("intro_sound_event", entry)

    def test_歌詞は昇順の配列で出る(self):
        entry = self._catalog()[self.fancy.slug]
        self.assertEqual(entry["lyrics"], [[0.5, "いちぎょうめ"], [4.25, "にぎょうめ"]])

    def test_サウンド定義にイントロが段階ぶん出る(self):
        definitions = builder.build_sound_definitions(
            self.addon,
            {song.id: song for song in self.addon.categories[0].songs},
            {self.fancy.id: 8.4},
        )["sound_definitions"]

        base = self.fancy.sound_event_id
        self.assertIn(f"{base}.intro", definitions)
        self.assertIn(f"{base}.solo.intro", definitions)
        self.assertIn(f"{base}.intro.v50", definitions)
        self.assertIn(f"{base}.solo.intro.v50", definitions)
        self.assertNotIn(f"{self.plain.sound_event_id}.intro", definitions)

        # 参照する .ogg は本体と別。
        self.assertEqual(
            definitions[f"{base}.intro"]["sounds"][0]["name"],
            f"{builder.SOUND_DIR}/{self.fancy.slug}{builder.INTRO_SUFFIX}",
        )
        self.assertEqual(
            definitions[base]["sounds"][0]["name"],
            f"{builder.SOUND_DIR}/{self.fancy.slug}",
        )
        # 段階の数は本体とイントロで同じ（片方だけ粗いと音量が食い違う）。
        intro_events = [k for k in definitions if k.startswith(f"{base}.intro")]
        main_events = [
            k
            for k in definitions
            if k.startswith(base) and ".intro" not in k and ".solo" not in k
        ]
        self.assertEqual(len(intro_events), len(main_events))
        self.assertEqual(
            definitions[f"{base}.intro.v50"]["sounds"][0]["volume"],
            definitions[f"{base}.v50"]["sounds"][0]["volume"],
        )

    def test_イントロのフェードは前だけ本体は後ろだけ(self):
        # 両方に掛けると繋ぎ目で音が凹む。
        self.db.set_song_edit(self.fancy.id, 0.0, None, 2.0, 3.0)
        song = self.db.get_song(self.fancy.id)

        intro = builder.song_audio_options(self.addon, song, builder.PART_INTRO)
        main = builder.song_audio_options(self.addon, song, builder.PART_MAIN)

        self.assertEqual((intro.start, intro.end), (0.0, 8.5))
        self.assertEqual((intro.fade_in, intro.fade_out), (2.0, 0.0))
        self.assertEqual((main.start, main.end), (8.5, None))
        self.assertEqual((main.fade_in, main.fade_out), (0.0, 3.0))

    def test_イントロの無い曲では区間が変わらない(self):
        song = self.db.get_song(self.plain.id)
        full = builder.song_audio_options(self.addon, song)
        for part in (builder.PART_INTRO, builder.PART_MAIN):
            other = builder.song_audio_options(self.addon, song, part)
            self.assertEqual((other.start, other.end), (full.start, full.end))

    def test_イントロを切り出すときは全体の無音カットを掛けない(self):
        self.db.set_audio_options(self.addon.id, False, True, trim_silence=True)
        addon = self.db.load_addon(self.addon.id)
        song = self.db.get_song(self.fancy.id)
        self.assertTrue(builder.song_audio_options(addon, song).trim_silence)
        self.assertFalse(
            builder.song_audio_options(addon, song, builder.PART_INTRO).trim_silence
        )
        self.assertFalse(
            builder.song_audio_options(addon, song, builder.PART_MAIN).trim_silence
        )


class IntroBuildKeyTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "戦闘")
        self.song = self.add_song(self.addon, self.category_id, "ボス戦", "boss.wav")

    def _key(self):
        addon = self.db.load_addon(self.addon.id)
        return builder.build_key(addon, self.db.get_song(self.song.id))

    def test_イントロを変えると鍵が変わる(self):
        before = self._key()
        self.db.set_song_intro(self.song.id, 8.5)
        intro = self._key()
        self.assertNotEqual(before, intro)

        self.db.set_song_intro(self.song.id, 12.0)
        self.assertNotEqual(intro, self._key())

        self.db.set_song_intro(self.song.id, None)
        self.assertEqual(before, self._key())

    def test_歌詞は鍵に入らない(self):
        # 歌詞は音に影響しない。混ぜると打刻のたびに全部作り直しになる。
        before = self._key()
        self.db.set_song_lyrics(self.song.id, "[00:01.00]あ")
        self.assertEqual(before, self._key())


class IntroAudioFilesTest(ToolTestCase):
    """イントロを持つ曲は .ogg が 2 本になること（モックした ffmpeg で見る）。"""

    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category_id = self.db.add_category(self.addon.id, "戦闘")
        self.song = self.add_song(self.addon, self.category_id, "ボス戦", "boss.wav")
        self.db.set_song_intro(self.song.id, 8.5)
        self.addon = self.db.load_addon(self.addon.id)

    def test_加工済みが2本できる(self):
        song = self.db.get_song(self.song.id)
        warnings = []
        result = builder.ensure_built_audio(self.db, self.addon, song, warnings)
        self.assertIsNotNone(result)
        self.assertEqual(warnings, [])
        self.assertTrue(builder.build_cache_path(self.addon, song).is_file())
        self.assertTrue(builder.intro_build_cache_path(self.addon, song).is_file())

    def test_生成するとパックに2本入る(self):
        result = builder.generate(self.db, self.addon, self.output_dir)
        self.assertEqual(result.warnings, [])

        import zipfile

        with zipfile.ZipFile(result.mcaddon_path) as archive:
            names = set(archive.namelist())
            self.assertIn(f"BgmJukeboxRP/{builder.SOUND_DIR}/{self.song.slug}.ogg", names)
            self.assertIn(
                f"BgmJukeboxRP/{builder.SOUND_DIR}/{self.song.slug}{builder.INTRO_SUFFIX}.ogg", names
            )
            catalog = archive.read("BgmJukeboxBP/data/bgm_catalog.json").decode("utf-8")
        self.assertIn("intro_sound_event", catalog)

    def test_イントロの加工済みは生成のたびに捨てられない(self):
        """`sweep_build_cache` が `<slug>-intro.ogg` を「知らない曲」と見ないこと。

        見てしまうと、差分再生成が毎回外れてイントロを持つ曲だけ作り直しになる。
        """
        song = self.db.get_song(self.song.id)
        builder.ensure_built_audio(self.db, self.addon, song, [])
        intro = builder.intro_build_cache_path(self.addon, song)
        self.assertEqual(builder.sweep_build_cache(self.addon), 0)
        self.assertTrue(intro.is_file())

    def test_区間の外のイントロは警告してイントロなしにする(self):
        # 元ファイルが短くなった状況（DB には残っているが範囲外）。
        self.db.conn.execute(
            "UPDATE songs SET intro_end = ? WHERE id = ?", (999.0, self.song.id)
        )
        self.db.conn.commit()
        addon = self.db.load_addon(self.addon.id)
        song = self.db.get_song(self.song.id)
        self.assertFalse(song.has_intro())

        warnings = []
        builder.ensure_built_audio(self.db, addon, song, warnings)
        self.assertTrue(any("イントロ" in note for note in warnings), warnings)
        self.assertFalse(builder.intro_build_cache_path(addon, song).is_file())

    def test_2度目の生成でも作り直さない(self):
        song = self.db.get_song(self.song.id)
        builder.ensure_built_audio(self.db, self.addon, song, [])
        from helpers import CONVERSIONS

        CONVERSIONS.clear()
        again = self.db.get_song(self.song.id)
        result = builder.ensure_built_audio(self.db, self.addon, again, [])
        self.assertIsNotNone(result)
        self.assertEqual(CONVERSIONS, [])


if __name__ == "__main__":
    unittest.main()
