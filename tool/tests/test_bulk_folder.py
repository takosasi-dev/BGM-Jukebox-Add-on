# -*- coding: utf-8 -*-
"""フォルダごとの取り込みと、曲の一括並べ替え。

50 曲規模でカテゴリを手で作って 1 曲ずつ振り分けるのは現実的ではない。
"""

from __future__ import annotations

from pathlib import Path

from helpers import ToolTestCase

from bgm_tool import bulk


class ScanFolderTest(ToolTestCase):
    def _tree(self, layout: dict):
        root = self.tmp / "素材"
        root.mkdir(exist_ok=True)
        for relative, names in layout.items():
            folder = root if relative == "." else root / relative
            folder.mkdir(parents=True, exist_ok=True)
            for name in names:
                (folder / name).write_bytes(b"OggS" + b"\x00" * 64)
        return root

    def test_サブフォルダがカテゴリになる(self):
        root = self._tree({"戦闘": ["a.ogg", "b.ogg"], "街": ["c.mp3"]})
        groups = bulk.scan_folder(root)

        self.assertEqual([name for name, _files in groups], ["戦闘", "街"])
        self.assertEqual(len(dict(groups)["戦闘"]), 2)
        self.assertEqual(len(dict(groups)["街"]), 1)

    def test_直下のファイルはフォルダ名のカテゴリへ(self):
        root = self._tree({".": ["single.wav"], "戦闘": ["a.ogg"]})
        groups = dict(bulk.scan_folder(root))
        self.assertIn("素材", groups)
        self.assertEqual(len(groups["素材"]), 1)

    def test_孫より深いものは直上のカテゴリにまとめる(self):
        # 階層をそのまま持ち込むと、カテゴリ数の上限にすぐ当たる。
        root = self._tree({"戦闘/ボス": ["a.ogg"], "戦闘": ["b.ogg"]})
        groups = dict(bulk.scan_folder(root))
        self.assertEqual(sorted(groups), ["戦闘"])
        self.assertEqual(len(groups["戦闘"]), 2)

    def test_対応していない形式は拾わない(self):
        root = self._tree({"戦闘": ["a.ogg", "readme.txt", "cover.png"]})
        groups = dict(bulk.scan_folder(root))
        self.assertEqual(len(groups["戦闘"]), 1)

    def test_音声が無ければ空(self):
        root = self._tree({"資料": ["readme.txt"]})
        self.assertEqual(bulk.scan_folder(root), [])

    def test_フォルダが無ければ理由を言って断る(self):
        with self.assertRaises(NotADirectoryError):
            bulk.scan_folder(self.tmp / "ありません")


class ScanFolderFilesTest(ToolTestCase):
    """`scan_folder` と違い、カテゴリ分けせずそのまま列挙する（チェックリスト画面用）。"""

    def _tree(self, layout: dict):
        root = self.tmp / "素材"
        root.mkdir(exist_ok=True)
        for relative, names in layout.items():
            folder = root if relative == "." else root / relative
            folder.mkdir(parents=True, exist_ok=True)
            for name in names:
                (folder / name).write_bytes(b"OggS" + b"\x00" * 64)
        return root

    def test_サブフォルダの中も拾う(self):
        root = self._tree({".": ["a.ogg"], "戦闘": ["b.ogg"]})
        found = bulk.scan_folder_files(root)
        self.assertEqual(sorted(p.name for p in found), ["a.ogg", "b.ogg"])

    def test_サブフォルダを含めない設定なら直下だけ(self):
        root = self._tree({".": ["a.ogg"], "戦闘": ["b.ogg"]})
        found = bulk.scan_folder_files(root, recursive=False)
        self.assertEqual([p.name for p in found], ["a.ogg"])

    def test_対応していない形式は拾わない(self):
        root = self._tree({".": ["a.ogg", "readme.txt"]})
        found = bulk.scan_folder_files(root)
        self.assertEqual([p.name for p in found], ["a.ogg"])

    def test_フォルダが無ければ理由を言って断る(self):
        with self.assertRaises(NotADirectoryError):
            bulk.scan_folder_files(self.tmp / "ありません")


class ExistingSourcePathsTest(ToolTestCase):
    """フォルダの中身と登録済みの曲を突き合わせて「追加済みか」を見るための下地。"""

    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "テスト")

    def test_登録済みの元ファイルが分かる(self):
        song = self.add_song(self.addon, self.category, "曲1", "a.ogg")
        addon = self.db.load_addon(self.addon.id)

        existing = bulk.existing_source_paths(addon)
        self.assertIn(str(Path(song.source_file_path).resolve()).lower(), existing)

    def test_登録していなければ含まれない(self):
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(bulk.existing_source_paths(addon), set())


class AddFolderTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()

    def _tree(self, layout: dict):
        root = self.tmp / "素材"
        for relative, names in layout.items():
            folder = root / relative
            folder.mkdir(parents=True, exist_ok=True)
            for name in names:
                (folder / name).write_bytes(b"OggS" + b"\x00" * 64)
        return root

    def test_カテゴリを作って曲を振り分ける(self):
        root = self._tree({"戦闘": ["a.ogg", "b.ogg"], "街": ["c.ogg"]})
        created, added, warnings = bulk.add_folder(self.db, self.addon, root)

        self.assertEqual(created, 2)
        self.assertEqual(added, 3)
        self.assertEqual(warnings, [])

        addon = self.db.load_addon(self.addon.id)
        names = {category.name: len(category.songs) for category in addon.categories}
        self.assertEqual(names, {"戦闘": 2, "街": 1})

    def test_同じ名前のカテゴリには足す(self):
        self.db.add_category(self.addon.id, "戦闘")
        root = self._tree({"戦闘": ["a.ogg"]})
        created, added, _warnings = bulk.add_folder(self.db, self.addon, root)

        self.assertEqual(created, 0, "同じ名前のカテゴリを作り直している")
        self.assertEqual(added, 1)
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(len(addon.categories), 1)

    def test_壊れた曲があっても残りは入る(self):
        root = self._tree({"戦闘": ["good.ogg"]})
        (root / "戦闘" / "broken.ogg").write_bytes(b"BROKEN" + b"\x00" * 16)

        _created, added, warnings = bulk.add_folder(self.db, self.addon, root)
        self.assertEqual(added, 1)
        self.assertTrue(warnings, "失敗を黙って捨てている")
        self.assertIn("戦闘", warnings[0])

    def test_音声が無ければ理由を言って断る(self):
        root = self.tmp / "空"
        root.mkdir()
        with self.assertRaises(ValueError):
            bulk.add_folder(self.db, self.addon, root)


class SortSongsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "テスト")

    def _add(self, name: str, duration: float):
        return self.add_song(
            self.addon, self.category, name, f"{name}.ogg", duration_seconds=duration
        )

    def _order(self):
        addon = self.db.load_addon(self.addon.id)
        return [song.display_name for song in addon.categories[0].songs]

    def test_数字を数として並べる(self):
        # 素直に文字列で並べると 曲1, 曲10, 曲2 になり「直っていない」ように見える。
        for name in ("曲10", "曲2", "曲1"):
            self._add(name, 60.0)

        self.db.sort_songs(self.category, "name")
        self.assertEqual(self._order(), ["曲1", "曲2", "曲10"])

    def test_短い順に並べる(self):
        self._add("長い", 200.0)
        self._add("短い", 30.0)
        self._add("普通", 90.0)

        self.db.sort_songs(self.category, "duration")
        self.assertEqual(self._order(), ["短い", "普通", "長い"])

    def test_逆順にできる(self):
        for name in ("あ", "い", "う"):
            self._add(name, 60.0)
        self.db.sort_songs(self.category, "reverse")
        self.assertEqual(self._order(), ["う", "い", "あ"])

    def test_知らない並べ方は断る(self):
        self._add("あ", 60.0)
        with self.assertRaises(ValueError):
            self.db.sort_songs(self.category, "でたらめ")

    def test_空のカテゴリでも落ちない(self):
        self.assertEqual(self.db.sort_songs(self.category, "name"), 0)
