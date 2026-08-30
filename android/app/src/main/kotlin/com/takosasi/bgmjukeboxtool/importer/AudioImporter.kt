package com.takosasi.bgmjukeboxtool.importer

import android.content.Context
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.OpenableColumns
import com.takosasi.bgmjukeboxtool.audio.PcmDecoder
import com.takosasi.bgmjukeboxtool.core.Limits
import com.takosasi.bgmjukeboxtool.core.Slug
import com.takosasi.bgmjukeboxtool.core.audio.LoopPointDetector
import com.takosasi.bgmjukeboxtool.core.audio.SilenceTrimDetector
import com.takosasi.bgmjukeboxtool.data.SongEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import kotlin.math.abs

/**
 * SAF で選ばれた音声ファイルをアプリ private storage へコピーし（FR-01/02）、
 * [PcmDecoder] でデコード→無音トリム・ループ点の自動検出（FR-08/09）を行い、
 * 挿入用の [SongEntity] を組み立てる。
 *
 * 対応形式チェック（FR-05）はここで拡張子ベースで行い、[PcmDecoder.decode] が
 * `IllegalArgumentException` を投げた場合（音声トラック無し/デコーダー生成失敗）は
 * 破損・非対応ファイルとして扱い、コピー済みファイルを削除して失敗を返す。
 *
 * 上限チェック（FR-07、[com.takosasi.bgmjukeboxtool.core.checkCanAddSong]）と
 * DB への insert 自体は呼び出し側（ViewModel）の責務。
 */
class AudioImporter(private val context: Context) {

    sealed interface Result {
        data class Success(val song: SongEntity) : Result
        data class Failure(val message: String) : Result
    }

    /**
     * @param existingSlugs プロジェクト内で既に使われている曲スラッグ。
     *   同一バッチ内で確定した分も呼び出し側が都度加えて渡すこと（衝突防止）。
     * @param sortOrder このカテゴリ内での挿入位置（呼び出し側が現在の件数から算出）。
     */
    suspend fun import(
        uri: Uri,
        projectId: Long,
        categoryId: Long,
        sortOrder: Int,
        existingSlugs: Set<String>,
    ): Result = withContext(Dispatchers.IO) {
        val displayFileName = queryDisplayName(uri)
            ?: return@withContext Result.Failure("ファイル名を取得できませんでした。")

        if (!Limits.isSupportedExtension(displayFileName)) {
            return@withContext Result.Failure(
                "「$displayFileName」は対応していない形式です" +
                    "（対応形式: ${Limits.SUPPORTED_AUDIO_EXTENSIONS.joinToString()}）。"
            )
        }
        val ext = displayFileName.substringAfterLast('.').lowercase()
        val stem = displayFileName.substringBeforeLast('.')
        val slug = Slug.songSlug(stem, stem, existingSlugs)

        val destDir = File(context.filesDir, "projects/$projectId/source").apply { mkdirs() }
        val destFile = File(destDir, "$slug.$ext")

        try {
            val opened = context.contentResolver.openInputStream(uri)?.use { input ->
                destFile.outputStream().use { output -> input.copyTo(output) }
                true
            }
            if (opened != true) {
                return@withContext Result.Failure("「$displayFileName」を読み込めませんでした。")
            }
        } catch (e: Exception) {
            destFile.delete()
            return@withContext Result.Failure("「$displayFileName」のコピーに失敗しました: ${e.message}")
        }

        val decoded = try {
            PcmDecoder.decode(destFile.absolutePath)
        } catch (e: IllegalArgumentException) {
            destFile.delete()
            return@withContext Result.Failure("「$displayFileName」は非対応または破損したファイルです。")
        }

        val silence = SilenceTrimDetector.detect(decoded.pcm, decoded.sampleRate, decoded.durationSeconds)
        val loop = LoopPointDetector.detect(decoded.pcm, decoded.sampleRate, decoded.durationSeconds)
        val artworkFileName = extractArtwork(destFile, slug, destDir)

        // trimEndSeconds は null で「曲の最後まで」を表す。検出結果が曲の終端とほぼ一致する
        // （＝末尾トリム無し）場合だけ null に畳む。0 との区別は trimStartSeconds 側で保たれる。
        val trimEnd = if (abs(silence.endSeconds - decoded.durationSeconds) < 0.01) null else silence.endSeconds

        val song = SongEntity(
            categoryId = categoryId,
            displayName = stem,
            slug = slug,
            soundEventId = Slug.soundEventId(slug),
            sourceFileName = "$slug.$ext",
            durationSeconds = decoded.durationSeconds,
            // ループ点が検出できなかった曲はループ無し扱い（FR-11）。デフォルトのループON/OFFは
            // 検出結果に追従させ、ユーザーが後から一覧/微調整画面で上書きできる。
            loop = loop.detected,
            sortOrder = sortOrder,
            trimStartSeconds = silence.startSeconds,
            trimEndSeconds = trimEnd,
            loopStartSeconds = if (loop.detected) loop.startSeconds else null,
            loopEndSeconds = if (loop.detected) loop.endSeconds else null,
            silenceDetected = silence.detected,
            loopDetected = loop.detected,
            artworkFileName = artworkFileName,
        )
        Result.Success(song)
    }

    /** ID3 APIC等の埋め込みジャケット画像があれば同じディレクトリへ保存する。無ければnull。 */
    private fun extractArtwork(sourceFile: File, slug: String, destDir: File): String? {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(sourceFile.absolutePath)
            val art = retriever.embeddedPicture ?: return null
            val artFile = File(destDir, "$slug.art.jpg")
            artFile.writeBytes(art)
            artFile.name
        } catch (e: Exception) {
            null
        } finally {
            retriever.release()
        }
    }

    private fun queryDisplayName(uri: Uri): String? {
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) {
                val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0) return cursor.getString(idx)
            }
        }
        return uri.lastPathSegment
    }
}
