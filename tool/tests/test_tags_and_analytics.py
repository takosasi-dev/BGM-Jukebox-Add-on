# -*- coding: utf-8 -*-
"""タグ・全体の集計（ラウドネスの分布とサイズの内訳）・変更履歴・雛形。"""

from __future__ import annotations

import unittest

from helpers import IsolatedTestCase, ToolTestCase

from bgm_tool import analytics, builder, effects, equalizer, snapshots, tags, templates_store


class TagsTest(IsolatedTestCase):
    def test_カンマで区切って読む(self):
        self.assertEqual(tags.parse("戦闘,静か"), ("戦闘", "静か"))
        self.assertEqual(tags.parse("戦闘、静か"), ("戦闘", "静か"), "全角の読点も区切る")
        self.assertEqual(tags.parse("戦闘，静か"), ("戦闘", "静か"))

    def test_空白では区切らない(self):
        # 「静かな 夜」のような 1 語を割ってしまうため。
        self.assertEqual(tags.parse("静かな 夜"), ("静かな 夜",))

    def test_同じタグは畳む_大文字小文字は区別しない(self):
        self.assertEqual(tags.parse("Battle,battle,BATTLE"), ("Battle",))

    def test_前後の空白を落とす_連続する空白は畳む(self):
        self.assertEqual(tags.parse("  戦闘  ,  夜   の  曲 "), ("戦闘", "夜 の 曲"))

    def test_長すぎるタグは切る(self):
        long_tag = "あ" * 50
        self.assertEqual(len(tags.parse(long_tag)[0]), tags.MAX_TAG_LENGTH)

    def test_数を超えたぶんは落とす(self):
        many = ",".join(f"t{i}" for i in range(30))
        self.assertEqual(len(tags.parse(many)), tags.MAX_TAGS_PER_SONG)

    def test_壊れた値でも落ちない(self):
        for value in ("", None, 123, ",,,", "　"):
            self.assertEqual(tags.parse(value), ())

    def test_保存と読み込みが往復する(self):
        self.assertEqual(tags.parse(tags.dump(["戦闘", "静か"])), ("戦闘", "静か"))
        self.assertEqual(tags.dump([]), "", "付いていなければ空文字")

    def test_絞り込みはすべて持つ曲だけを通す(self):
        self.assertTrue(tags.matches(("戦闘", "夜"), ["戦闘"]))
        self.assertTrue(tags.matches(("戦闘", "夜"), ["戦闘", "夜"]))
        self.assertFalse(tags.matches(("戦闘",), ["戦闘", "夜"]))
        self.assertTrue(tags.matches(("戦闘",), ["戦闘", "夜"], match_all=False))

    def test_絞っていなければ全部通す(self):
        self.assertTrue(tags.matches((), []))
        self.assertTrue(tags.matches(("戦闘",), []))
        self.assertTrue(tags.matches((), ["  "]), "空白だけの指定は絞り込みではない")

    def test_大文字小文字を無視して絞る(self):
        self.assertTrue(tags.matches(("Battle",), ["battle"]))

    def test_使われているタグを多い順に数える(self):
        class _Song:
            def __init__(self, song_tags):
                self.tags = song_tags

        songs = [_Song(("戦闘", "夜")), _Song(("戦闘",)), _Song(("Battle",)), _Song(())]
        # 「戦闘」2 件、「Battle」1 件（別物）、「夜」1 件。同数は名前順。
        self.assertEqual(tags.collect(songs), (("戦闘", 2), ("Battle", 1), ("夜", 1)))


class SongTagsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("タグ")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")

    def test_保存したタグが読み直しても残る(self):
        self.db.set_song_tags(self.song.id, ["戦闘", "ループ向き"])
        self.assertEqual(self.db.get_song(self.song.id).tags, ("戦闘", "ループ向き"))

    def test_足す_外す(self):
        self.db.add_song_tag(self.song.id, "戦闘")
        self.db.add_song_tag(self.song.id, "戦闘")  # 二重には入らない
        self.assertEqual(self.db.get_song(self.song.id).tags, ("戦闘",))
        self.db.remove_song_tag(self.song.id, "戦闘")
        self.assertEqual(self.db.get_song(self.song.id).tags, ())

    def test_タグはパックの中身に影響しない(self):
        # タグはゲームに出ない。作り直しの鍵にも入れない
        # （タグを付け替えるたびに全曲を作り直すのは無駄）。
        addon = self.db.load_addon(self.addon.id)
        before = builder.build_key(addon, self.db.get_song(self.song.id))
        self.db.set_song_tags(self.song.id, ["戦闘"])
        addon = self.db.load_addon(self.addon.id)
        self.assertEqual(before, builder.build_key(addon, self.db.get_song(self.song.id)))

    def test_複製はタグも引き継ぐ(self):
        self.db.set_song_tags(self.song.id, ["戦闘"])
        self.assertEqual(self.db.duplicate_song(self.song.id).tags, ("戦闘",))

    def test_アドオン全体のタグを数えられる(self):
        other = self.add_song(self.addon, self.category, "街の曲", "town.mp3")
        self.db.set_song_tags(self.song.id, ["戦闘", "夜"])
        self.db.set_song_tags(other.id, ["戦闘"])
        self.assertEqual(self.db.all_tags(self.addon.id), (("戦闘", 2), ("夜", 1)))


class LoudnessDistributionTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("分布")
        self.category = self.db.add_category(self.addon.id, "BGM")

    def _song_with(self, name: str, lufs):
        song = self.add_song(self.addon, self.category, name, f"{name}.mp3")
        if lufs is not None:
            self.db.set_song_loudness(song.id, lufs, "key")
        return song

    def test_測っていなければ空(self):
        self._song_with("未測定", None)
        result = analytics.loudness_distribution(self.db.load_addon(self.addon.id))
        self.assertEqual(result.bins, ())
        self.assertEqual(result.measured, 0)
        self.assertEqual(result.unmeasured, 1)

    def test_測った曲だけを桶に入れる(self):
        self._song_with("普通", -16.0)
        self._song_with("静か", -26.0)
        self._song_with("未測定", None)
        result = analytics.loudness_distribution(self.db.load_addon(self.addon.id))
        self.assertEqual(result.measured, 2)
        self.assertEqual(result.unmeasured, 1)
        self.assertEqual(sum(b.count for b in result.bins), 2, "未測定を混ぜていない")

    def test_中央値とばらつきを出す(self):
        for name, lufs in (("a", -14.0), ("b", -16.0), ("c", -24.0)):
            self._song_with(name, lufs)
        result = analytics.loudness_distribution(self.db.load_addon(self.addon.id))
        self.assertAlmostEqual(result.median, -16.0)
        self.assertAlmostEqual(result.spread, 8.0)
        self.assertEqual(result.quietest.display_name, "c")
        self.assertEqual(result.loudest.display_name, "a")

    def test_範囲の外は端の桶へ寄せる(self):
        self._song_with("極端に静か", -60.0)
        self._song_with("極端に大きい", -1.0)
        result = analytics.loudness_distribution(self.db.load_addon(self.addon.id))
        self.assertEqual(result.bins[0].count, 1, "下限より外は一番左の桶")
        self.assertEqual(result.bins[-1].count, 1, "上限より外は一番右の桶")
        self.assertEqual(sum(b.count for b in result.bins), 2, "取りこぼしていない")

    def test_曲が無くても落ちない(self):
        result = analytics.loudness_distribution(self.db.load_addon(self.addon.id))
        self.assertEqual(result.total, 0)
        self.assertEqual(result.peak_count, 0)


class SizeBreakdownTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("サイズ")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.short = self.add_song(
            self.addon, self.category, "短い曲", "short.mp3", duration_seconds=30.0
        )
        self.long = self.add_song(
            self.addon, self.category, "長い曲", "long.mp3", duration_seconds=300.0
        )

    def test_大きい順に並ぶ(self):
        breakdown = analytics.size_breakdown(self.db.load_addon(self.addon.id))
        self.assertEqual([row.song.display_name for row in breakdown.rows], ["長い曲", "短い曲"])

    def test_作っていない曲は見込みになる(self):
        breakdown = analytics.size_breakdown(self.db.load_addon(self.addon.id))
        self.assertTrue(all(not row.measured for row in breakdown.rows))
        self.assertGreater(breakdown.songs_total, 0)

    def test_合計は見積りと食い違わない(self):
        # 内訳を足しても合計にならない、が起きないようにする。
        addon = self.db.load_addon(self.addon.id)
        breakdown = analytics.size_breakdown(addon)
        estimate = builder.estimate_pack(addon)
        self.assertEqual(breakdown.songs_total, estimate.measured + estimate.predicted)
        self.assertEqual(breakdown.overhead, estimate.overhead)

    def test_割合は合計に対する比(self):
        breakdown = analytics.size_breakdown(self.db.load_addon(self.addon.id))
        total = sum(breakdown.share(row) for row in breakdown.rows)
        self.assertLessEqual(total, 1.0 + 1e-9)
        self.assertGreater(total, 0.0)

    def test_上位だけ取り出せる(self):
        breakdown = analytics.size_breakdown(self.db.load_addon(self.addon.id))
        self.assertEqual(len(breakdown.top(1)), 1)
        self.assertEqual(breakdown.top(1)[0].song.display_name, "長い曲")


class SnapshotsTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("履歴")
        self.category = self.db.add_category(self.addon.id, "BGM")
        self.song = self.add_song(self.addon, self.category, "戦闘曲", "battle.mp3")
        self.addon = self.db.load_addon(self.addon.id)

    def test_控えて読み直せる(self):
        self.assertIsNotNone(snapshots.save(self.addon, "テスト"))
        entries = snapshots.listing(self.addon.id)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1]["label"], "テスト")

    def test_変えていなければ差分は空(self):
        snapshots.save(self.addon, "前")
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertTrue(diff.is_empty)

    def test_EQを変えると差分に出る(self):
        snapshots.save(self.addon, "前")
        self.db.set_song_equalizer(self.song.id, equalizer.Equalizer(highpass=80))
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertEqual(len(diff.changed), 1)
        self.assertIn("イコライザ", diff.changed[0].fields)

    def test_エフェクトとタグも差分に出る(self):
        snapshots.save(self.addon, "前")
        self.db.set_song_effects(self.song.id, effects.Effects().add_node("compress", amount=50))
        self.db.set_song_tags(self.song.id, ["戦闘"])
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertIn("エフェクト", diff.changed[0].fields)
        self.assertIn("タグ", diff.changed[0].fields)

    def test_増えた曲と消えた曲が分かる(self):
        snapshots.save(self.addon, "前")
        added = self.add_song(self.addon, self.category, "新しい曲", "new.mp3")
        self.db.delete_song(self.song.id)
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertEqual(diff.added, ["新しい曲"])
        self.assertEqual(diff.removed, ["戦闘曲"])

    def test_名前を変えただけなら_変わった曲として出る(self):
        # 曲は id で突き合わせるので、「消えて増えた」にはならない。
        snapshots.save(self.addon, "前")
        self.db.update_song(self.song.id, display_name="改名した曲")
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertEqual(diff.added, [])
        self.assertEqual(diff.removed, [])
        self.assertEqual(len(diff.changed), 1)
        self.assertIn("曲名", diff.changed[0].fields)

    def test_プロジェクト全体の設定も比べる(self):
        snapshots.save(self.addon, "前")
        self.db.set_audio_options(self.addon.id, True, True)
        diff = snapshots.diff_against_latest(self.db.load_addon(self.addon.id))
        self.assertIn("音量をそろえる", diff.project_fields)

    def test_控えが無ければ差分も出ない(self):
        self.assertIsNone(snapshots.diff_against_latest(self.addon))

    def test_古い控えは落とす(self):
        for index in range(snapshots.KEEP + 5):
            snapshots.save(self.addon, f"{index}")
        self.assertLessEqual(len(snapshots.listing(self.addon.id)), snapshots.KEEP)


class ProjectTemplateTest(ToolTestCase):
    def setUp(self):
        super().setUp()
        self.addon = self.make_addon("雛形")
        self.battle = self.db.add_category(self.addon.id, "戦闘")
        self.town = self.db.add_category(self.addon.id, "街")
        song = self.add_song(self.addon, self.battle, "戦闘曲", "battle.mp3")
        self.db.set_song_tags(song.id, ["戦闘", "ループ向き"])
        self.db.set_audio_options(
            self.addon.id, True, False, audio_quality="high", trim_silence=True
        )
        self.addon = self.db.load_addon(self.addon.id)

    def test_今のプロジェクトから作れる_曲は入らない(self):
        template = templates_store.from_addon(self.addon, "うちの構成")
        self.assertEqual(template.categories, ("戦闘", "街"))
        self.assertTrue(template.normalize_loudness)
        self.assertFalse(template.mono)
        self.assertEqual(template.audio_quality, "high")
        self.assertTrue(template.trim_silence)
        # よく使うタグの候補は `tags.collect` の順（多い順、同数なら名前順）。
        self.assertEqual(set(template.tags), {"戦闘", "ループ向き"})
        self.assertFalse(hasattr(template, "songs"), "曲は持たない")

    def test_保存して読み直せる(self):
        templates_store.save(templates_store.from_addon(self.addon, "うちの構成"))
        items = templates_store.listing()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].name, "うちの構成")
        self.assertEqual(items[0].categories, ("戦闘", "街"))

    def test_同じ名前は上書きする(self):
        templates_store.save(templates_store.from_addon(self.addon, "同名"))
        template = templates_store.from_addon(self.addon, "同名")
        templates_store.save(template)
        self.assertEqual(len(templates_store.listing()), 1)

    def test_名前が空なら拒否(self):
        with self.assertRaises(ValueError):
            templates_store.save(templates_store.from_addon(self.addon, "  "))

    def test_削除できる(self):
        templates_store.save(templates_store.from_addon(self.addon, "消す"))
        self.assertTrue(templates_store.delete("消す"))
        self.assertEqual(templates_store.listing(), [])
        self.assertFalse(templates_store.delete("消す"), "無いものは False")

    def test_適用すると足りないカテゴリだけ作る(self):
        template = templates_store.from_addon(self.addon, "うちの構成")
        other = self.make_addon("別プロジェクト")
        self.db.add_category(other.id, "戦闘")  # 片方は既にある
        other = self.db.load_addon(other.id)

        report = templates_store.apply(self.db, other, template)
        self.assertEqual(report.created_categories, ["街"])
        self.assertEqual(report.skipped_categories, ["戦闘"])

        applied = self.db.load_addon(other.id)
        self.assertEqual([c.name for c in applied.categories], ["戦闘", "街"])
        self.assertTrue(applied.normalize_loudness)
        self.assertEqual(applied.audio_quality, "high")

    def test_適用しても曲は触らない(self):
        template = templates_store.from_addon(self.addon, "うちの構成")
        before = self.db.load_addon(self.addon.id).song_count()
        templates_store.apply(self.db, self.db.load_addon(self.addon.id), template)
        self.assertEqual(self.db.load_addon(self.addon.id).song_count(), before)

    def test_壊れた値でも読める(self):
        # **文字列を渡されても 1 文字ずつのカテゴリにしない**（実際にそうなっていた）。
        broken = templates_store.ProjectTemplate.from_dict({"categories": "文字列", "mono": "はい"})
        self.assertEqual(broken.categories, ())
        self.assertEqual(broken.name, "名前のない雛形")
        self.assertEqual(
            templates_store.ProjectTemplate.from_dict({"tags": "戦闘"}).tags, ()
        )
        self.assertEqual(templates_store.ProjectTemplate.from_dict(None).categories, ())

    def test_上限を超えたら断る(self):
        for index in range(templates_store.MAX_TEMPLATES):
            templates_store.save(templates_store.from_addon(self.addon, f"雛形{index}"))
        with self.assertRaises(ValueError):
            templates_store.save(templates_store.from_addon(self.addon, "あふれる"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
