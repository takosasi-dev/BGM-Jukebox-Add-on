package com.takosasi.bgmjukeboxtool.core.catalog

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class CatalogBuilderTest {
    private val battle = CatalogSongInput(
        slug = "battle01",
        displayName = "戦闘テーマ",
        soundEventId = "bgmjb.battle01",
        durationSeconds = 90.0,
        loop = true,
    )
    private val intro = CatalogSongInput(
        slug = "intro01",
        displayName = "イントロ",
        soundEventId = "bgmjb.intro01",
        durationSeconds = 12.5,
        loop = false,
    )

    @Test
    fun `builds one category with two songs in schema shape`() {
        val result = CatalogBuilder.build(
            listOf(CatalogCategoryInput("battle", "戦闘", listOf(battle, intro)))
        )

        @Suppress("UNCHECKED_CAST")
        val categories = result["categories"] as List<Map<String, Any?>>
        assertEquals(1, categories.size)

        val category = categories[0]
        assertEquals("battle", category["id"])
        assertEquals("戦闘", category["display_name"])

        @Suppress("UNCHECKED_CAST")
        val songs = category["songs"] as List<Map<String, Any?>>
        assertEquals(2, songs.size)

        val battleOut = songs[0]
        assertEquals("battle01", battleOut["id"])
        assertEquals("戦闘テーマ", battleOut["display_name"])
        assertEquals("bgmjb.battle01", battleOut["sound_event"])
        assertEquals("bgmjb.battle01.solo", battleOut["solo_sound_event"])
        assertEquals(90.0, battleOut["duration_seconds"])
        assertEquals(true, battleOut["loop"])
        // volume is always the literal 1, never the song's actual volume
        // (per-song volume is baked into the audio during encode, not repeated here).
        assertEquals(1, battleOut["volume"])

        val introOut = songs[1]
        assertEquals(false, introOut["loop"])
    }

    @Test
    fun `omits a category that ends up with zero songs`() {
        val result = CatalogBuilder.build(
            listOf(
                CatalogCategoryInput("battle", "戦闘", listOf(battle)),
                CatalogCategoryInput("empty", "空カテゴリ", emptyList()),
            )
        )

        @Suppress("UNCHECKED_CAST")
        val categories = result["categories"] as List<Map<String, Any?>>
        assertEquals(1, categories.size)
        assertEquals("battle", categories[0]["id"])
        assertTrue(categories.none { it["id"] == "empty" })
    }

    @Test
    fun `empty input yields empty categories list`() {
        val result = CatalogBuilder.build(emptyList())
        assertEquals(emptyList<Any?>(), result["categories"])
    }
}
