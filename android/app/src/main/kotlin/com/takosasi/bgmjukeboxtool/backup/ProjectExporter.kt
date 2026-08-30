package com.takosasi.bgmjukeboxtool.backup

import android.content.Context
import android.net.Uri
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.ProjectWithCategories
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * プロジェクトのエクスポート（FR-24）。project.json + audio/ 配下の原本音声を1つのzipにまとめる。
 *
 * project.json には slug/soundEventId/buildKey/UUID を一切書かない。これらは
 * インポート時に必ず作り直す方針にした（[ProjectImporter] 参照）。別端末や再インストール後の
 * 復元を「常に新規プロジェクトとして迎え入れる」単純なモデルにする方が、万一インポート元と
 * 復元先の両方が同時に存在してもID衝突しないため、機種変更のような用途にも安全。
 *
 * 音声データの実体は zip 内 `audio/<エクスポート時点のslug>.<拡張子>` に置き、
 * project.json 側の各曲エントリにその相対パスを `audioEntry` として書いておく
 * （インポート側が zip 内のどのファイルを読めばいいか特定するためだけのキーであり、
 * 復元後の曲のslugとして再利用されるわけではない）。
 */
object ProjectExporter {
    const val FORMAT_MARKER = "bgmjb_project_backup"
    const val FORMAT_VERSION = 1

    suspend fun export(context: Context, projectId: Long, destination: Uri): Result<Unit> = runCatching {
        withContext(Dispatchers.IO) {
            val db = AppDatabase.get(context)
            val projectWithCategories = db.projectDao().observeWithCategories(projectId).first()
                ?: error("プロジェクトが見つかりません")

            val tempZip = File.createTempFile("bgmjb_export_", ".zip", context.cacheDir)
            try {
                ZipOutputStream(tempZip.outputStream().buffered()).use { zip ->
                    zip.putNextEntry(ZipEntry("project.json"))
                    zip.write(buildProjectJson(projectWithCategories).toString().toByteArray(Charsets.UTF_8))
                    zip.closeEntry()

                    for (categoryWithSongs in projectWithCategories.categories) {
                        for (song in categoryWithSongs.songs) {
                            val sourceFile = File(
                                context.filesDir,
                                "projects/$projectId/source/${song.sourceFileName}",
                            )
                            val ext = song.sourceFileName.substringAfterLast('.', "")
                            zip.putNextEntry(ZipEntry("audio/${song.slug}.$ext"))
                            sourceFile.inputStream().use { it.copyTo(zip) }
                            zip.closeEntry()
                        }
                    }
                }

                context.contentResolver.openOutputStream(destination)?.use { out ->
                    tempZip.inputStream().use { it.copyTo(out) }
                } ?: error("出力先を開けませんでした")
            } finally {
                tempZip.delete()
            }
        }
    }

    private fun buildProjectJson(data: ProjectWithCategories): JSONObject {
        val root = JSONObject()
        root.put("format", FORMAT_MARKER)
        root.put("formatVersion", FORMAT_VERSION)
        root.put("name", data.project.name)

        val categoriesJson = JSONArray()
        for (categoryWithSongs in data.categories) {
            val categoryJson = JSONObject()
            categoryJson.put("name", categoryWithSongs.category.name)
            categoryJson.put("sortOrder", categoryWithSongs.category.sortOrder)

            val songsJson = JSONArray()
            for (song in categoryWithSongs.songs) {
                val ext = song.sourceFileName.substringAfterLast('.', "")
                val songJson = JSONObject()
                songJson.put("displayName", song.displayName)
                songJson.put("audioEntry", "audio/${song.slug}.$ext")
                songJson.put("sourceFileName", song.sourceFileName)
                songJson.put("durationSeconds", song.durationSeconds)
                songJson.put("loop", song.loop)
                songJson.put("volume", song.volume.toDouble())
                songJson.put("sortOrder", song.sortOrder)
                songJson.put("trimStartSeconds", song.trimStartSeconds)
                songJson.put("trimEndSeconds", song.trimEndSeconds ?: JSONObject.NULL)
                songJson.put("loopStartSeconds", song.loopStartSeconds ?: JSONObject.NULL)
                songJson.put("loopEndSeconds", song.loopEndSeconds ?: JSONObject.NULL)
                songJson.put("silenceDetected", song.silenceDetected)
                songJson.put("loopDetected", song.loopDetected)
                songJson.put("loudnessLufs", song.loudnessLufs ?: JSONObject.NULL)
                songsJson.put(songJson)
            }
            categoryJson.put("songs", songsJson)
            categoriesJson.put(categoryJson)
        }
        root.put("categories", categoriesJson)
        return root
    }
}
