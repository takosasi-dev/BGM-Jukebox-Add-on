# -*- coding: utf-8 -*-
"""6.2 の「ファイル名または表示名をスラッグ化・重複時は連番付与」の検証。"""

import unittest

from helpers import TOOL_ROOT  # noqa: F401  sys.path を通すため

from bgm_tool.slug import category_slug, slugify, song_slug, unique_slug


class SlugifyTest(unittest.TestCase):
    def test_ascii(self):
        self.assertEqual(slugify("My Song"), "my_song")
        self.assertEqual(slugify("Track-01 (remix)"), "track_01_remix")

    def test_full_width_is_folded(self):
        self.assertEqual(slugify("ＢＧＭ１"), "bgm1")

    def test_japanese_only_becomes_empty(self):
        self.assertEqual(slugify("街の風景"), "")

    def test_empty(self):
        self.assertEqual(slugify(""), "")


class UniqueSlugTest(unittest.TestCase):
    def test_appends_number_on_collision(self):
        self.assertEqual(unique_slug("song", []), "song")
        self.assertEqual(unique_slug("song", ["song"]), "song_2")
        self.assertEqual(unique_slug("song", ["song", "song_2"]), "song_3")

    def test_falls_back_when_nothing_remains(self):
        self.assertEqual(unique_slug("街", []), "song")


class SongSlugTest(unittest.TestCase):
    def test_prefers_filename(self):
        self.assertEqual(song_slug("街の風景", "town_theme", []), "town_theme")

    def test_falls_back_to_display_name(self):
        self.assertEqual(song_slug("Town Theme", "街の風景", []), "town_theme")

    def test_falls_back_to_generic_slug(self):
        self.assertEqual(song_slug("街の風景", "戦闘曲", []), "song")
        self.assertEqual(song_slug("街の風景", "戦闘曲", ["song"]), "song_2")

    def test_category_slug(self):
        self.assertEqual(category_slug("戦闘", []), "category")
        self.assertEqual(category_slug("Battle", []), "battle")


if __name__ == "__main__":
    unittest.main()
