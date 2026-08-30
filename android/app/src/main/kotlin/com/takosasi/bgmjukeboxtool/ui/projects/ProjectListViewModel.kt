package com.takosasi.bgmjukeboxtool.ui.projects

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.takosasi.bgmjukeboxtool.core.Slug
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import java.util.UUID

class ProjectListViewModel(application: Application) : AndroidViewModel(application) {
    private val db = AppDatabase.get(application)

    val projects: StateFlow<List<ProjectEntity>> =
        db.projectDao().observeAll()
            .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /**
     * 新規プロジェクト作成。5つのUUIDはここで確定し、以後変更しない
     * （Agent Cの生成パイプラインがそのまま読み、versionPatchのみ+1する前提）。
     */
    fun createProject(name: String, onCreated: (Long) -> Unit) {
        viewModelScope.launch {
            val taken = db.projectDao().allSlugs().toSet()
            val slug = Slug.uniqueSlug(name, taken, fallback = "project")
            val now = System.currentTimeMillis()
            val entity = ProjectEntity(
                name = name,
                slug = slug,
                bpHeaderUuid = UUID.randomUUID().toString(),
                bpModuleUuid = UUID.randomUUID().toString(),
                bpScriptUuid = UUID.randomUUID().toString(),
                rpHeaderUuid = UUID.randomUUID().toString(),
                rpModuleUuid = UUID.randomUUID().toString(),
                createdAtEpochMs = now,
                updatedAtEpochMs = now,
            )
            val id = db.projectDao().insert(entity)
            onCreated(id)
        }
    }

    fun deleteProject(project: ProjectEntity) {
        viewModelScope.launch {
            db.projectDao().delete(project)
            // カスケードでcategories/songsの行は消えるが、private storage上の原本ファイルは
            // 手動で掃除する（importerが書き込む projects/$id/ 配下はこのVMの管轄）。
            getApplication<Application>().filesDir.resolve("projects/${project.id}").deleteRecursively()
        }
    }
}
