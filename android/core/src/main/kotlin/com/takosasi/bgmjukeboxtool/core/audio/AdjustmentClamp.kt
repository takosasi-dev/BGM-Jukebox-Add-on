package com.takosasi.bgmjukeboxtool.core.audio

/**
 * トリム/ループ点の値を妥当な範囲へ強制する純粋関数（I/O無し）。
 * 自動検出やUIでの手動調整がどんな値を渡してきても、「開始 < 終了」かつ
 * 指定範囲内であることをここで保証する。
 *
 * 「ループ開始点がループ終了点より後になるなど、不整合な値を設定しようとした場合
 * → 設定を受け付けず、妥当な範囲内に収まるよう制限する」というエッジケース要件の実装。
 */
object AdjustmentClamp {
    /** 開始・終了が逆転していたときに広げる最小長（秒）。 */
    private const val MIN_GAP_SECONDS = 0.1

    fun clampTrim(start: Double, end: Double, duration: Double): Pair<Double, Double> {
        return clampOrdered(start, end, 0.0, duration)
    }

    fun clampLoop(loopStart: Double, loopEnd: Double, trimStart: Double, trimEnd: Double): Pair<Double, Double> {
        return clampOrdered(loopStart, loopEnd, trimStart, trimEnd)
    }

    private fun clampOrdered(start: Double, end: Double, min: Double, max: Double): Pair<Double, Double> {
        val lo = min.coerceAtMost(max)
        val hi = max.coerceAtLeast(min)

        var s = start.coerceIn(lo, hi)
        var e = end.coerceIn(lo, hi)

        if (s >= e) {
            e = (s + MIN_GAP_SECONDS).coerceAtMost(hi)
            if (s >= e) {
                // 範囲自体がMIN_GAP_SECONDSより狭い極端なケース → 範囲いっぱいを使う
                s = lo
                e = hi
            }
        }
        return s to e
    }
}
