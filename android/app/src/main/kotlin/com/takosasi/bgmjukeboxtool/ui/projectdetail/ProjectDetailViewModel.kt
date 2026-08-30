package com.takosasi.bgmjukeboxtool.ui.projectdetail

import android.app.Application
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.takosasi.bgmjukeboxtool.core.LimitError
import com.takosasi.bgmjukeboxtool.core.Slug
import com.takosasi.bgmjukeboxtool.core.checkCanAddCategory
import com.takosasi.bgmjukeboxtool.core.checkCanAddSong
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.CategoryEntity
import com.takosasi.bgmjukeboxtool.data.ProjectWithCategories
import com.takosasi.bgmjukeboxtool.data.SongEntity
import com.takosasi.bgmjukeboxtool.generate.OutputLocationStore
import com.takosasi.bgmjukeboxtool.importer.AudioImporter
import com.takosasi.bgmjukeboxtool.importer.FolderImporter
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * プロジェクト詳細画面（カテゴリ/曲のCRUD・並べ替え・取り込み）のViewModel。
 * projectId は内部状態に持たず、呼び出し側（画面）が nav 引数からそのまま渡す
 * ステートレスな設計にして、Flow の再購読管理をシンプルにしている。
 */
class ProjectDetailViewModel(application: Application) : AndroidViewModel(application) {
    private val db = AppDatabase.get(application)
    private val importer = AudioImporter(application)

    var errorMessage by mutableStateOf<String?>(null)
        private set

    fun clearError() {
        errorMessage = null
    }

    /** エラーではない完了報告（フォルダ一括インポートの結果など）向けの軽量な通知state。 */
    var infoMessage by mutableStateOf<String?>(null)
        private set

    fun clearInfo() {
        infoMessage = null
    }

    fun observeProject(projectId: Long): Flow<ProjectWithCategories?> =
        db.projectDao().observeWithCategories(projectId)

    private suspend fun touchProject(projectId: Long) {
        db.projectDao().get(projectId)?.let { p ->
            db.projectDao().update(p.copy(updatedAtEpochMs = System.currentTimeMillis()))
        }
    }

    fun addCategory(projectId: Long, name: String) {
        viewModelScope.launch {
            try {
                val count = db.categoryDao().countForProject(projectId)
                checkCanAddCategory(count)
                val slug = Slug.categorySlug(name, db.categoryDao().slugsForProject(projectId).toSet())
                db.categoryDao().insert(
                    CategoryEntity(projectId = projectId, name = name, slug = slug, sortOrder = count)
                )
                touchProject(projectId)
            } catch (e: LimitError) {
                errorMessage = e.message
            }
        }
    }

    fun renameCategory(category: CategoryEntity, newName: String) {
        viewModelScope.launch { db.categoryDao().update(category.copy(name = newName)) }
    }

    fun deleteCategory(projectId: Long, category: CategoryEntity) {
        viewModelScope.launch {
            val songs = db.songDao().observeForCategory(category.id).first()
            songs.forEach { deleteSongFile(projectId, it) }
            db.categoryDao().delete(category)
            touchProject(projectId)
        }
    }

    fun moveCategory(list: List<CategoryEntity>, index: Int, delta: Int) {
        val target = index + delta
        if (target < 0 || target >= list.size) return
        val a = list[index]
        val b = list[target]
        viewModelScope.launch {
            db.categoryDao().updateSortOrder(a.id, b.sortOrder)
            db.categoryDao().updateSortOrder(b.id, a.sortOrder)
        }
    }

    /**
     * ドラッグ&ドロップ後の最終順序をまとめて保存する。渡された順序のcategoryIdをそのまま信頼するため、
     * カテゴリをまたいだドラッグ（曲を別カテゴリへ移す）もこの1関数で自然に扱える。
     */
    fun reorderSongs(newOrder: List<SongEntity>) {
        viewModelScope.launch {
            val grouped = LinkedHashMap<Long, MutableList<SongEntity>>()
            for (song in newOrder) grouped.getOrPut(song.categoryId) { mutableListOf() }.add(song)
            for (songsInCategory in grouped.values) {
                songsInCategory.forEachIndexed { index, song ->
                    db.songDao().update(song.copy(sortOrder = index))
                }
            }
        }
    }

    /** プロジェクト名の変更。slugは初回作成時のまま変えない（他の名前変更系と同じ方針）。 */
    fun renameProject(projectId: Long, newName: String) {
        viewModelScope.launch {
            val project = db.projectDao().get(projectId) ?: return@launch
            db.projectDao().update(project.copy(name = newName, updatedAtEpochMs = System.currentTimeMillis()))
        }
    }

    /** 生成した.mcaddonの出力先(SAF)を設定・記憶する。FR-19。 */
    fun setOutputLocation(projectId: Long, treeUri: Uri) {
        viewModelScope.launch {
            val project = db.projectDao().get(projectId) ?: return@launch
            OutputLocationStore.save(getApplication(), project, db.projectDao(), treeUri)
        }
    }

    /** Vorbisエンコード品質を変更する。差分キャッシュのキーに品質を含めているため、次回生成時に自動で再エンコードされる。 */
    fun setAudioQuality(projectId: Long, qualityKey: String) {
        viewModelScope.launch {
            val project = db.projectDao().get(projectId) ?: return@launch
            db.projectDao().update(project.copy(audioQualityKey = qualityKey))
        }
    }

    fun updateSongDisplayName(song: SongEntity, newName: String) {
        viewModelScope.launch { db.songDao().update(song.copy(displayName = newName)) }
    }

    fun updateSongLoop(song: SongEntity, loop: Boolean) {
        viewModelScope.launch { db.songDao().update(song.copy(loop = loop)) }
    }

    fun updateSongVolume(song: SongEntity, volume: Float) {
        viewModelScope.launch { db.songDao().update(song.copy(volume = volume)) }
    }

    fun deleteSong(projectId: Long, song: SongEntity) {
        viewModelScope.launch {
            deleteSongFile(projectId, song)
            db.songDao().delete(song)
            touchProject(projectId)
        }
    }

    private fun deleteSongFile(projectId: Long, song: SongEntity) {
        val sourceDir = getApplication<Application>().filesDir.resolve("projects/$projectId/source")
        if (song.sourceFileName.isNotEmpty()) {
            sourceDir.resolve(song.sourceFileName).delete()
        }
        song.artworkFileName?.let { sourceDir.resolve(it).delete() }
    }

    /** 複数ファイルの一括取り込み。上限超過はその時点で打ち切り、失敗はまとめて表示する。 */
    fun importSongs(projectId: Long, categoryId: Long, categoryName: String, uris: List<Uri>) {
        viewModelScope.launch {
            var existingSlugs = db.songDao().slugsForProject(projectId).toSet()
            var count = db.songDao().countForCategory(categoryId)
            val failures = mutableListOf<String>()
            for (uri in uris) {
                try {
                    checkCanAddSong(count, categoryName)
                } catch (e: LimitError) {
                    failures += e.message.orEmpty()
                    break
                }
                when (val result = importer.import(uri, projectId, categoryId, count, existingSlugs)) {
                    is AudioImporter.Result.Success -> {
                        db.songDao().insert(result.song)
                        existingSlugs = existingSlugs + result.song.slug
                        count++
                    }
                    is AudioImporter.Result.Failure -> failures += result.message
                }
            }
            if (failures.isNotEmpty()) errorMessage = failures.joinToString("\n")
            touchProject(projectId)
        }
    }

    /** フォルダを丸ごと取り込み、直下のサブフォルダをそれぞれカテゴリに変換する（PC版「フォルダごと追加」相当）。 */
    fun importFolderTree(projectId: Long, treeUri: Uri) {
        viewModelScope.launch {
            val result = FolderImporter(getApplication()).importTree(projectId, treeUri)
            val summary = mutableListOf(
                "${result.createdCategories}件のカテゴリ、${result.importedSongs}曲を取り込みました。",
            )
            summary += result.warnings
            infoMessage = summary.joinToString("\n")
            touchProject(projectId)
        }
    }
}
