# -*- coding: utf-8 -*-
"""プロジェクト永続化まわり（FR-1〜FR-3、FR-7、FR-10、7-1、8-1）。"""

import unittest

from helpers import ToolTestCase

from bgm_tool.limits import MAX_CATEGORIES, MAX_SONGS_PER_CATEGORY, LimitError


class AddonTest(ToolTestCase):
    def test_new_addon_starts_at_1_0_0_and_is_not_generated(self):
        addon = self.make_addon()
        self.assertEqual(addon.version, (1, 0, 0))
        self.assertFalse(addon.generated)
        self.assertEqual(addon.next_version(), (1, 0, 0))

    def test_uuids_are_unique_per_addon(self):
        first = self.make_addon("A")
        second = self.make_addon("B")
        uuids = {
            first.bp_header_uuid,
            first.bp_module_uuid,
            first.bp_script_uuid,
            first.rp_header_uuid,
            first.rp_module_uuid,
            second.bp_header_uuid,
            second.bp_module_uuid,
            second.bp_script_uuid,
            second.rp_header_uuid,
            second.rp_module_uuid,
        }
        self.assertEqual(len(uuids), 10)

    def test_7_1_same_name_creates_a_separate_project(self):
        """7-1: 名前が一致しても自動で既存プロジェクト扱いにはしない。"""
        first = self.make_addon("同じ名前")
        second = self.make_addon("同じ名前")
        self.assertNotEqual(first.id, second.id)
        self.assertNotEqual(first.bp_header_uuid, second.bp_header_uuid)
        self.assertEqual(len(self.db.addons_named("同じ名前")), 2)

    def test_empty_name_is_rejected(self):
        with self.assertRaises(ValueError):
            self.db.create_addon("   ")

    def test_next_version_bumps_patch_by_default(self):
        addon = self.make_addon()
        self.db.record_generation(addon.id, (1, 0, 0))
        addon = self.db.load_addon(addon.id)
        self.assertEqual(addon.next_version(), (1, 0, 1))
        self.db.record_generation(addon.id, (1, 0, 1))
        addon = self.db.load_addon(addon.id)
        self.assertEqual(addon.next_version(), (1, 0, 2))

    def test_pending_bump_selects_minor_and_major(self):
        addon = self.make_addon()
        self.db.record_generation(addon.id, (1, 2, 5))

        self.db.set_pending_bump(addon.id, "minor")
        self.assertEqual(self.db.load_addon(addon.id).next_version(), (1, 3, 0))

        self.db.set_pending_bump(addon.id, "major")
        self.assertEqual(self.db.load_addon(addon.id).next_version(), (2, 0, 0))

        self.db.set_pending_bump(addon.id, "patch")
        self.assertEqual(self.db.load_addon(addon.id).next_version(), (1, 2, 6))

    def test_pending_bump_resets_to_patch_after_generating(self):
        """指定しっぱなしで上がり続けないこと。"""
        addon = self.make_addon()
        self.db.record_generation(addon.id, (1, 0, 0))
        self.db.set_pending_bump(addon.id, "minor")

        addon = self.db.load_addon(addon.id)
        self.assertEqual(addon.next_version(), (1, 1, 0))
        self.db.record_generation(addon.id, addon.next_version())

        addon = self.db.load_addon(addon.id)
        self.assertEqual(addon.pending_bump, "patch")
        self.assertEqual(addon.next_version(), (1, 1, 1))

    def test_pending_bump_applies_before_the_first_generation(self):
        addon = self.make_addon()
        self.db.set_pending_bump(addon.id, "minor")
        self.assertEqual(self.db.load_addon(addon.id).next_version(), (1, 1, 0))

    def test_invalid_bump_is_rejected(self):
        addon = self.make_addon()
        with self.assertRaises(ValueError):
            self.db.set_pending_bump(addon.id, "epoch")


class CategoryTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()

    def test_add_rename_delete(self):
        first = self.db.add_category(self.addon.id, "戦闘")
        self.db.add_category(self.addon.id, "街")
        self.assertEqual([c.name for c in self.db.load_addon(self.addon.id).categories], ["戦闘", "街"])

        self.db.rename_category(first, "ボス戦")
        self.assertEqual(self.db.load_addon(self.addon.id).categories[0].name, "ボス戦")

        self.db.delete_category(first)
        self.assertEqual([c.name for c in self.db.load_addon(self.addon.id).categories], ["街"])

    def test_rename_keeps_slug(self):
        """カテゴリ名を変えても生成物の id は変えない。"""
        category_id = self.db.add_category(self.addon.id, "Battle")
        before = self.db.load_addon(self.addon.id).categories[0].slug
        self.db.rename_category(category_id, "Boss Battle")
        after = self.db.load_addon(self.addon.id).categories[0].slug
        self.assertEqual(before, after)

    def test_reorder(self):
        a = self.db.add_category(self.addon.id, "A")
        self.db.add_category(self.addon.id, "B")
        self.db.add_category(self.addon.id, "C")
        self.db.move_category(a, 1)
        self.assertEqual([c.name for c in self.db.load_addon(self.addon.id).categories], ["B", "A", "C"])
        self.db.move_category(a, -1)
        self.assertEqual([c.name for c in self.db.load_addon(self.addon.id).categories], ["A", "B", "C"])

    def test_reorder_at_edge_is_a_no_op(self):
        a = self.db.add_category(self.addon.id, "A")
        self.db.add_category(self.addon.id, "B")
        self.db.move_category(a, -1)
        self.assertEqual([c.name for c in self.db.load_addon(self.addon.id).categories], ["A", "B"])

    def test_fr7_category_limit(self):
        for index in range(MAX_CATEGORIES):
            self.db.add_category(self.addon.id, f"c{index}")
        with self.assertRaises(LimitError):
            self.db.add_category(self.addon.id, "over")
        self.assertEqual(len(self.db.load_addon(self.addon.id).categories), MAX_CATEGORIES)

    def test_deleting_category_deletes_its_songs(self):
        category_id = self.db.add_category(self.addon.id, "c")
        self.add_song(self.addon, category_id, "曲", "a.mp3")
        self.db.delete_category(category_id)
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(addon.song_count(), 0)


class SongTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon()
        self.category = self.db.add_category(self.addon.id, "カテゴリ")

    def test_defaults(self):
        song = self.add_song(self.addon, self.category, "曲1", "track1.mp3")
        self.assertFalse(song.loop)
        self.assertEqual(song.volume, 1.0)
        self.assertEqual(song.sound_event_id, "bgmjb.track1")

    def test_ac8_rename_persists(self):
        song = self.add_song(self.addon, self.category, "旧名", "track1.mp3")
        self.db.update_song(song.id, display_name="新名")
        self.assertEqual(self.db.get_song(song.id).display_name, "新名")

    def test_fr10_editing_does_not_change_the_internal_id(self):
        song = self.add_song(self.addon, self.category, "曲1", "track1.mp3")
        other = self.db.add_category(self.addon.id, "別カテゴリ")
        self.db.update_song(song.id, display_name="改名", category_id=other, loop=True, volume=0.4)
        updated = self.db.get_song(song.id)
        self.assertEqual(updated.slug, song.slug)
        self.assertEqual(updated.sound_event_id, song.sound_event_id)
        self.assertEqual(updated.category_id, other)
        self.assertTrue(updated.loop)
        self.assertAlmostEqual(updated.volume, 0.4)

    def test_ac9_delete_one_of_two(self):
        first = self.add_song(self.addon, self.category, "曲1", "a.mp3")
        self.add_song(self.addon, self.category, "曲2", "b.mp3")
        self.db.delete_song(first.id)
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual([s.display_name for s in addon.categories[0].songs], ["曲2"])
        self.assertEqual([s.sort_order for s in addon.categories[0].songs], [0])

    def test_reorder(self):
        first = self.add_song(self.addon, self.category, "曲1", "a.mp3")
        self.add_song(self.addon, self.category, "曲2", "b.mp3")
        self.db.move_song(first.id, 1)
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual([s.display_name for s in addon.categories[0].songs], ["曲2", "曲1"])

    def test_slug_collision_gets_a_number(self):
        first = self.add_song(self.addon, self.category, "曲1", "track.mp3")
        second = self.add_song(self.addon, self.category, "曲2", "track.wav")
        self.assertEqual(first.slug, "track")
        self.assertEqual(second.slug, "track_2")
        self.assertNotEqual(first.sound_event_id, second.sound_event_id)

    def test_japanese_filenames_still_get_unique_ids(self):
        first = self.add_song(self.addon, self.category, "街の風景", "街.mp3")
        second = self.add_song(self.addon, self.category, "夜の街", "夜.mp3")
        self.assertEqual(first.slug, "song")
        self.assertEqual(second.slug, "song_2")

    def test_ac4_song_limit(self):
        for index in range(MAX_SONGS_PER_CATEGORY):
            self.db.add_song(
                category_id=self.category,
                display_name=f"曲{index}",
                source_file_path=f"dummy{index}.mp3",
                duration_seconds=10,
            )
        with self.assertRaises(LimitError):
            self.db.add_song(
                category_id=self.category,
                display_name="51曲目",
                source_file_path="over.mp3",
                duration_seconds=10,
            )
        self.assertEqual(self.db.song_count_in_category(self.category), MAX_SONGS_PER_CATEGORY)

    def test_fr7_moving_a_song_cannot_exceed_the_limit(self):
        full = self.db.add_category(self.addon.id, "満杯")
        for index in range(MAX_SONGS_PER_CATEGORY):
            self.db.add_song(
                category_id=full,
                display_name=f"曲{index}",
                source_file_path=f"dummy{index}.mp3",
                duration_seconds=10,
            )
        song = self.add_song(self.addon, self.category, "移動する曲", "move.mp3")
        with self.assertRaises(LimitError):
            self.db.update_song(song.id, category_id=full)
        self.assertEqual(self.db.get_song(song.id).category_id, self.category)

    def test_volume_out_of_range_is_rejected(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        for bad in (-0.1, 1.5):
            with self.assertRaises(ValueError):
                self.db.update_song(song.id, volume=bad)

    def test_cannot_move_to_another_addons_category(self):
        other_addon = self.make_addon("別アドオン")
        other_category = self.db.add_category(other_addon.id, "よそ")
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        with self.assertRaises(ValueError):
            self.db.update_song(song.id, category_id=other_category)


if __name__ == "__main__":
    unittest.main()
