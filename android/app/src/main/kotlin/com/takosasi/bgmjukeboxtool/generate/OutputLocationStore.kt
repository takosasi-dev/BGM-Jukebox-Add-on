package com.takosasi.bgmjukeboxtool.generate

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import com.takosasi.bgmjukeboxtool.data.ProjectDao
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import java.io.File

/**
 * SAF出力先の記憶（FR-19、Persistable URI Permissions）。
 *
 * `ActivityResultContracts.OpenDocumentTree()` の起動自体はUI側の責務。ここが提供するのは
 * 「ピッカーが返したUriを永続化する」処理と、「記憶済みのツリーへ実際にファイルを書き込む」処理。
 * `androidx.documentfile` は依存に追加せず、`DocumentsContract` だけで完結させる。
 */
object OutputLocationStore {
    private const val PREFS_NAME = "output_locations"

    private fun prefs(context: Context) = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private fun prefKey(projectId: Long) = "output_tree_uri_$projectId"

    fun get(context: Context, projectId: Long): Uri? =
        prefs(context).getString(prefKey(projectId), null)?.let(Uri::parse)

    /** 記憶済みツリーのフォルダ表示名をUIに出す用。取得できなければnull。 */
    fun displayName(context: Context, treeUri: Uri): String? {
        val treeDocumentId = DocumentsContract.getTreeDocumentId(treeUri)
        val docUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, treeDocumentId)
        return try {
            context.contentResolver.query(
                docUri,
                arrayOf(DocumentsContract.Document.COLUMN_DISPLAY_NAME),
                null,
                null,
                null,
            )?.use { cursor -> if (cursor.moveToFirst()) cursor.getString(0) else null }
        } catch (e: Exception) {
            null
        }
    }

    /** ユーザーがピッカーで新しい出力先を選んだ直後に呼ぶ。読み書き権限を永続化し、prefsとDB両方へ保存する。 */
    suspend fun save(context: Context, project: ProjectEntity, projectDao: ProjectDao, treeUri: Uri) {
        context.contentResolver.takePersistableUriPermission(
            treeUri,
            Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
        )
        prefs(context).edit().putString(prefKey(project.id), treeUri.toString()).apply()
        projectDao.update(project.copy(outputTreeUri = treeUri.toString()))
    }

    /**
     * `treeUri` 直下へ `fileName` として書き込む（同名の既存ドキュメントがあれば削除して上書き）。
     * ファイル名は事前に [sanitizeFileName] で無害化しておくこと。
     */
    fun writeToTree(context: Context, treeUri: Uri, fileName: String, source: File) {
        val resolver = context.contentResolver
        val treeDocumentId = DocumentsContract.getTreeDocumentId(treeUri)
        val rootDocUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, treeDocumentId)
        val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, treeDocumentId)

        var existing: Uri? = null
        resolver.query(
            childrenUri,
            arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME),
            null,
            null,
            null,
        )?.use { cursor ->
            val idIndex = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DOCUMENT_ID)
            val nameIndex = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DISPLAY_NAME)
            while (cursor.moveToNext()) {
                if (cursor.getString(nameIndex) == fileName) {
                    existing = DocumentsContract.buildDocumentUriUsingTree(treeUri, cursor.getString(idIndex))
                    break
                }
            }
        }
        existing?.let { DocumentsContract.deleteDocument(resolver, it) }

        val newDocUri = DocumentsContract.createDocument(resolver, rootDocUri, "application/octet-stream", fileName)
            ?: error("出力先にファイルを作成できませんでした")
        resolver.openOutputStream(newDocUri)?.use { output ->
            source.inputStream().use { it.copyTo(output) }
        } ?: error("出力先への書き込みストリームを開けませんでした")
    }

    /** SAF/一般的なファイルシステムで使えない文字を除去する。 */
    fun sanitizeFileName(name: String): String = name.replace(Regex("[<>:\"/\\\\|?*]"), "_")
}
