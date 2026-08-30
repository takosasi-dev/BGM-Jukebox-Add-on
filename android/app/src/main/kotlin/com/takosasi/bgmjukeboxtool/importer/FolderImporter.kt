package com.takosasi.bgmjukeboxtool.importer

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import com.takosasi.bgmjukeboxtool.core.LimitError
import com.takosasi.bgmjukeboxtool.core.Limits
import com.takosasi.bgmjukeboxtool.core.Slug
import com.takosasi.bgmjukeboxtool.core.checkCanAddCategory
import com.takosasi.bgmjukeboxtool.core.checkCanAddSong
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.CategoryEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * SAFで選んだフォルダの直下サブフォルダをそれぞれカテゴリとして一括取り込みする（PC版「フォルダごと追加」相当）。
 * ルート直下に直接置かれた音声ファイル（サブフォルダに入っていないもの）はPC版同様に対象外とし、
 * 件数だけ警告として返す。`androidx.documentfile`は使わず`DocumentsContract`のみで完結させる
 * （[com.takosasi.bgmjukeboxtool.generate.OutputLocationStore]と同じ方針）。
 */
class FolderImporter(private val context: Context) {

    data class Result(val createdCategories: Int, val importedSongs: Int, val warnings: List<String>)

    private data class ChildDoc(val documentId: String, val name: String, val isDirectory: Boolean)

    suspend fun importTree(projectId: Long, treeUri: Uri): Result = withContext(Dispatchers.IO) {
        val db = AppDatabase.get(context)
        val audioImporter = AudioImporter(context)
        val warnings = mutableListOf<String>()

        val rootChildren = listChildren(treeUri, DocumentsContract.getTreeDocumentId(treeUri))
        val looseFileCount = rootChildren.count { !it.isDirectory }
        if (looseFileCount > 0) {
            warnings += "選んだフォルダ直下に置かれた$looseFileCount 件のファイルはスキップしました（サブフォルダの中身だけを取り込みます）"
        }

        var categoryCount = db.categoryDao().countForProject(projectId)
        val existingCategorySlugs = db.categoryDao().slugsForProject(projectId).toSet().toMutableSet()
        var existingSongSlugs = db.songDao().slugsForProject(projectId).toSet()
        var createdCategories = 0
        var importedSongs = 0

        for (folder in rootChildren.filter { it.isDirectory }) {
            try {
                checkCanAddCategory(categoryCount)
            } catch (e: LimitError) {
                warnings += e.message.orEmpty()
                break
            }

            val categorySlug = Slug.categorySlug(folder.name, existingCategorySlugs)
            existingCategorySlugs += categorySlug
            val categoryId = db.categoryDao().insert(
                CategoryEntity(projectId = projectId, name = folder.name, slug = categorySlug, sortOrder = categoryCount)
            )
            categoryCount++
            createdCategories++

            val audioFiles = listChildren(treeUri, folder.documentId)
                .filter { !it.isDirectory && Limits.isSupportedExtension(it.name) }

            var songSortOrder = 0
            for (file in audioFiles) {
                try {
                    checkCanAddSong(songSortOrder, folder.name)
                } catch (e: LimitError) {
                    warnings += e.message.orEmpty()
                    break
                }
                val fileUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, file.documentId)
                when (val result = audioImporter.import(fileUri, projectId, categoryId, songSortOrder, existingSongSlugs)) {
                    is AudioImporter.Result.Success -> {
                        db.songDao().insert(result.song)
                        existingSongSlugs = existingSongSlugs + result.song.slug
                        songSortOrder++
                        importedSongs++
                    }
                    is AudioImporter.Result.Failure -> warnings += "${folder.name}/${file.name}: ${result.message}"
                }
            }
        }

        Result(createdCategories, importedSongs, warnings)
    }

    private fun listChildren(treeUri: Uri, parentDocumentId: String): List<ChildDoc> {
        val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentDocumentId)
        val result = mutableListOf<ChildDoc>()
        context.contentResolver.query(
            childrenUri,
            arrayOf(
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE,
            ),
            null,
            null,
            null,
        )?.use { cursor ->
            while (cursor.moveToNext()) {
                result += ChildDoc(
                    documentId = cursor.getString(0),
                    name = cursor.getString(1),
                    isDirectory = cursor.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR,
                )
            }
        }
        return result
    }
}
