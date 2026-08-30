package com.takosasi.bgmjukeboxtool.backup

import android.content.Context
import android.net.Uri
import com.takosasi.bgmjukeboxtool.core.Slug
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.CategoryEntity
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import com.takosasi.bgmjukeboxtool.data.SongEntity
import java.io.File
import java.util.UUID
import java.util.zip.ZipFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * プロジェクトのインポート（FR-25）。[ProjectExporter] が書き出したzipだけを受け付ける。
 *
 * 復元は常に「新規プロジェクト」として行う。slug/soundEventId/UUIDはすべて新規生成する
 * （エクスポート側で意図的に書き出していないのと対になる方針）。loop/volume/trim/ループ点/
 * 検出フラグ/loudness/durationSeconds は project.json の値をそのまま信頼する
 * （バックアップ時点で検出・微調整が済んでいる想定で、再インポートではなく復元のため）。
 *
 * 検証：project.json が存在し、format/formatVersion が一致することを確認するまでは
 * Roomにもアプリ内ストレージにも一切書き込まない。復元途中で失敗した場合は、
 * 作りかけの新規プロジェクト行（カテゴリ/曲はCASCADEで巻き込まれる）と
 * `projects/<newId>/` ディレクトリを削除してから失敗を返す。
 */
object ProjectImporter {

    suspend fun import(context: Context, source: Uri): Result<Long> = runCatching {
        withContext(Dispatchers.IO) {
            val tempZip = File.createTempFile("bgmjb_import_", ".zip", context.cacheDir)
            try {
                context.contentResolver.openInputStream(source)?.use { input ->
                    tempZip.outputStream().use { output -> input.copyTo(output) }
                } ?: error("インポートファイルを読み込めませんでした")

                val root = ZipFile(tempZip).use { zip ->
                    val entry = zip.getEntry("project.json")
                        ?: error("project.json が見つかりません。有効なバックアップファイルではありません。")
                    val text = zip.getInputStream(entry).use { it.readBytes() }.toString(Charsets.UTF_8)
                    val parsed = runCatching { JSONObject(text) }
                        .getOrElse { error("project.json の形式が不正です。") }
                    if (parsed.optString("format") != ProjectExporter.FORMAT_MARKER ||
                        parsed.optInt("formatVersion", -1) != ProjectExporter.FORMAT_VERSION
                    ) {
                        error("対応していないバックアップ形式です。")
                    }
                    parsed
                }

                restoreProject(context, tempZip, root)
            } finally {
                tempZip.delete()
            }
        }
    }

    private suspend fun restoreProject(context: Context, zipFile: File, root: JSONObject): Long {
        val db = AppDatabase.get(context)
        val now = System.currentTimeMillis()
        val projectName = root.optString("name", "インポートしたプロジェクト")

        val projectSlug = Slug.uniqueSlug(projectName, db.projectDao().allSlugs().toSet(), fallback = "project")
        val newProjectId = db.projectDao().insert(
            ProjectEntity(
                name = projectName,
                slug = projectSlug,
                bpHeaderUuid = UUID.randomUUID().toString(),
                bpModuleUuid = UUID.randomUUID().toString(),
                bpScriptUuid = UUID.randomUUID().toString(),
                rpHeaderUuid = UUID.randomUUID().toString(),
                rpModuleUuid = UUID.randomUUID().toString(),
                createdAtEpochMs = now,
                updatedAtEpochMs = now,
            )
        )

        try {
            val sourceDir = File(context.filesDir, "projects/$newProjectId/source").apply { mkdirs() }
            val categorySlugsTaken = mutableSetOf<String>()
            val songSlugsTaken = mutableSetOf<String>()

            ZipFile(zipFile).use { zip ->
                val categoriesJson = root.getJSONArray("categories")
                for (ci in 0 until categoriesJson.length()) {
                    val categoryJson = categoriesJson.getJSONObject(ci)
                    val categoryName = categoryJson.optString("name", "カテゴリ")
                    val categorySlug = Slug.categorySlug(categoryName, categorySlugsTaken)
                    categorySlugsTaken += categorySlug

                    val newCategoryId = db.categoryDao().insert(
                        CategoryEntity(
                            projectId = newProjectId,
                            name = categoryName,
                            slug = categorySlug,
                            sortOrder = categoryJson.optInt("sortOrder", ci),
                        )
                    )

                    val songsJson = categoryJson.getJSONArray("songs")
                    for (si in 0 until songsJson.length()) {
                        val songJson = songsJson.getJSONObject(si)
                        val audioEntryPath = songJson.getString("audioEntry")
                        val displayName = songJson.optString("displayName", "曲")
                        val sourceFileNameOriginal = songJson.optString(
                            "sourceFileName",
                            audioEntryPath.substringAfterLast('/'),
                        )
                        val ext = sourceFileNameOriginal.substringAfterLast('.', "")
                        val sourceStem = sourceFileNameOriginal.substringBeforeLast('.', sourceFileNameOriginal)

                        val newSlug = Slug.songSlug(displayName, sourceStem, songSlugsTaken)
                        songSlugsTaken += newSlug
                        val newSourceFileName = if (ext.isNotEmpty()) "$newSlug.$ext" else newSlug

                        val audioEntry = zip.getEntry(audioEntryPath)
                            ?: error("音声データ($audioEntryPath)が見つかりません。バックアップが壊れています。")
                        zip.getInputStream(audioEntry).use { input ->
                            File(sourceDir, newSourceFileName).outputStream().use { output -> input.copyTo(output) }
                        }

                        db.songDao().insert(
                            SongEntity(
                                categoryId = newCategoryId,
                                displayName = displayName,
                                slug = newSlug,
                                soundEventId = Slug.soundEventId(newSlug),
                                sourceFileName = newSourceFileName,
                                durationSeconds = songJson.optDouble("durationSeconds", 0.0),
                                loop = songJson.optBoolean("loop", false),
                                volume = songJson.optDouble("volume", 1.0).toFloat(),
                                sortOrder = songJson.optInt("sortOrder", si),
                                trimStartSeconds = songJson.optDouble("trimStartSeconds", 0.0),
                                trimEndSeconds = songJson.optNullableDouble("trimEndSeconds"),
                                loopStartSeconds = songJson.optNullableDouble("loopStartSeconds"),
                                loopEndSeconds = songJson.optNullableDouble("loopEndSeconds"),
                                silenceDetected = songJson.optBoolean("silenceDetected", false),
                                loopDetected = songJson.optBoolean("loopDetected", false),
                                loudnessLufs = songJson.optNullableDouble("loudnessLufs"),
                            )
                        )
                    }
                }
            }

            return newProjectId
        } catch (t: Throwable) {
            db.projectDao().get(newProjectId)?.let { db.projectDao().delete(it) }
            File(context.filesDir, "projects/$newProjectId").deleteRecursively()
            throw t
        }
    }

    private fun JSONObject.optNullableDouble(name: String): Double? =
        if (isNull(name)) null else optDouble(name)
}
