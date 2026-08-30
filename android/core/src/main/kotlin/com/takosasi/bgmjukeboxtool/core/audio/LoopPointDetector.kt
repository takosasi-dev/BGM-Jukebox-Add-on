package com.takosasi.bgmjukeboxtool.core.audio

import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * シームレスループ検出結果。FR-09/FR-10: BGMを継ぎ目なくループさせるための開始点。
 * detected=false のときは呼び出し側はループ無し（1回再生）として扱う
 * （単発効果音等、明確なループ構造がない音源のフォールバック）。
 */
data class LoopPointResult(val startSeconds: Double, val endSeconds: Double, val detected: Boolean)

/**
 * バッファ末尾0.5秒を参照窓とし、それと最も相関の高い区間をループ開始点として探す。
 * 二段探索（間引き・粗ステップの粗探索 → 候補周辺だけの全解像度精密探索）でO(n^2)を避ける。
 *
 * このメソッドは受け取った pcm/sampleRate/durationSeconds だけで完結する。
 * 実運用パイプラインでは SilenceTrimDetector でトリム済みのPCMを渡す想定だが、
 * このクラス自体はトリム結果を知らなくても動くようにしてある。
 *
 * しきい値・探索窓のサイズは spec 11章で「実装時に詳細化する」とされていた暫定値。
 * 実音源で誤検出/未検出が多い場合はここの定数を調整すること。
 *
 * ponytail: 粗探索は間引き×粗ステップでO(n)に抑え、精密探索は粗探索のベスト候補
 * 周辺の狭い窓だけをサンプル単位で総当たりする（ここは実質O(1)）。NFR-01により
 * 性能最適化自体はスコープ外だが、「粗探索だけはO(n^2)にしない」ことは曲が長く
 * なるほど効いてくるため二段構成にしてある。将来もっと精度/速度が必要になったら
 * FFTベースの相互相関に置き換える。
 */
object LoopPointDetector {
    /** これより短いループはBGMとして意味が薄いため候補から除外する。 */
    private const val MIN_LOOP_LENGTH_SECONDS = 3.0

    /** バッファ末尾から取る参照窓の長さ。 */
    private const val REFERENCE_WINDOW_SECONDS = 0.5

    /** 精密探索後の相関スコア（-1..1）がこれを下回ればループ無し扱い。 */
    private const val MIN_CORRELATION = 0.85

    /** 粗探索: この間隔でサンプルを間引く。 */
    private const val COARSE_DECIMATION = 8

    /** 粗探索: 候補オフセットをこの間隔（秒）でステップする。 */
    private const val COARSE_STEP_SECONDS = 0.1

    /** 精密探索: 粗探索のベスト候補の前後この範囲（秒）をサンプル単位で総当たりする。 */
    private const val REFINE_WINDOW_SECONDS = 0.05

    private const val EPSILON = 1e-9

    fun detect(pcm: FloatArray, sampleRate: Int, durationSeconds: Double): LoopPointResult {
        val fallback = LoopPointResult(0.0, durationSeconds, false)
        val refLen = (sampleRate * REFERENCE_WINDOW_SECONDS).toInt()
        val minLoopSamples = (sampleRate * MIN_LOOP_LENGTH_SECONDS).toInt()
        if (refLen <= 0 || pcm.size < refLen + minLoopSamples) return fallback

        val reference = pcm.copyOfRange(pcm.size - refLen, pcm.size)
        val maxCandidateStart = pcm.size - refLen - minLoopSamples
        if (maxCandidateStart < 0) return fallback

        // --- 粗探索: 間引き + 大きいステップでO(n)スキャン ---
        val coarseStepSamples = max(1, (sampleRate * COARSE_STEP_SECONDS).toInt())
        val decimatedReference = decimate(reference, COARSE_DECIMATION)

        var bestCoarseOffset = -1
        var bestCoarseScore = Double.NEGATIVE_INFINITY
        var candidate = 0
        while (candidate <= maxCandidateStart) {
            val window = pcm.copyOfRange(candidate, candidate + refLen)
            val score = cosineSimilarity(decimate(window, COARSE_DECIMATION), decimatedReference)
            if (score > bestCoarseScore) {
                bestCoarseScore = score
                bestCoarseOffset = candidate
            }
            candidate += coarseStepSamples
        }
        if (bestCoarseOffset < 0) return fallback

        // --- 精密探索: 粗探索のベスト候補周辺だけサンプル単位で総当たり ---
        val refineWindowSamples = (sampleRate * REFINE_WINDOW_SECONDS).toInt()
        val refineStart = max(0, bestCoarseOffset - refineWindowSamples)
        val refineEnd = min(maxCandidateStart, bestCoarseOffset + refineWindowSamples)

        var bestOffset = bestCoarseOffset
        var bestScore = bestCoarseScore
        for (offset in refineStart..refineEnd) {
            val score = cosineSimilarity(pcm.copyOfRange(offset, offset + refLen), reference)
            if (score > bestScore) {
                bestScore = score
                bestOffset = offset
            }
        }

        if (bestScore < MIN_CORRELATION) return fallback
        return LoopPointResult(bestOffset.toDouble() / sampleRate, durationSeconds, true)
    }

    private fun decimate(data: FloatArray, factor: Int): FloatArray {
        val out = FloatArray((data.size + factor - 1) / factor)
        var j = 0
        var i = 0
        while (i < data.size) {
            out[j] = data[i]
            j++
            i += factor
        }
        return out
    }

    /** 正規化相互相関（コサイン類似度）。range -1..1。 */
    private fun cosineSimilarity(a: FloatArray, b: FloatArray): Double {
        val n = min(a.size, b.size)
        var dot = 0.0
        var normA = 0.0
        var normB = 0.0
        for (i in 0 until n) {
            val x = a[i].toDouble()
            val y = b[i].toDouble()
            dot += x * y
            normA += x * x
            normB += y * y
        }
        return dot / (sqrt(normA) * sqrt(normB) + EPSILON)
    }
}
