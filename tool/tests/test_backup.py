# -*- coding: utf-8 -*-
"""控え（スナップショット）と復元。

**カテゴリを消すと中の曲ごと消える**構造なので、ここが一番の保険になる。
"""

from __future__ import annotations

import time

from helpers import ToolTestCase

from bgm_tool import db as db_module
from bgm_tool import paths


class BackupTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "戦闘")
        self.add_song(self.addon, self.category, "曲A", "a.ogg")
        self.add_song(self.addon, self.category, "曲B", "b.ogg")

    def _names(self):
        addon = self.db.load_addon(self.addon.id)
        return [song.display_name for c in addon.categories for song in c.songs]

    def test_控えを取ると一覧に出る(self):
        self.assertEqual(db_module.list_backups(paths.db_path()), [])
        self.db.backup("manual")
        entries = db_module.list_backups(paths.db_path())
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].label, "manual")
        self.assertEqual(entries[0].reason, "手動")
        self.assertGreater(entries[0].size, 0)

    def test_カテゴリを消す前に自動で控える(self):
        # 一番取り返しがつかない操作。ここで取れていないと保険にならない。
        self.db.delete_category(self.category)
        entries = db_module.list_backups(paths.db_path())
        self.assertTrue(entries)
        self.assertEqual(entries[0].label, "delete-category")
        self.assertEqual(entries[0].reason, "カテゴリを消す前")

    def test_消したカテゴリを取り戻せる(self):
        self.assertEqual(self._names(), ["曲A", "曲B"])
        self.db.delete_category(self.category)
        self.assertEqual(self._names(), [])

        entry = db_module.list_backups(paths.db_path())[0]
        self.db.restore(entry.path)
        self.assertEqual(self._names(), ["曲A", "曲B"], "取り戻せていない")

    def test_戻す前の状態も控える(self):
        # 戻しすぎたときに帰ってこられるように。
        self.db.delete_category(self.category)
        entry = db_module.list_backups(paths.db_path())[0]
        self.db.restore(entry.path)

        labels = [item.label for item in db_module.list_backups(paths.db_path())]
        self.assertIn("restore", labels)

    def test_戻しすぎても帰ってこられる(self):
        self.db.delete_category(self.category)
        deleted_state = db_module.list_backups(paths.db_path())[0]
        self.db.restore(deleted_state.path)  # 消える前へ
        self.assertEqual(self._names(), ["曲A", "曲B"])

        # 「やっぱり消したあとがよかった」→ 戻す直前の控えへ
        restore_point = next(
            item for item in db_module.list_backups(paths.db_path())
            if item.label == "restore"
        )
        self.db.restore(restore_point.path)
        self.assertEqual(self._names(), [])

    def test_古い世代から捨てる(self):
        for index in range(db_module.BACKUP_KEEP + 5):
            # 同じ秒に取ると同じ名前になるので、名札を変えて数を作る
            self.db.backup(f"manual{index}")
            time.sleep(0.001)
        entries = db_module.list_backups(paths.db_path())
        self.assertLessEqual(len(entries), db_module.BACKUP_KEEP)

    def test_読めない控えでは上書きしない(self):
        """壊れたファイルで上書きすると、元の DB ごと失って取り返しがつかない。"""
        self.db.backup("manual")
        broken = paths.db_path().parent / db_module.BACKUP_DIR_NAME / "20200101-000000_manual.db"
        broken.write_bytes(b"BROKEN" + b"\x00" * 100)

        with self.assertRaises(Exception):
            self.db.restore(broken)
        # 壊れた控えを掴んでも、今の DB は無事なまま使える
        self.assertEqual(self._names(), ["曲A", "曲B"])

    def test_戻したあとも同じ接続を使い続けられる(self):
        # 画面のあちこちが同じ Database を握っているので、
        # 差し替えではなく開き直しでないと持ち替え忘れが出る。
        before = id(self.db)
        self.db.backup("manual")
        entry = db_module.list_backups(paths.db_path())[0]
        self.db.restore(entry.path)
        self.assertEqual(id(self.db), before)
        self.assertEqual(self._names(), ["曲A", "曲B"])
