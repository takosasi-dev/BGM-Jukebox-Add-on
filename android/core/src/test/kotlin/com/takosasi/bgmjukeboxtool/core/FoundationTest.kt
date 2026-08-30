package com.takosasi.bgmjukeboxtool.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class FoundationTest {
    @Test
    fun `slugify folds fullwidth and non-alnum`() {
        assertEquals("bgm", Slug.slugify("ＢＧＭ"))
        assertEquals("battle_theme", Slug.slugify("Battle Theme!!"))
        assertEquals("", Slug.slugify("戦闘"))
    }

    @Test
    fun `songSlug prefers filename then falls back to song`() {
        val taken = mutableSetOf<String>()
        val first = Slug.songSlug("戦闘テーマ", "battle01", taken)
        assertEquals("battle01", first)
        taken += first
        val second = Slug.songSlug("戦闘テーマ2", "battle01", taken)
        assertEquals("battle01_2", second)
    }

    @Test
    fun `songSlug falls back to song when nothing romanizes`() {
        assertEquals("song", Slug.songSlug("戦闘テーマ", "戦闘", emptySet()))
    }

    @Test
    fun `soundEventId uses bgmjb namespace`() {
        assertEquals("bgmjb.battle01", Slug.soundEventId("battle01"))
    }

    @Test
    fun `category limit blocks the 21st category`() {
        checkCanAddCategory(19)
        assertFailsWith<LimitError> { checkCanAddCategory(20) }
    }

    @Test
    fun `song limit blocks the 51st song`() {
        checkCanAddSong(49, "テスト")
        assertFailsWith<LimitError> { checkCanAddSong(50, "テスト") }
    }

    @Test
    fun `supported extensions match spec`() {
        assertTrue(Limits.isSupportedExtension("song.MP3"))
        assertTrue(Limits.isSupportedExtension("song.flac"))
        assertTrue(!Limits.isSupportedExtension("song.wma"))
    }

    @Test
    fun `version stays at 1_0_0 until first generation`() {
        val v = SemVer(1, 0, 0)
        assertEquals(v, nextVersion(v, everGenerated = false))
        assertEquals(SemVer(1, 0, 1), nextVersion(v, everGenerated = true))
    }
}
