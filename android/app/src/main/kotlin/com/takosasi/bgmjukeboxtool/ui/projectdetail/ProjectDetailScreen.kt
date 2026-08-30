package com.takosasi.bgmjukeboxtool.ui.projectdetail

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Build
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewmodel.compose.viewModel
import com.takosasi.bgmjukeboxtool.core.AudioQuality
import com.takosasi.bgmjukeboxtool.core.Limits
import com.takosasi.bgmjukeboxtool.data.CategoryEntity
import com.takosasi.bgmjukeboxtool.data.CategoryWithSongs
import com.takosasi.bgmjukeboxtool.data.SongEntity
import com.takosasi.bgmjukeboxtool.generate.GenerationProgress
import com.takosasi.bgmjukeboxtool.generate.GenerationService
import com.takosasi.bgmjukeboxtool.generate.McaddonOpener
import com.takosasi.bgmjukeboxtool.generate.OutputLocationStore
import com.takosasi.bgmjukeboxtool.ui.EmptyState
import java.io.File
import sh.calvin.reorderable.ReorderableItem
import sh.calvin.reorderable.rememberReorderableLazyListState

/**
 * プロジェクト詳細画面（FR-03/04/06/07）。カテゴリと曲を1本のLazyColumnへ平坦化し、
 * `reorderable`ライブラリで曲をドラッグ移動できるようにしている。カテゴリをまたいだドラッグは
 * そのまま「曲の所属カテゴリ変更」として扱う（[resolveCategoryAssignment]参照）。
 * 検索中（[searchQuery]が非空）はドラッグを無効化し、一致した曲を含むカテゴリだけを表示する。
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProjectDetailScreen(
    projectId: Long,
    onBack: () -> Unit,
    onOpenSong: (Long) -> Unit,
    onOpenPlayer: (Long) -> Unit,
    onOpenBackup: () -> Unit,
    vm: ProjectDetailViewModel = viewModel(),
) {
    val data by remember(projectId) { vm.observeProject(projectId) }.collectAsState(initial = null)
    val project = data?.project
    val categories = data?.categories.orEmpty().sortedBy { it.category.sortOrder }

    var showAddCategoryDialog by remember { mutableStateOf(false) }
    var pendingImportCategory by remember { mutableStateOf<Pair<Long, String>?>(null) }
    var searchQuery by remember { mutableStateOf("") }
    var menuExpanded by remember { mutableStateOf(false) }
    var showQualityDialog by remember { mutableStateOf(false) }
    var showRenameProjectDialog by remember { mutableStateOf(false) }
    val expanded = remember { mutableStateMapOf<Long, Boolean>() }

    val importLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        val target = pendingImportCategory
        if (target != null && uris.isNotEmpty()) {
            vm.importSongs(projectId, target.first, target.second, uris)
        }
        pendingImportCategory = null
    }

    val context = LocalContext.current
    val notificationPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* 拒否されても生成自体は続行する（通知が出ないだけ） */ }

    val outputLocationLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenDocumentTree(),
    ) { uri -> if (uri != null) vm.setOutputLocation(projectId, uri) }
    val outputFolderName = remember(project?.outputTreeUri) {
        project?.outputTreeUri?.let { OutputLocationStore.displayName(context, Uri.parse(it)) }
    }

    val folderImportLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenDocumentTree(),
    ) { uri -> if (uri != null) vm.importFolderTree(projectId, uri) }

    fun openInMinecraft() {
        val file = File(context.filesDir, "projects/$projectId/last_generated.mcaddon")
        try {
            context.startActivity(McaddonOpener.viewIntent(context, file))
        } catch (e: Exception) {
            Toast.makeText(context, "Minecraftが見つかりませんでした", Toast.LENGTH_SHORT).show()
        }
    }

    fun startGeneration() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        context.startForegroundService(
            Intent(context, GenerationService::class.java)
                .putExtra(GenerationService.EXTRA_PROJECT_ID, projectId),
        )
        Toast.makeText(context, "生成を開始しました。進捗と結果は通知でお知らせします。", Toast.LENGTH_SHORT).show()
    }

    val query = searchQuery.trim()
    val computedRows = buildRows(categories, expanded, query)
    var rows by remember { mutableStateOf(computedRows) }
    LaunchedEffect(computedRows) { rows = computedRows }

    val lazyListState = rememberLazyListState()
    val reorderableState = rememberReorderableLazyListState(lazyListState) { from, to ->
        val fromIndex = rows.indexOfFirst { it.key() == from.key }
        val toIndex = rows.indexOfFirst { it.key() == to.key }
        if (fromIndex != -1 && toIndex != -1 && rows[fromIndex] is ProjectRow.SongItem) {
            rows = rows.toMutableList().apply { add(toIndex, removeAt(fromIndex)) }
        }
    }

    val progress by GenerationProgress.state.collectAsState()

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(project?.name ?: "読み込み中…") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "戻る")
                    }
                },
                actions = {
                    IconButton(onClick = { showAddCategoryDialog = true }) {
                        Icon(Icons.Default.Add, contentDescription = "カテゴリを追加")
                    }
                    Box {
                        IconButton(onClick = { menuExpanded = true }) {
                            Icon(Icons.Default.MoreVert, contentDescription = "その他")
                        }
                        DropdownMenu(expanded = menuExpanded, onDismissRequest = { menuExpanded = false }) {
                            DropdownMenuItem(
                                text = { Text("プロジェクト名を変更") },
                                onClick = {
                                    menuExpanded = false
                                    showRenameProjectDialog = true
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("フォルダから一括インポート") },
                                onClick = {
                                    menuExpanded = false
                                    folderImportLauncher.launch(null)
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("出力先を設定") },
                                onClick = {
                                    menuExpanded = false
                                    outputLocationLauncher.launch(null)
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("音質を設定") },
                                onClick = {
                                    menuExpanded = false
                                    showQualityDialog = true
                                },
                            )
                            DropdownMenuItem(
                                text = { Text("バックアップ") },
                                onClick = {
                                    menuExpanded = false
                                    onOpenBackup()
                                },
                            )
                        }
                    }
                },
            )
        },
        floatingActionButton = {
            ExtendedFloatingActionButton(
                onClick = { startGeneration() },
                icon = { Icon(Icons.Default.Build, contentDescription = null) },
                text = { Text("生成") },
            )
        },
    ) { padding ->
        if (categories.isEmpty()) {
            EmptyState(
                icon = Icons.AutoMirrored.Filled.List,
                title = "まだカテゴリがありません",
                message = "右上の + からカテゴリを作り、曲を追加しましょう",
                modifier = Modifier.fillMaxSize().padding(padding),
            )
        } else {
            Column(modifier = Modifier.fillMaxSize().padding(padding)) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
                ) {
                    Icon(
                        Icons.Default.LocationOn,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        text = outputFolderName?.let { "出力先: $it" } ?: "出力先が未設定です（アプリ内にのみ保存されます）",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.weight(1f).padding(start = 4.dp),
                    )
                    TextButton(onClick = { outputLocationLauncher.launch(null) }) {
                        Text(if (outputFolderName != null) "変更" else "設定")
                    }
                }
                if (project?.generated == true) {
                    TextButton(
                        onClick = { openInMinecraft() },
                        modifier = Modifier.padding(horizontal = 4.dp),
                    ) {
                        Text("Minecraftで開く")
                    }
                }
                OutlinedTextField(
                    value = searchQuery,
                    onValueChange = { searchQuery = it },
                    label = { Text("曲名で検索") },
                    leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().padding(8.dp),
                )
                progress?.let { p ->
                    if (p.projectId == projectId) {
                        Column(modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp)) {
                            Text(p.message, style = MaterialTheme.typography.bodySmall)
                            if (p.indeterminate) {
                                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                            } else {
                                val fraction = if (p.total > 0) p.done / p.total.toFloat() else 0f
                                LinearProgressIndicator(progress = { fraction }, modifier = Modifier.fillMaxWidth())
                            }
                        }
                    }
                }
                LazyColumn(state = lazyListState, modifier = Modifier.weight(1f)) {
                    rows.forEach { row ->
                        when (row) {
                            is ProjectRow.Header -> item(key = row.key()) {
                                CategoryHeaderRow(
                                    category = row.category,
                                    songCount = row.songCount,
                                    isFirst = row.isFirst,
                                    isLast = row.isLast,
                                    expanded = row.expanded,
                                    searchActive = query.isNotBlank(),
                                    onToggleExpand = {
                                        val id = row.category.id
                                        expanded[id] = !(expanded[id] ?: false)
                                    },
                                    onRename = { newName -> vm.renameCategory(row.category, newName) },
                                    onDelete = { vm.deleteCategory(projectId, row.category) },
                                    onMoveUp = {
                                        val index = categories.indexOfFirst { it.category.id == row.category.id }
                                        vm.moveCategory(categories.map { it.category }, index, -1)
                                    },
                                    onMoveDown = {
                                        val index = categories.indexOfFirst { it.category.id == row.category.id }
                                        vm.moveCategory(categories.map { it.category }, index, 1)
                                    },
                                    onAddSong = {
                                        pendingImportCategory = row.category.id to row.category.name
                                        importLauncher.launch(arrayOf("audio/*"))
                                    },
                                )
                            }

                            is ProjectRow.SongItem -> item(key = row.key()) {
                                ReorderableItem(reorderableState, key = row.key()) { isDragging ->
                                    val dragHandleModifier = if (query.isBlank()) {
                                        Modifier.draggableHandle(
                                            onDragStopped = { vm.reorderSongs(resolveCategoryAssignment(rows)) },
                                        )
                                    } else {
                                        Modifier
                                    }
                                    SongRow(
                                        projectId = projectId,
                                        song = row.song,
                                        isDragging = isDragging,
                                        searchActive = query.isNotBlank(),
                                        dragHandleModifier = dragHandleModifier,
                                        onClick = { onOpenSong(row.song.id) },
                                        onPreview = { onOpenPlayer(row.song.id) },
                                        onDelete = { vm.deleteSong(projectId, row.song) },
                                        onToggleLoop = { vm.updateSongLoop(row.song, it) },
                                        onVolumeChange = { vm.updateSongVolume(row.song, it) },
                                        onRename = { vm.updateSongDisplayName(row.song, it) },
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    vm.errorMessage?.let { message ->
        AlertDialog(
            onDismissRequest = { vm.clearError() },
            title = { Text("エラー") },
            text = { Text(message) },
            confirmButton = { TextButton(onClick = { vm.clearError() }) { Text("OK") } },
        )
    }

    vm.infoMessage?.let { message ->
        AlertDialog(
            onDismissRequest = { vm.clearInfo() },
            title = { Text("インポート結果") },
            text = { Text(message) },
            confirmButton = { TextButton(onClick = { vm.clearInfo() }) { Text("OK") } },
        )
    }

    if (showRenameProjectDialog && project != null) {
        var name by remember { mutableStateOf(project.name) }
        AlertDialog(
            onDismissRequest = { showRenameProjectDialog = false },
            title = { Text("プロジェクト名を変更") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("プロジェクト名") })
            },
            confirmButton = {
                TextButton(onClick = {
                    if (name.isNotBlank()) vm.renameProject(projectId, name)
                    showRenameProjectDialog = false
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { showRenameProjectDialog = false }) { Text("キャンセル") } },
        )
    }

    if (showAddCategoryDialog) {
        var name by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { showAddCategoryDialog = false },
            title = { Text("新規カテゴリ") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("カテゴリ名") })
            },
            confirmButton = {
                TextButton(onClick = {
                    if (name.isNotBlank()) vm.addCategory(projectId, name)
                    showAddCategoryDialog = false
                }) { Text("作成") }
            },
            dismissButton = { TextButton(onClick = { showAddCategoryDialog = false }) { Text("キャンセル") } },
        )
    }

    if (showQualityDialog && project != null) {
        val currentQuality = AudioQuality.fromKey(project.audioQualityKey)
        AlertDialog(
            onDismissRequest = { showQualityDialog = false },
            title = { Text("音質を設定") },
            text = {
                Column(Modifier.selectableGroup()) {
                    AudioQuality.entries.forEach { option ->
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .selectable(
                                    selected = option == currentQuality,
                                    onClick = {
                                        vm.setAudioQuality(projectId, option.key)
                                        showQualityDialog = false
                                    },
                                    role = Role.RadioButton,
                                )
                                .padding(vertical = 8.dp),
                        ) {
                            RadioButton(selected = option == currentQuality, onClick = null)
                            Text(option.label, modifier = Modifier.padding(start = 8.dp))
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { showQualityDialog = false }) { Text("閉じる") }
            },
        )
    }
}

/** カテゴリ見出し行と、その下に続く曲の行を1本のLazyColumnで表すための平坦化モデル。 */
private sealed interface ProjectRow {
    fun key(): String

    data class Header(
        val category: CategoryEntity,
        val songCount: Int,
        val isFirst: Boolean,
        val isLast: Boolean,
        val expanded: Boolean,
    ) : ProjectRow {
        override fun key() = "cat-${category.id}"
    }

    data class SongItem(val song: SongEntity) : ProjectRow {
        override fun key() = "song-${song.id}"
    }
}

/** 検索中は一致した曲を含むカテゴリだけを強制展開し、他は表示から外す。 */
private fun buildRows(
    categories: List<CategoryWithSongs>,
    expanded: Map<Long, Boolean>,
    query: String,
): List<ProjectRow> = buildList {
    categories.forEachIndexed { index, categoryWithSongs ->
        val matchingSongs = categoryWithSongs.songs.sortedBy { it.sortOrder }.filter {
            query.isBlank() || it.displayName.contains(query, ignoreCase = true)
        }
        if (query.isNotBlank() && matchingSongs.isEmpty()) return@forEachIndexed

        val isExpanded = if (query.isNotBlank()) true else (expanded[categoryWithSongs.category.id] ?: false)
        add(
            ProjectRow.Header(
                category = categoryWithSongs.category,
                songCount = categoryWithSongs.songs.size,
                isFirst = index == 0,
                isLast = index == categories.lastIndex,
                expanded = isExpanded,
            )
        )
        if (isExpanded) {
            matchingSongs.forEach { add(ProjectRow.SongItem(it)) }
        }
    }
}

/**
 * ドラッグ後の平坦な行順から、各曲の「直前に出てきたカテゴリ見出し」を所属カテゴリとして解決する。
 * これにより、カテゴリをまたいだドラッグがそのまま曲の移動として成立する。
 */
private fun resolveCategoryAssignment(rows: List<ProjectRow>): List<SongEntity> {
    val result = mutableListOf<SongEntity>()
    var currentCategoryId: Long? = null
    for (row in rows) {
        when (row) {
            is ProjectRow.Header -> currentCategoryId = row.category.id
            is ProjectRow.SongItem -> {
                val categoryId = currentCategoryId ?: continue
                result += if (row.song.categoryId == categoryId) row.song else row.song.copy(categoryId = categoryId)
            }
        }
    }
    return result
}

@Composable
private fun CategoryHeaderRow(
    category: CategoryEntity,
    songCount: Int,
    isFirst: Boolean,
    isLast: Boolean,
    expanded: Boolean,
    searchActive: Boolean,
    onToggleExpand: () -> Unit,
    onRename: (String) -> Unit,
    onDelete: () -> Unit,
    onMoveUp: () -> Unit,
    onMoveDown: () -> Unit,
    onAddSong: () -> Unit,
) {
    var showRenameDialog by remember { mutableStateOf(false) }
    var showDeleteConfirm by remember { mutableStateOf(false) }

    Card(modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp)) {
        Column(modifier = Modifier.padding(8.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth().clickable(enabled = !searchActive, onClick = onToggleExpand),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    "${category.name}（$songCount/${Limits.MAX_SONGS_PER_CATEGORY}）",
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = onMoveUp, enabled = !isFirst) {
                    Icon(Icons.Default.KeyboardArrowUp, contentDescription = "上へ")
                }
                IconButton(onClick = onMoveDown, enabled = !isLast) {
                    Icon(Icons.Default.KeyboardArrowDown, contentDescription = "下へ")
                }
                IconButton(onClick = { showRenameDialog = true }) {
                    Icon(Icons.Default.Edit, contentDescription = "名前を変更")
                }
                IconButton(onClick = { showDeleteConfirm = true }) {
                    Icon(Icons.Default.Delete, contentDescription = "削除")
                }
                if (!searchActive) {
                    Icon(
                        Icons.Default.ArrowDropDown,
                        contentDescription = null,
                        modifier = Modifier.rotate(if (expanded) 180f else 0f),
                    )
                }
            }

            if (expanded) {
                TextButton(onClick = onAddSong) {
                    Icon(Icons.Default.Add, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("曲を追加")
                }
            }
        }
    }

    if (showRenameDialog) {
        var name by remember { mutableStateOf(category.name) }
        AlertDialog(
            onDismissRequest = { showRenameDialog = false },
            title = { Text("カテゴリ名を変更") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("カテゴリ名") })
            },
            confirmButton = {
                TextButton(onClick = {
                    if (name.isNotBlank()) onRename(name)
                    showRenameDialog = false
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { showRenameDialog = false }) { Text("キャンセル") } },
        )
    }

    if (showDeleteConfirm) {
        AlertDialog(
            onDismissRequest = { showDeleteConfirm = false },
            title = { Text("カテゴリを削除しますか？") },
            text = { Text("「${category.name}」内の曲もすべて削除されます。") },
            confirmButton = {
                TextButton(onClick = { onDelete(); showDeleteConfirm = false }) { Text("削除") }
            },
            dismissButton = { TextButton(onClick = { showDeleteConfirm = false }) { Text("キャンセル") } },
        )
    }
}

@Composable
private fun SongRow(
    projectId: Long,
    song: SongEntity,
    isDragging: Boolean,
    searchActive: Boolean,
    dragHandleModifier: Modifier,
    onClick: () -> Unit,
    onPreview: () -> Unit,
    onDelete: () -> Unit,
    onToggleLoop: (Boolean) -> Unit,
    onVolumeChange: (Float) -> Unit,
    onRename: (String) -> Unit,
) {
    var showRenameDialog by remember { mutableStateOf(false) }
    val context = LocalContext.current
    val artwork = remember(song.artworkFileName) {
        song.artworkFileName?.let { fileName ->
            val file = File(context.filesDir, "projects/$projectId/source/$fileName")
            if (!file.exists()) return@let null
            val bitmap = BitmapFactory.decodeFile(file.absolutePath) ?: return@let null
            SongArtwork(bitmap.asImageBitmap(), averageColor(bitmap))
        }
    }
    val rowBackground = if (isDragging) MaterialTheme.colorScheme.surfaceVariant else Color.Transparent

    // ジャケットの色をアクセントバーとして反映（Spotify/YouTube Musicのアルバムアート連動配色を参考）。
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(rowBackground)
            .padding(start = 16.dp, top = 4.dp, bottom = 4.dp)
            .height(IntrinsicSize.Min),
    ) {
        Box(
            modifier = Modifier
                .fillMaxHeight()
                .width(4.dp)
                .background(artwork?.accentColor ?: Color.Transparent, RoundedCornerShape(2.dp)),
        )
        Spacer(modifier = Modifier.width(12.dp))
        Column(modifier = Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                if (artwork != null) {
                    Image(
                        bitmap = artwork.image,
                        contentDescription = null,
                        modifier = Modifier.size(40.dp).clip(RoundedCornerShape(4.dp)),
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                }
                Text(
                    "${song.displayName} (${formatDuration(song.durationSeconds)}, ${formatLufs(song.loudnessLufs)})",
                    modifier = Modifier.weight(1f).clickable(onClick = onClick),
                )
                IconButton(onClick = onPreview) {
                    Icon(Icons.Default.PlayArrow, contentDescription = "試聴")
                }
                IconButton(onClick = { showRenameDialog = true }) {
                    Icon(Icons.Default.Edit, contentDescription = "名前を変更")
                }
                IconButton(onClick = onDelete) {
                    Icon(Icons.Default.Delete, contentDescription = "削除")
                }
                if (!searchActive) {
                    IconButton(onClick = {}, modifier = dragHandleModifier) { Text("⠿") }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Text("ループ")
                Switch(checked = song.loop, onCheckedChange = onToggleLoop)
                Spacer(modifier = Modifier.width(8.dp))
                Text("音量 ${"%.0f".format(song.volume * 100)}%", modifier = Modifier.width(96.dp))
                Slider(
                    value = song.volume,
                    onValueChange = onVolumeChange,
                    valueRange = 0f..1f,
                    modifier = Modifier.weight(1f),
                )
            }
            if (!song.silenceDetected) {
                Text(
                    "無音区間が検出できなかったため曲全体を使用しています",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (!song.loopDetected) {
                Text(
                    "ループ点が検出できなかったためループなしとして扱います",
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }

    if (showRenameDialog) {
        var name by remember { mutableStateOf(song.displayName) }
        AlertDialog(
            onDismissRequest = { showRenameDialog = false },
            title = { Text("曲名を変更") },
            text = {
                OutlinedTextField(value = name, onValueChange = { name = it }, label = { Text("表示名") })
            },
            confirmButton = {
                TextButton(onClick = {
                    if (name.isNotBlank()) onRename(name)
                    showRenameDialog = false
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { showRenameDialog = false }) { Text("キャンセル") } },
        )
    }
}

private data class SongArtwork(val image: androidx.compose.ui.graphics.ImageBitmap, val accentColor: Color)

/** 8x8に縮小した画素の単純平均で近似した代表色（Paletteライブラリを足すほどではないため自前実装）。 */
private fun averageColor(bitmap: Bitmap): Color {
    val scaled = Bitmap.createScaledBitmap(bitmap, 8, 8, true)
    val pixels = IntArray(64)
    scaled.getPixels(pixels, 0, 8, 0, 0, 8, 8)
    var r = 0L
    var g = 0L
    var b = 0L
    for (pixel in pixels) {
        r += (pixel shr 16) and 0xFF
        g += (pixel shr 8) and 0xFF
        b += pixel and 0xFF
    }
    val n = pixels.size.toFloat()
    return Color(r / n / 255f, g / n / 255f, b / n / 255f)
}

private fun formatDuration(seconds: Double): String {
    val total = seconds.toInt()
    val m = total / 60
    val s = total % 60
    return "%d:%02d".format(m, s)
}

/**
 * 取り込み時に測定した元音源のラウドネス。生成時に必ず目標値へ正規化されるため
 * これ自体が最終出力に影響することはないが、素材の音量差を確認できるよう表示だけしておく。
 */
private fun formatLufs(lufs: Double?): String =
    lufs?.let { "%.1f LUFS".format(it) } ?: "LUFS未測定"
