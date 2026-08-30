package com.takosasi.bgmjukeboxtool.core.audio

import kotlin.math.pow
import kotlin.math.sqrt

/**
 * 無音区間検出結果。FR-08: 曲の先頭・末尾にある無音をトリムし、実音声区間だけを使う。
 * detected=false のときは呼び出し側は曲全体（[0, durationSeconds]）をそのまま使う
 * フォールバックとして扱う（「無音区間の検出に失敗する音源」エッジケースへの対応）。
 */
data class SilenceTrimResult(val startSeconds: Double, val endSeconds: Double, val detected: Boolean)

/**
 * PCM先頭・末尾の無音区間を検出する。20msフレーム単位のRMSをdBFSしきい値と比較する
 * シンプルな実装（FFTや適応しきい値は使わない）。
 *
 * しきい値は spec 11章で「実装時に詳細化する」とされていた暫定値。無音判定が
 * 厳しすぎる/緩すぎる場合は SILENCE_THRESHOLD_DBFS を再調整すること。
 */
object SilenceTrimDetector {
    /** -40dBFS 未満を無音とみなす。 */
    private const val SILENCE_THRESHOLD_DBFS = -40.0
    private val SILENCE_THRESHOLD_LINEAR = 10.0.pow(SILENCE_THRESHOLD_DBFS / 20.0)

    /** フレーム長20ms。短すぎるとRMSがノイズに弱くなり、長すぎると境界の精度が落ちる。 */
    private const val FRAME_SECONDS = 0.02

    fun detect(pcm: FloatArray, sampleRate: Int, durationSeconds: Double): SilenceTrimResult {
        val fallback = SilenceTrimResult(0.0, durationSeconds, false)
        val frameSize = (sampleRate * FRAME_SECONDS).toInt()
        if (pcm.isEmpty() || frameSize <= 0) return fallback

        val frameCount = pcm.size / frameSize
        if (frameCount == 0) return fallback

        val frameDurationSeconds = frameSize.toDouble() / sampleRate

        fun frameRms(frameIndex: Int): Double {
            val start = frameIndex * frameSize
            val end = (start + frameSize).coerceAtMost(pcm.size)
            var sumSquares = 0.0
            for (i in start until end) {
                sumSquares += pcm[i].toDouble() * pcm[i].toDouble()
            }
            return sqrt(sumSquares / (end - start))
        }

        val startFrame = (0 until frameCount).firstOrNull { frameRms(it) > SILENCE_THRESHOLD_LINEAR }
        val endFrame = (frameCount - 1 downTo 0).firstOrNull { frameRms(it) > SILENCE_THRESHOLD_LINEAR }

        if (startFrame == null || endFrame == null) return fallback

        val startSeconds = startFrame * frameDurationSeconds
        val endSeconds = ((endFrame + 1) * frameDurationSeconds).coerceAtMost(durationSeconds)

        // 通常はここまで来れば必ず start < end だが、極端に短い/丸め誤差のケースの保険。
        if (startSeconds >= endSeconds) return fallback

        return SilenceTrimResult(startSeconds, endSeconds, true)
    }
}
