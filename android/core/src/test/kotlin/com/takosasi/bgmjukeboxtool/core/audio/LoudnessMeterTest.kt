package com.takosasi.bgmjukeboxtool.core.audio

import com.takosasi.bgmjukeboxtool.core.LoudnessTarget
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.pow
import kotlin.math.sin
import kotlin.test.Test
import kotlin.test.assertTrue

class LoudnessMeterTest {
    private val sampleRate = 44100
    private val maxGain = 10.0.pow(12.0 / 20.0)
    private val minGain = 10.0.pow(-24.0 / 20.0)

    private fun sine(seconds: Double, amplitude: Float): FloatArray {
        val n = (sampleRate * seconds).toInt()
        return FloatArray(n) { i -> (amplitude * sin(2.0 * PI * 440.0 * i / sampleRate)).toFloat() }
    }

    @Test
    fun `louder signal measures higher LUFS than quieter signal`() {
        val loud = LoudnessMeter.integratedLufs(sine(1.0, 0.8f), sampleRate)
        val quiet = LoudnessMeter.integratedLufs(sine(1.0, 0.1f), sampleRate)

        assertTrue(loud > quiet)
    }

    @Test
    fun `gain is roughly unity when measured loudness already matches target`() {
        val gain = LoudnessMeter.gainToTarget(LoudnessTarget.TARGET_LUFS)

        assertTrue(abs(gain - 1.0) < 0.01)
    }

    @Test
    fun `gain is clamped rather than boosting a near silent measurement without limit`() {
        val gain = LoudnessMeter.gainToTarget(-90.0)

        assertTrue(gain <= maxGain + 1e-9)
        assertTrue(gain > 1.0)
    }

    @Test
    fun `gain is clamped rather than cutting an already loud measurement without limit`() {
        val gain = LoudnessMeter.gainToTarget(10.0)

        assertTrue(gain >= minGain - 1e-9)
        assertTrue(gain < 1.0)
    }
}
