# -*- coding: utf-8 -*-
"""生成処理（FR-5、FR-6、FR-8、7-2、7-5、7-6、8-1〜8-4）の検証。"""

import json
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import IsolatedTestCase, ToolTestCase

from bgm_tool import builder, paths


class BuilderTestCase(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("マイBGM")
        self.category = self.db.add_category(self.addon.id, "戦闘")

    def generate(self, output_dir=None):
        addon = self.db.load_addon(self.addon.id)
        return builder.generate(self.db, addon, output_dir or self.output_dir)

    @staticmethod
    def read_member(mcaddon: Path, name: str) -> str:
        with zipfile.ZipFile(mcaddon) as archive:
            return archive.read(name).decode("utf-8")

    @staticmethod
    def members(mcaddon: Path):
        with zipfile.ZipFile(mcaddon) as archive:
            return set(archive.namelist())


class GenerateTest(BuilderTestCase):
    def test_ac1_new_project_produces_a_valid_mcaddon(self):
        self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        result = self.generate()

        self.assertTrue(result.mcaddon_path.is_file())
        self.assertEqual(result.mcaddon_path.name, "マイBGM.mcaddon")
        self.assertEqual(result.version, (1, 0, 0))
        self.assertEqual(result.included_songs, 1)
        self.assertEqual(result.warnings, [])

        members = self.members(result.mcaddon_path)
        for required in (
            "BgmJukeboxBP/manifest.json",
            "BgmJukeboxBP/blocks/bgm_jukebox.json",
            "BgmJukeboxBP/scripts/main.js",
            "BgmJukeboxBP/scripts/data/catalog_data.js",
            "BgmJukeboxBP/data/bgm_catalog.json",
            "BgmJukeboxRP/manifest.json",
            "BgmJukeboxRP/blocks.json",
            "BgmJukeboxRP/models/blocks/bgm_jukebox.geo.json",
            "BgmJukeboxRP/textures/blocks/bgmjb_jukebox.png",
            "BgmJukeboxRP/sounds/sound_definitions.json",
            "BgmJukeboxRP/sounds/bgm/battle.ogg",
        ):
            self.assertIn(required, members, required)

    def test_the_remote_is_included_in_the_generated_addon(self):
        """リモコン一式がテンプレート同期から漏れていないこと。

        BP のアイテム定義・レシピ・スクリプトと、RP のアイコンとアトラスは
        どれか 1 つ欠けるだけで「アイテムが出ない」「アイコンが市松模様」に
        なるので、生成物の中身として押さえておく。
        """
        self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        members = self.members(self.generate().mcaddon_path)

        for required in (
            "BgmJukeboxBP/items/bgm_remote.json",
            "BgmJukeboxBP/recipes/bgm_remote.json",
            "BgmJukeboxBP/scripts/remote.js",
            "BgmJukeboxRP/textures/item_texture.json",
            "BgmJukeboxRP/textures/items/bgmjb_remote.png",
        ):
            self.assertIn(required, members, required)

    def test_the_speaker_and_disc_are_included_in_the_generated_addon(self):
        """スピーカーとBGMディスク一式がテンプレート同期から漏れていないこと。

        リモコンと同じ理由。定義・レシピ・テクスチャはどれか 1 つ欠けても
        生成そのものは成功してしまい、実機で「置けない」「アイコンが市松模様」
        として出る。見た目のバリエーションのテクスチャも、欠けると style を
        変えた瞬間に市松模様になるだけでエラーが出ないので一緒に見る。
        """
        self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        members = self.members(self.generate().mcaddon_path)

        for required in (
            "BgmJukeboxBP/blocks/bgm_speaker.json",
            "BgmJukeboxBP/recipes/bgm_speaker.json",
            "BgmJukeboxRP/textures/blocks/bgmjb_speaker.png",
            "BgmJukeboxBP/items/bgm_disc.json",
            "BgmJukeboxBP/recipes/bgm_disc.json",
            "BgmJukeboxBP/scripts/disc.js",
            "BgmJukeboxRP/textures/items/bgmjb_disc.png",
            "BgmJukeboxRP/textures/blocks/bgmjb_jukebox_dark.png",
            "BgmJukeboxRP/textures/blocks/bgmjb_jukebox_light.png",
            "BgmJukeboxRP/textures/blocks/bgmjb_jukebox_brass.png",
        ):
            self.assertIn(required, members, required)

    def test_the_area_jingle_broadcaster_and_label_are_included(self):
        """エリア標・ジングル装置・拡声器・曲名表示が同期から漏れていないこと。

        曲名表示はこのアドオンで初めてのエンティティで、**BP の定義だけあって
        RP の client_entity が無いと「召喚は成功するのに何も出ない・ログにも
        エラーが出ない」** という一番気づきにくい壊れ方をする。だから両側を見る。
        """
        self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        members = self.members(self.generate().mcaddon_path)

        for required in (
            "BgmJukeboxBP/blocks/bgm_area.json",
            "BgmJukeboxBP/recipes/bgm_area.json",
            "BgmJukeboxRP/textures/blocks/bgmjb_area.png",
            "BgmJukeboxBP/blocks/bgm_jingle.json",
            "BgmJukeboxBP/recipes/bgm_jingle.json",
            "BgmJukeboxRP/textures/blocks/bgmjb_jingle.png",
            "BgmJukeboxBP/blocks/bgm_broadcaster.json",
            "BgmJukeboxBP/recipes/bgm_broadcaster.json",
            "BgmJukeboxRP/textures/blocks/bgmjb_broadcaster.png",
            "BgmJukeboxBP/entities/bgm_label.json",
            "BgmJukeboxRP/entity/bgm_label.entity.json",
            "BgmJukeboxRP/models/entity/bgm_label.geo.json",
            "BgmJukeboxRP/textures/entity/bgmjb_blank.png",
        ):
            self.assertIn(required, members, required)

    def test_ac3_audio_is_ogg_inside_the_resource_pack(self):
        self.add_song(self.addon, self.category, "曲", "track.mp3")
        result = self.generate()
        oggs = [m for m in self.members(result.mcaddon_path) if m.startswith("BgmJukeboxRP/sounds/bgm/")]
        self.assertEqual(oggs, ["BgmJukeboxRP/sounds/bgm/track.ogg"])

    def test_catalog_matches_the_addon_schema(self):
        self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3", loop=True, volume=0.5)
        result = self.generate()

        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        self.assertEqual(len(catalog["categories"]), 1)
        category = catalog["categories"][0]
        self.assertEqual(category["display_name"], "戦闘")
        song = category["songs"][0]
        self.assertEqual(song["display_name"], "戦闘曲")
        self.assertEqual(song["sound_event"], "bgmjb.battle")
        self.assertTrue(song["loop"])
        self.assertGreater(song["duration_seconds"], 0)
        # 音量は .ogg 側に焼き込むので、カタログには常に 1 が入る
        # （/playsound の音量引数は到達距離も決めてしまうため。test_improvements.py 参照）
        self.assertEqual(song["volume"], 1)

    def test_7_2_every_sound_event_is_defined(self):
        self.add_song(self.addon, self.category, "曲A", "a.mp3")
        self.add_song(self.addon, self.category, "曲B", "b.mp3")
        result = self.generate()

        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        definitions = json.loads(
            self.read_member(result.mcaddon_path, "BgmJukeboxRP/sounds/sound_definitions.json")
        )["sound_definitions"]

        # カタログが直接指すのは 100% 用の 2 つ。音量段階ぶんはそこから派生する。
        referenced = set()
        for c in catalog["categories"]:
            for s in c["songs"]:
                referenced.add(s["sound_event"])
                referenced.add(s["solo_sound_event"])
        self.assertTrue(referenced <= set(definitions), referenced - set(definitions))

        expected = set(referenced)
        for base in referenced:
            for percent in builder.volume_percents(1):
                expected.add(f"{base}.v{percent}")
        self.assertEqual(set(definitions), expected)

        for name, definition in definitions.items():
            # music カテゴリにすると 2D 再生になり距離減衰も音量も効かなくなる
            self.assertEqual(definition["category"], "record")
            self.assertTrue(definition["sounds"][0]["stream"])

    def test_solo_sound_event_is_non_positional(self):
        """個人BGM型は距離で音量が変わってはいけない。"""
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()

        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        definitions = json.loads(
            self.read_member(result.mcaddon_path, "BgmJukeboxRP/sounds/sound_definitions.json")
        )["sound_definitions"]

        song = catalog["categories"][0]["songs"][0]
        self.assertEqual(song["sound_event"], "bgmjb.a")
        self.assertEqual(song["solo_sound_event"], "bgmjb.a.solo")

        positional = definitions["bgmjb.a"]
        solo = definitions["bgmjb.a.solo"]

        # ジュークボックス型は位置あり（距離減衰が要る）
        self.assertNotIn("is3D", positional["sounds"][0])
        self.assertNotIn("min_distance", positional)

        # 個人BGM型は非位置。効かない環境向けに最大音量の距離も広げてある
        self.assertFalse(solo["sounds"][0]["is3D"])
        self.assertGreater(solo["min_distance"], 1000)

        # 同じ .ogg を指すので容量は増えない
        self.assertEqual(solo["sounds"][0]["name"], positional["sounds"][0]["name"])

    def test_extra_events_do_not_add_audio_files(self):
        """モードぶん・音量段階ぶんのイベントは同じ .ogg を指す。"""
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        oggs = [m for m in self.members(result.mcaddon_path) if m.endswith(".ogg")]
        self.assertEqual(oggs, ["BgmJukeboxRP/sounds/bgm/a.ogg"])

    def test_volume_variants_scale_the_definition_volume(self):
        """`/playsound` の音量引数は距離を決めるだけなので、音量は定義側で持つ。"""
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        definitions = json.loads(
            self.read_member(result.mcaddon_path, "BgmJukeboxRP/sounds/sound_definitions.json")
        )["sound_definitions"]

        self.assertEqual(definitions["bgmjb.a"]["sounds"][0]["volume"], 1.0)
        for percent in builder.volume_percents(1):
            self.assertAlmostEqual(
                definitions[f"bgmjb.a.v{percent}"]["sounds"][0]["volume"], percent / 100
            )

        # 個人BGM側も同じ段階があり、すべて非位置
        for percent in builder.volume_percents(1):
            solo = definitions[f"bgmjb.a.solo.v{percent}"]
            self.assertFalse(solo["sounds"][0]["is3D"])
            self.assertAlmostEqual(solo["sounds"][0]["volume"], percent / 100)

    def test_volume_steps_default_to_one_percent(self):
        self.assertEqual(self.db.load_addon(self.addon.id).volume_step, "fine")
        self.assertEqual(builder.volume_percents(1)[:3], (1, 2, 3))
        self.assertEqual(len(builder.volume_percents(1)), 99, "1〜99% + 素の 100%")

    def test_volume_step_can_be_made_coarser(self):
        """1% 刻みは 1 曲あたり 200 イベントになる。重ければ粗くできること。"""
        self.assertEqual(builder.volume_percents(10), (10, 20, 30, 40, 50, 60, 70, 80, 90))
        self.assertEqual(len(builder.volume_percents(5)), 19)

        self.add_song(self.addon, self.category, "曲", "a.mp3")
        self.db.set_audio_options(
            self.addon.id, normalize_loudness=False, mono=True, volume_step="coarse"
        )
        result = self.generate()
        definitions = json.loads(
            self.read_member(result.mcaddon_path, "BgmJukeboxRP/sounds/sound_definitions.json")
        )["sound_definitions"]

        self.assertIn("bgmjb.a.v50", definitions)
        self.assertNotIn("bgmjb.a.v47", definitions, "粗い設定では中間の段階を作らない")
        self.assertEqual(len(definitions), 2 * 10, "2 モード × 10 段階")

    def test_one_percent_steps_cover_every_level(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        definitions = json.loads(
            self.read_member(result.mcaddon_path, "BgmJukeboxRP/sounds/sound_definitions.json")
        )["sound_definitions"]

        self.assertEqual(len(definitions), 2 * 100, "2 モード × 100 段階")
        for percent in (1, 33, 47, 99):
            self.assertAlmostEqual(
                definitions[f"bgmjb.a.v{percent}"]["sounds"][0]["volume"], percent / 100
            )

    def test_invalid_volume_step_is_rejected(self):
        with self.assertRaises(ValueError):
            self.db.set_audio_options(
                self.addon.id, normalize_loudness=False, mono=True, volume_step="ultra"
            )

    def test_catalog_module_is_generated_for_the_script_runtime(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        module = self.read_member(result.mcaddon_path, "BgmJukeboxBP/scripts/data/catalog_data.js")
        self.assertIn("export const CATALOG =", module)
        self.assertIn("export const SOUND_EVENTS =", module)
        self.assertIn("bgmjb.a", module)

    def test_empty_categories_are_dropped_from_the_catalog(self):
        self.db.add_category(self.addon.id, "空っぽ")
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        self.assertEqual([c["display_name"] for c in catalog["categories"]], ["戦闘"])

    def test_order_is_preserved(self):
        second_category = self.db.add_category(self.addon.id, "街")
        self.add_song(self.addon, self.category, "曲1", "a.mp3")
        self.add_song(self.addon, self.category, "曲2", "b.mp3")
        self.add_song(self.addon, second_category, "曲3", "c.mp3")
        result = self.generate()

        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        self.assertEqual([c["display_name"] for c in catalog["categories"]], ["戦闘", "街"])
        self.assertEqual([s["display_name"] for s in catalog["categories"][0]["songs"]], ["曲1", "曲2"])


class VersionTest(BuilderTestCase):
    def test_ac2_regeneration_keeps_uuids_and_bumps_patch(self):
        self.add_song(self.addon, self.category, "曲1", "a.mp3")
        first = self.generate()
        first_manifest = json.loads(self.read_member(first.mcaddon_path, "BgmJukeboxBP/manifest.json"))

        self.add_song(self.db.load_addon(self.addon.id), self.category, "曲2", "b.mp3")
        second = self.generate()
        second_manifest = json.loads(self.read_member(second.mcaddon_path, "BgmJukeboxBP/manifest.json"))

        self.assertEqual(first.version, (1, 0, 0))
        self.assertEqual(second.version, (1, 0, 1))
        self.assertEqual(first_manifest["header"]["uuid"], second_manifest["header"]["uuid"])
        self.assertEqual(
            [m["uuid"] for m in first_manifest["modules"]],
            [m["uuid"] for m in second_manifest["modules"]],
        )
        self.assertEqual(second_manifest["header"]["version"], [1, 0, 1])
        for module in second_manifest["modules"]:
            self.assertEqual(module["version"], [1, 0, 1])

    def test_8_1_uuids_come_from_the_database(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        addon = self.db.load_addon(self.addon.id)

        bp = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/manifest.json"))
        rp = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxRP/manifest.json"))
        self.assertEqual(bp["header"]["uuid"], addon.bp_header_uuid)
        self.assertEqual(rp["header"]["uuid"], addon.rp_header_uuid)
        script = next(m for m in bp["modules"] if m["type"] == "script")
        data = next(m for m in bp["modules"] if m["type"] == "data")
        self.assertEqual(script["uuid"], addon.bp_script_uuid)
        self.assertEqual(data["uuid"], addon.bp_module_uuid)
        dependency = next(d for d in bp["dependencies"] if "uuid" in d)
        self.assertEqual(dependency["uuid"], addon.rp_header_uuid)

    def test_min_engine_version_comes_from_the_template(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        bp = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/manifest.json"))
        template = json.loads(
            (paths.template_dir() / "BgmJukeboxBP" / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(bp["header"]["min_engine_version"], template["header"]["min_engine_version"])
        self.assertEqual(
            [d.get("module_name") for d in bp["dependencies"]],
            [d.get("module_name") for d in template["dependencies"]],
        )

    def test_pack_name_carries_the_addon_name_and_version(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        result = self.generate()
        lang = self.read_member(result.mcaddon_path, "BgmJukeboxBP/texts/ja_JP.lang")
        self.assertIn("pack.name=マイBGM BP v1.0.0", lang)

        rp_lang = self.read_member(result.mcaddon_path, "BgmJukeboxRP/texts/ja_JP.lang")
        self.assertIn("pack.name=マイBGM RP v1.0.0", rp_lang)
        # ブロック名の翻訳キーはテンプレートのまま残っていること
        self.assertIn("tile.bgmjb:bgm_jukebox.name=", rp_lang)

    def test_failed_generation_does_not_bump_the_version(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        with mock.patch.object(builder.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(builder.GenerateError):
                self.generate()
        self.assertEqual(self.db.load_addon(self.addon.id).next_version(), (1, 0, 0))


class FailureTest(BuilderTestCase):
    def test_ac6_no_category_refuses_to_generate(self):
        self.db.delete_category(self.category)
        with self.assertRaises(builder.GenerateError) as ctx:
            self.generate()
        self.assertIn("カテゴリ", str(ctx.exception))
        self.assertFalse(self.output_dir.exists() and any(self.output_dir.iterdir()))

    def test_ac5_broken_file_is_skipped_and_the_rest_still_build(self):
        self.add_song(self.addon, self.category, "曲1", "a.mp3")
        broken = self.add_song(self.addon, self.category, "壊れた曲", "b.mp3")
        self.add_song(self.addon, self.category, "曲3", "c.mp3")

        # 保管済みの .ogg と元ファイルの両方を壊す
        addon = self.db.load_addon(self.addon.id)
        managed = paths.project_audio_dir(addon.id, addon.slug) / f"{broken.slug}.ogg"
        managed.write_bytes(b"BROKEN")
        Path(broken.source_file_path).write_bytes(b"BROKEN")

        result = self.generate()
        self.assertEqual(result.included_songs, 2)
        self.assertEqual(result.skipped_songs, 1)
        self.assertTrue(any("壊れた曲" in w for w in result.warnings))

        catalog = json.loads(self.read_member(result.mcaddon_path, "BgmJukeboxBP/data/bgm_catalog.json"))
        names = [s["display_name"] for s in catalog["categories"][0]["songs"]]
        self.assertEqual(names, ["曲1", "曲3"])

        members = self.members(result.mcaddon_path)
        self.assertNotIn(f"BgmJukeboxRP/sounds/bgm/{broken.slug}.ogg", members)

    def test_8_2_missing_source_is_reported_not_silently_skipped(self):
        self.add_song(self.addon, self.category, "曲1", "a.mp3")
        lost = self.add_song(self.addon, self.category, "行方不明", "b.mp3")

        addon = self.db.load_addon(self.addon.id)
        (paths.project_audio_dir(addon.id, addon.slug) / f"{lost.slug}.ogg").unlink()
        Path(lost.source_file_path).unlink()

        result = self.generate()
        self.assertEqual(result.skipped_songs, 1)
        self.assertTrue(any("見つかりません" in w and "行方不明" in w for w in result.warnings))
        self.assertTrue(any("選び直" in w for w in result.warnings))

    def test_missing_managed_file_is_rebuilt_from_the_source(self):
        song = self.add_song(self.addon, self.category, "曲", "a.mp3")
        addon = self.db.load_addon(self.addon.id)
        (paths.project_audio_dir(addon.id, addon.slug) / f"{song.slug}.ogg").unlink()

        result = self.generate()
        self.assertEqual(result.included_songs, 1)
        self.assertEqual(result.warnings, [])

    def test_ac7_write_error_leaves_nothing_behind(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        with mock.patch.object(builder.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(builder.GenerateError):
                self.generate()
        leftovers = list(self.output_dir.glob("*"))
        self.assertEqual(leftovers, [], f"出力先に残骸があります: {leftovers}")

    def test_7_6_temp_folder_is_always_removed(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        before = set(Path(builder.tempfile.gettempdir()).glob("bgmjb_build_*"))
        with mock.patch.object(builder.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(builder.GenerateError):
                self.generate()
        after = set(Path(builder.tempfile.gettempdir()).glob("bgmjb_build_*"))
        self.assertEqual(before, after)

    def test_8_3_over_the_limit_refuses_to_generate(self):
        for index in range(builder.MAX_SONGS_PER_CATEGORY + 1):
            self.db.conn.execute(
                """
                INSERT INTO songs (category_id, display_name, source_file_path, slug,
                                   sound_event_id, duration_seconds, loop, volume, sort_order)
                VALUES (?, ?, ?, ?, ?, 10, 0, 1.0, ?)
                """,
                (self.category, f"曲{index}", "x.mp3", f"s{index}", f"bgmjb.s{index}", index),
            )
        self.db.conn.commit()
        with self.assertRaises(builder.GenerateError) as ctx:
            self.generate()
        self.assertIn("上限", str(ctx.exception))

    def test_unwritable_output_dir_is_reported(self):
        self.add_song(self.addon, self.category, "曲", "a.mp3")
        blocked = self.tmp / "blocked"
        blocked.write_text("これはフォルダではなくファイル", encoding="utf-8")
        with self.assertRaises(builder.GenerateError) as ctx:
            self.generate(output_dir=blocked)
        self.assertIn("書き込めません", str(ctx.exception))


class FilenameTest(IsolatedTestCase):
    def test_invalid_characters_are_replaced(self):
        self.assertEqual(builder.safe_filename('a/b:c*d?'), "a_b_c_d_")
        self.assertEqual(builder.safe_filename('曲/集'), "曲_集")
        self.assertEqual(builder.safe_filename("  "), "bgm_addon")
        self.assertEqual(builder.safe_filename("マイBGM"), "マイBGM")


if __name__ == "__main__":
    unittest.main()
