package com.takosasi.bgmjukeboxtool.core.audio

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin
import kotlin.test.Test
import kotlin.test.assertTrue

class SilenceTrimDetectorTest {
    private val sampleRate = 44100

    private fun silence(seconds: Double) = FloatArray((sampleRate * seconds).toInt())

    private fun sine(seconds: Double, amplitude: Float = 0.8f, freqHz: Double = 440.0): FloatArray {
        val n = (sampleRate * seconds).toInt()
        return FloatArray(n) { i -> (amplitude * sin(2.0 * PI * freqHz * i / sampleRate)).toFloat() }
    }

    @Test
    fun `detects silence trimmed at start and end`() {
        val pcm = silence(1.0) + sine(2.0) + silence(1.0)
        val result = SilenceTrimDetector.detect(pcm, sampleRate, durationSeconds = 4.0)

        assertTrue(result.detected)
        assertTrue(abs(result.startSeconds - 1.0) < 0.05)
        assertTrue(abs(result.endSeconds - 3.0) < 0.05)
    }

    @Test
    fun `falls back to full range when entirely silent`() {
        val pcm = silence(3.0)
        val result = SilenceTrimDetector.detect(pcm, sampleRate, durationSeconds = 3.0)

        assertTrue(!result.detected)
        assertTrue(result.startSeconds == 0.0)
        assertTrue(result.endSeconds == 3.0)
    }

    @Test
    fun `song with almost no silence is still detected`() {
        val pcm = sine(3.0)
        val result = SilenceTrimDetector.detect(pcm, sampleRate, durationSeconds = 3.0)

        assertTrue(result.detected)
        assertTrue(abs(result.startSeconds - 0.0) < 0.05)
        assertTrue(abs(result.endSeconds - 3.0) < 0.05)
    }
}
