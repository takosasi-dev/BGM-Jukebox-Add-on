package com.takosasi.bgmjukeboxtool.core.audio

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertTrue

class LoopPointDetectorTest {
    private val sampleRate = 44100

    /** 単純なサイン波では周期性のせいで相関ピークが曖昧になるため、
     *  周波数が単調に変化する疑似チャープを使い、パターン内で自己相似にならないようにする。 */
    private fun chirpSegment(seconds: Double, f0: Double, f1: Double): FloatArray {
        val n = (sampleRate * seconds).toInt()
        return FloatArray(n) { i ->
            val t = i.toDouble() / sampleRate
            val freq = f0 + (f1 - f0) * (t / seconds)
            (0.8 * sin(2.0 * PI * freq * t)).toFloat()
        }
    }

    @Test
    fun `finds loop point at the known repeat offset for a repeating pattern`() {
        val segment = chirpSegment(seconds = 4.0, f0 = 220.0, f1 = 880.0)
        val pcm = segment + segment // 4秒パターンを2回繰り返す = 8秒

        val result = LoopPointDetector.detect(pcm, sampleRate, durationSeconds = 8.0)

        assertTrue(result.detected)
        // 参照窓は末尾0.5秒（[7.5,8.0]）= パターン内相対位置[3.5,4.0]なので、
        // 一致するはずのループ開始点はパターン内の同じ相対位置=3.5秒付近。
        assertTrue(abs(result.startSeconds - 3.5) < 0.1)
        assertTrue(abs(result.endSeconds - 8.0) < 0.001)
    }

    @Test
    fun `falls back to no loop for random noise without repeat structure`() {
        val random = Random(42)
        val pcm = FloatArray((sampleRate * 8.0).toInt()) { random.nextFloat() * 2f - 1f }

        val result = LoopPointDetector.detect(pcm, sampleRate, durationSeconds = 8.0)

        assertTrue(!result.detected)
        assertTrue(result.startSeconds == 0.0)
        assertTrue(result.endSeconds == 8.0)
    }
}
