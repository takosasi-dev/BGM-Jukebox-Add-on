package com.takosasi.bgmjukeboxtool.core.audio

import com.takosasi.bgmjukeboxtool.core.LoudnessTarget
import kotlin.math.PI
import kotlin.math.log10
import kotlin.math.pow

/**
 * 簡易ITU-R BS.1770風の統合ラウドネス測定と、目標ラウドネスへ合わせるためのゲイン計算。
 *
 * ponytail: フル仕様のBS.1770はKウェイティング（38Hzハイパス + 高域シェルフ）と
 * 相対/絶対ゲーティングを要求するが、NFR-02が求めるのは「PC版と同じ目標値
 * （LoudnessTarget）に揃える」ことであって、ffmpegのloudnormフィルタとバイト単位で
 * 一致する測定値を出すことではない。そのため本実装はハイパスのみ・ゲーティング無しの
 * 単純平均二乗で近似する。ffmpeg完全互換の測定値が必要になったら、高域シェルフと
 * ゲーティングを追加すること。
 */
object LoudnessMeter {
    /** Kウェイティング低域を近似する一次ハイパスのカットオフ（Hz）。 */
    private const val HIGH_PASS_CUTOFF_HZ = 38.0

    /** BS.1770の定数項（-0.691）。 */
    private const val LUFS_OFFSET = -0.691

    /** log10(0) を避けるための微小値。 */
    private const val EPSILON = 1e-12

    /**
     * ゲインの許容範囲。無音に近い/割れている入力が異常なゲイン（無限大や実質ゼロ）を
     * 生まないようにクランプする。+12dBを超えるブーストや-24dBを超えるカットは
     * 通常のBGM素材では起こり得ない異常値とみなす。
     */
    private const val MAX_GAIN_DB = 12.0
    private const val MIN_GAIN_DB = -24.0
    private val MAX_GAIN = 10.0.pow(MAX_GAIN_DB / 20.0)
    private val MIN_GAIN = 10.0.pow(MIN_GAIN_DB / 20.0)

    fun integratedLufs(pcm: FloatArray, sampleRate: Int): Double {
        if (pcm.isEmpty()) return Double.NEGATIVE_INFINITY

        val filtered = highPass(pcm, sampleRate, HIGH_PASS_CUTOFF_HZ)
        var sumSquares = 0.0
        for (sample in filtered) {
            sumSquares += sample.toDouble() * sample.toDouble()
        }
        val meanSquare = sumSquares / filtered.size
        return LUFS_OFFSET + 10.0 * log10(meanSquare + EPSILON)
    }

    /** 測定LUFSを LoudnessTarget.TARGET_LUFS に合わせるための線形振幅ゲイン。 */
    fun gainToTarget(measuredLufs: Double): Double {
        val gain = 10.0.pow((LoudnessTarget.TARGET_LUFS - measuredLufs) / 20.0)
        return gain.coerceIn(MIN_GAIN, MAX_GAIN)
    }

    /** 一次RCハイパスフィルタ（差分方程式による近似実装）。 */
    private fun highPass(pcm: FloatArray, sampleRate: Int, cutoffHz: Double): FloatArray {
        val out = FloatArray(pcm.size)
        if (pcm.isEmpty()) return out

        val dt = 1.0 / sampleRate
        val rc = 1.0 / (2.0 * PI * cutoffHz)
        val alpha = rc / (rc + dt)

        out[0] = pcm[0]
        for (i in 1 until pcm.size) {
            out[i] = (alpha * (out[i - 1] + pcm[i] - pcm[i - 1])).toFloat()
        }
        return out
    }
}
