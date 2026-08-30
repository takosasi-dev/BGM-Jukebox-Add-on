package com.takosasi.bgmjukeboxtool.core.audio

import kotlin.test.Test
import kotlin.test.assertTrue

class AdjustmentClampTest {
    @Test
    fun `clampTrim keeps well-ordered values unchanged`() {
        val (s, e) = AdjustmentClamp.clampTrim(1.0, 3.0, 4.0)
        assertTrue(s == 1.0 && e == 3.0)
    }

    @Test
    fun `clampTrim clips out-of-range values into duration`() {
        val (s, e) = AdjustmentClamp.clampTrim(-5.0, 999.0, 4.0)
        assertTrue(s == 0.0 && e == 4.0)
    }

    @Test
    fun `clampTrim fixes reversed start and end`() {
        val (s, e) = AdjustmentClamp.clampTrim(3.0, 1.0, 4.0)
        assertTrue(s < e)
        assertTrue(s in 0.0..4.0 && e in 0.0..4.0)
    }

    @Test
    fun `clampLoop keeps values within the trim window`() {
        val (s, e) = AdjustmentClamp.clampLoop(0.5, 2.5, 1.0, 3.0)
        assertTrue(s == 1.0 && e == 2.5)
    }

    @Test
    fun `clampLoop fixes a loop end that is before the loop start`() {
        val (s, e) = AdjustmentClamp.clampLoop(2.9, 1.0, 1.0, 3.0)
        assertTrue(s < e)
        assertTrue(s in 1.0..3.0 && e in 1.0..3.0)
    }
}
