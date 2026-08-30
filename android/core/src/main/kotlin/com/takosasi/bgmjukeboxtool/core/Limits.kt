package com.takosasi.bgmjukeboxtool.core

/**
 * 入力上限。既存のBGMジュークボックスアドオン本体・PC版生成ツールと同じ値
 * （tool/bgm_tool/limits.py）。上限を超えた状態のまま生成処理を実行してはならない。
 */
object Limits {
    const val MAX_SONGS_PER_CATEGORY = 50
    const val MAX_CATEGORIES = 20

    /** 対応する入力音声フォーマット（FR-01/FR-05）。 */
    val SUPPORTED_AUDIO_EXTENSIONS = setOf("mp3", "wav", "ogg", "flac")

    fun isSupportedExtension(fileName: String): Boolean {
        val ext = fileName.substringAfterLast('.', "").lowercase()
        return ext in SUPPORTED_AUDIO_EXTENSIONS
    }
}

class LimitError(message: String) : Exception(message)

fun checkCanAddCategory(currentCount: Int) {
    if (currentCount >= Limits.MAX_CATEGORIES) {
        throw LimitError("カテゴリは最大${Limits.MAX_CATEGORIES}件までです（現在${currentCount}件）。")
    }
}

fun checkCanAddSong(currentCountInCategory: Int, categoryName: String) {
    if (currentCountInCategory >= Limits.MAX_SONGS_PER_CATEGORY) {
        throw LimitError(
            "カテゴリ「$categoryName」の曲は最大${Limits.MAX_SONGS_PER_CATEGORY}件までです" +
                "（現在${currentCountInCategory}件）。"
        )
    }
}
