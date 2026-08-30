package com.takosasi.bgmjukeboxtool.core

import java.text.Normalizer

/**
 * 内部ID（スラッグ）の生成。PC版 tool/bgm_tool/slug.py と同じ規則。
 *
 * 曲/カテゴリの id はファイル名または表示名をスラッグ化して自動生成し、初回登録時に確定する。
 * 表示名を変えても作り直してはならない（アドオン本体側の「前回の曲」記憶が切れるため）。
 */
object Slug {
    private val invalid = Regex("[^a-z0-9]+")

    /** 英数字とアンダースコアだけの文字列にする。残るものが無ければ空文字。 */
    fun slugify(text: String): String {
        if (text.isEmpty()) return ""
        // 全角英数字は半角に畳んでから落とす（NFKC正規化、「ＢＧＭ」→「bgm」）
        val normalized = Normalizer.normalize(text, Normalizer.Form.NFKC).lowercase()
        return normalized.replace(invalid, "_").trim('_')
    }

    /** `taken` と衝突しないスラッグを返す。衝突時は _2, _3 … と連番を付ける。 */
    fun uniqueSlug(base: String, taken: Set<String>, fallback: String = "song"): String {
        val candidate = slugify(base).ifEmpty { fallback }
        if (candidate !in taken) return candidate
        var index = 2
        while ("${candidate}_$index" in taken) index++
        return "${candidate}_$index"
    }

    /** 曲のスラッグ。ファイル名を優先し、駄目なら表示名、最後は song にフォールバック。 */
    fun songSlug(displayName: String, sourceFileStem: String, taken: Set<String>): String {
        for (source in listOf(sourceFileStem, displayName)) {
            val candidate = slugify(source)
            if (candidate.isNotEmpty()) return uniqueSlug(candidate, taken)
        }
        return uniqueSlug("song", taken)
    }

    fun categorySlug(name: String, taken: Set<String>): String =
        uniqueSlug(slugify(name).ifEmpty { "category" }, taken, fallback = "category")

    /** アドオン本体側と一致させるサウンドイベントの名前空間。 */
    const val SOUND_NAMESPACE = "bgmjb"

    fun soundEventId(slug: String): String = "$SOUND_NAMESPACE.$slug"
}
