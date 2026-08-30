package com.takosasi.bgmjukeboxtool.generate

import android.content.Context
import com.takosasi.bgmjukeboxtool.audio.DecodedAudio
import com.takosasi.bgmjukeboxtool.audio.PcmDecoder
import com.takosasi.bgmjukeboxtool.core.AudioQuality
import com.takosasi.bgmjukeboxtool.core.audio.LoudnessMeter
import com.takosasi.bgmjukeboxtool.data.CategoryEntity
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import com.takosasi.bgmjukeboxtool.data.ProjectWithCategories
import com.takosasi.bgmjukeboxtool.data.SongDao
import com.takosasi.bgmjukeboxtool.data.SongEntity
import java.io.File
import java.util.Locale

/** 生成に成功した1曲。ラウドネス正規化・音量適用・トリム/ループ切り出し済みのoggとその実測長。 */
data class BuiltSong(
    val song: SongEntity,
    val oggFile: File,
    val durationSeconds: Double,
)

/** 生成の結果1件でも成功曲があったカテゴリ。0曲になったカテゴリはここに現れない。 */
data class BuiltCategory(
    val category: CategoryEntity,
    val songs: List<BuiltSong>,
)

data class AudioPipelineResult(
    val categories: List<BuiltCategory>,
    /** "<曲の表示名>: <失敗理由>" の形式。1曲失敗しても他の曲・全体の生成は続行する。 */
    val warnings: List<String>,
)

/**
 * 曲ごとのトランスコード本体（FR-16/17、差分再生成はFR-21）。
 * デコードは [PcmDecoder]（Android標準API）、Vorbisエンコードは [VorbisEncoder]（ネイティブ）、
 * ラウドネス測定は :core の [LoudnessMeter] を使う。3者とも他エージェント実装/既存実装で、
 * ここでは繋ぎ合わせと「どの区間を切り出すか」の判断だけを行う。
 */
class AudioPipeline(
    private val context: Context,
    private val songDao: SongDao,
) {
    suspend fun run(
        project: ProjectEntity,
        graph: ProjectWithCategories,
        onProgress: (done: Int, total: Int, currentSongName: String) -> Unit = { _, _, _ -> },
    ): AudioPipelineResult {
        val orderedCategories = graph.categories.sortedBy { it.category.sortOrder }
        val totalSongs = orderedCategories.sumOf { it.songs.size }
        var done = 0
        val warnings = mutableListOf<String>()
        val builtCategories = mutableListOf<BuiltCategory>()

        for (categoryWithSongs in orderedCategories) {
            val builtSongs = mutableListOf<BuiltSong>()
            for (song in categoryWithSongs.songs.sortedBy { it.sortOrder }) {
                onProgress(done, totalSongs, song.displayName)
                buildSong(project, song, warnings)?.let { builtSongs += it }
                done++
            }
            if (builtSongs.isNotEmpty()) {
                builtCategories += BuiltCategory(categoryWithSongs.category, builtSongs)
            }
        }
        return AudioPipelineResult(builtCategories, warnings)
    }

    private suspend fun buildSong(
        project: ProjectEntity,
        song: SongEntity,
        warnings: MutableList<String>,
    ): BuiltSong? {
        val quality = AudioQuality.fromKey(project.audioQualityKey)
        val key = buildKeyOf(song, quality)
        val cache = cacheFile(project.id, song.slug)
        val cachedDuration = song.buildDurationSeconds

        // 差分再生成（FR-21）: キーが一致しキャッシュが実在すれば再エンコードせず使い回す。
        if (song.buildKey == key && cachedDuration != null && cache.exists()) {
            return BuiltSong(song, cache, cachedDuration)
        }

        return try {
            val decoded = PcmDecoder.decode(sourceFile(project.id, song).absolutePath)
            val sliced = slice(decoded, song)
            if (sliced.isEmpty()) {
                warnings += "${song.displayName}: 切り出し区間が空になったためスキップしました"
                return null
            }

            val measuredLufs = LoudnessMeter.integratedLufs(sliced, decoded.sampleRate)
            // 目標ラウドネスへのゲインと曲ごとの音量を一度に掛けてからハードクリップする。
            // ponytail: 簡易な単純クランプ（リミッター無し）。NFR-01よりこれで十分、
            // 音割れが気になる素材が出たらソフトニー式リミッターへ差し替える。
            val gain = (LoudnessMeter.gainToTarget(measuredLufs) * song.volume).toFloat()
            for (i in sliced.indices) {
                sliced[i] = (sliced[i] * gain).coerceIn(-1f, 1f)
            }

            cache.parentFile?.mkdirs()
            val encoded = VorbisEncoder.nativeEncode(sliced, decoded.sampleRate, quality.vorbisQuality, cache.absolutePath)
            if (!encoded) {
                cache.delete()
                warnings += "${song.displayName}: oggエンコードに失敗しました"
                return null
            }

            val duration = sliced.size / decoded.sampleRate.toDouble()
            val updated = song.copy(buildKey = key, buildDurationSeconds = duration)
            songDao.update(updated)
            BuiltSong(updated, cache, duration)
        } catch (e: Exception) {
            cache.delete()
            // buildKeyには触れない（次回の再試行対象として残す）。
            warnings += "${song.displayName}: ${e.message ?: e.javaClass.simpleName}"
            null
        }
    }

    /**
     * どの区間を書き出すか（トリム範囲かループ範囲か）。
     *
     * ループ有りの曲は、ループ開始〜終了だけを書き出す。アドオン本体のスクリプト
     * （ジュークボックス型は`/playsound`の再トリガー、個人BGM型はネイティブ`/music play ... loop`）
     * はどちらもファイル全体を最初から繰り返すだけで、ファイル内の途中ループ点という概念を
     * 持たない。そのため「ファイルの先頭〜末尾そのものがシームレスなループ境界」になっている
     * 必要があり、ループ開始点より前の非ループ部分（イントロ等）は意図的に含めない。
     * ループ有りだがループ点が未検出/クリア済みの場合は、トリム範囲へフォールバックする。
     */
    private fun slice(decoded: DecodedAudio, song: SongEntity): FloatArray {
        val trimStart = song.trimStartSeconds
        val trimEnd = song.trimEndSeconds ?: decoded.durationSeconds
        val loopStart = song.loopStartSeconds
        val loopEnd = song.loopEndSeconds

        val (startSec, endSec) = if (song.loop && loopStart != null && loopEnd != null && loopEnd > loopStart) {
            loopStart to loopEnd
        } else {
            trimStart to trimEnd
        }

        val sr = decoded.sampleRate
        val n = decoded.pcm.size
        val startIdx = (startSec * sr).toInt().coerceIn(0, n)
        val endIdx = (endSec * sr).toInt().coerceIn(startIdx, n)
        return decoded.pcm.copyOfRange(startIdx, endIdx)
    }

    private fun buildKeyOf(song: SongEntity, quality: AudioQuality): String = buildString {
        append(fmt(song.trimStartSeconds)); append('|')
        append(song.trimEndSeconds?.let(::fmt) ?: "null"); append('|')
        append(song.loopStartSeconds?.let(::fmt) ?: "null"); append('|')
        append(song.loopEndSeconds?.let(::fmt) ?: "null"); append('|')
        append(String.format(Locale.ROOT, "%.3f", song.volume)); append('|')
        append(song.loop); append('|')
        append(quality.key)
    }

    private fun fmt(seconds: Double) = String.format(Locale.ROOT, "%.3f", seconds)

    private fun sourceFile(projectId: Long, song: SongEntity): File =
        File(context.filesDir, "projects/$projectId/source/${song.sourceFileName}")

    private fun cacheFile(projectId: Long, slug: String): File =
        File(context.filesDir, "projects/$projectId/build/$slug.ogg")
}
