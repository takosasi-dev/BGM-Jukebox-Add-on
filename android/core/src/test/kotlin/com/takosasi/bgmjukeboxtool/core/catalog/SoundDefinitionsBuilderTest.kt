package com.takosasi.bgmjukeboxtool.core.catalog

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class SoundDefinitionsBuilderTest {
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
    fun `emits positional and solo entries per song pointing at the same file`() {
        val result = SoundDefinitionsBuilder.build(listOf(battle, intro))
        assertEquals("1.14.0", result["format_version"])

        @Suppress("UNCHECKED_CAST")
        val definitions = result["sound_definitions"] as Map<String, Map<String, Any?>>
        assertEquals(setOf("bgmjb.battle01", "bgmjb.battle01.solo", "bgmjb.intro01", "bgmjb.intro01.solo"), definitions.keys)

        val positional = definitions["bgmjb.battle01"]!!
        assertEquals("record", positional["category"])
        assertFalse(positional.containsKey("is3D"), "positional entry must not declare is3D (defaults to positional)")
        assertFalse(positional.containsKey("min_distance"))

        @Suppress("UNCHECKED_CAST")
        val positionalSounds = positional["sounds"] as List<Map<String, Any?>>
        assertEquals("sounds/bgm/battle01", positionalSounds[0]["name"])

        val solo = definitions["bgmjb.battle01.solo"]!!
        assertEquals("record", solo["category"])
        assertEquals(9999.0, solo["min_distance"])
        assertEquals(10000.0, solo["max_distance"])

        @Suppress("UNCHECKED_CAST")
        val soloSounds = solo["sounds"] as List<Map<String, Any?>>
        assertEquals("sounds/bgm/battle01", soloSounds[0]["name"])
        assertEquals(false, soloSounds[0]["is3D"])

        // No PC-tool volume-step variants (.v{percent}) in this app's scope.
        assertTrue(definitions.keys.none { it.contains(".v") && it.substringAfterLast(".").toIntOrNull() != null })
    }

    @Test
    fun `empty input yields empty definitions map`() {
        val result = SoundDefinitionsBuilder.build(emptyList())

        @Suppress("UNCHECKED_CAST")
        val definitions = result["sound_definitions"] as Map<String, Any?>
        assertTrue(definitions.isEmpty())
    }
}
