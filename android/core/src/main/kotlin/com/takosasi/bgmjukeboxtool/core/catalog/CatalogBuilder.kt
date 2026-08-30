package com.takosasi.bgmjukeboxtool.core.catalog

/**
 * `bgm_catalog.json`(BPパック `data/bgm_catalog.json`)の1曲分の入力。
 * `durationSeconds` はこの生成で実際にエンコードした長さ(取り込み時の元尺ではない)。
 */
data class CatalogSongInput(
    val slug: String,
    val displayName: String,
    val soundEventId: String,
    val durationSeconds: Double,
    val loop: Boolean,
)

data class CatalogCategoryInput(
    val slug: String,
    val displayName: String,
    val songs: List<CatalogSongInput>,
)

/**
 * `bgm_catalog.json` のスキーマを組み立てる純Kotlin実装（Androidに依存しない）。
 * 呼び出し側（app側の Packager）がこの `Map` を `org.json` へ変換してファイルへ書く。
 *
 * volume は常にリテラルの 1 — 曲ごとの音量はエンコード時の音声そのものに焼き込み済みのため
 * （二重に減衰させないよう、カタログ側では常に1とする）。
 * 曲が0件になったカテゴリはカタログから丸ごと省く。
 */
object CatalogBuilder {
    fun build(categories: List<CatalogCategoryInput>): Map<String, Any?> {
        val categoryMaps = categories
            .filter { it.songs.isNotEmpty() }
            .map { category ->
                mapOf(
                    "id" to category.slug,
                    "display_name" to category.displayName,
                    "songs" to category.songs.map { song ->
                        mapOf(
                            "id" to song.slug,
                            "display_name" to song.displayName,
                            "sound_event" to song.soundEventId,
                            "solo_sound_event" to "${song.soundEventId}.solo",
                            "duration_seconds" to song.durationSeconds,
                            "loop" to song.loop,
                            "volume" to 1,
                        )
                    },
                )
            }
        return mapOf("categories" to categoryMaps)
    }
}
