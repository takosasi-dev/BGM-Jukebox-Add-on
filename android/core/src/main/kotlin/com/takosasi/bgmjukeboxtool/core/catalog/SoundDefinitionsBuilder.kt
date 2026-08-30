package com.takosasi.bgmjukeboxtool.core.catalog

/**
 * `sound_definitions.json`(RPパック `sounds/sound_definitions.json`)のスキーマを組み立てる
 * 純Kotlin実装（Androidに依存しない）。呼び出し側（app側の Packager）がこの `Map` を
 * `org.json` へ変換してファイルへ書く。
 *
 * 曲ごとに2エントリを出す:
 * - `<soundEventId>` — ジュークボックス型（位置依存）。`is3D` キーを持たない（既定でtrue扱い）。
 * - `<soundEventId>.solo` — 個人BGM型。`is3D: false` と、どこでも聞こえるよう
 *   min_distance=9999 / max_distance=10000 を常に持つ。
 *
 * 両エントリとも同じ ogg ファイル(`sounds/bgm/<slug>`)を指す。
 *
 * PC版にある音量ステップ違い(`.v{percent}`)のバリアント音イベントは、Android版のスコープでは
 * 意図的に省略する（プレイヤーが調整可能な音量機能自体がこのアプリのスコープ外のため）。
 */
object SoundDefinitionsBuilder {
    private const val FORMAT_VERSION = "1.14.0"

    fun build(songs: List<CatalogSongInput>): Map<String, Any?> {
        val definitions = LinkedHashMap<String, Any?>()
        for (song in songs) {
            val soundName = "sounds/bgm/${song.slug}"
            definitions[song.soundEventId] = mapOf(
                "category" to "record",
                "sounds" to listOf(
                    mapOf(
                        "name" to soundName,
                        "stream" to true,
                        "volume" to 1.0,
                        "load_on_low_memory" to false,
                    )
                ),
            )
            definitions["${song.soundEventId}.solo"] = mapOf(
                "category" to "record",
                "min_distance" to 9999.0,
                "max_distance" to 10000.0,
                "sounds" to listOf(
                    mapOf(
                        "name" to soundName,
                        "stream" to true,
                        "volume" to 1.0,
                        "load_on_low_memory" to false,
                        "is3D" to false,
                    )
                ),
            )
        }
        return mapOf(
            "format_version" to FORMAT_VERSION,
            "sound_definitions" to definitions,
        )
    }
}
