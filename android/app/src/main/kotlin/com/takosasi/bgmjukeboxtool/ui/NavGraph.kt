package com.takosasi.bgmjukeboxtool.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.takosasi.bgmjukeboxtool.backup.BackupScreen
import com.takosasi.bgmjukeboxtool.onboarding.OnboardingScreen
import com.takosasi.bgmjukeboxtool.onboarding.TutorialPrefs
import com.takosasi.bgmjukeboxtool.player.PlayerScreen
import com.takosasi.bgmjukeboxtool.ui.projectdetail.ProjectDetailScreen
import com.takosasi.bgmjukeboxtool.ui.projects.ProjectListScreen
import com.takosasi.bgmjukeboxtool.ui.songedit.SongEditScreen
import kotlinx.coroutines.CompletableDeferred

private const val ROUTE_ONBOARDING = "onboarding"
private const val ROUTE_PROJECTS = "projects"
private const val ROUTE_PROJECT_DETAIL = "project/{projectId}"
private const val ROUTE_SONG_EDIT = "song/{projectId}/{songId}"
private const val ROUTE_PLAYER = "player/{projectId}/{songId}"
private const val ROUTE_BACKUP = "backup/{projectId}"

/**
 * 画面遷移: （初回のみ）チュートリアル → プロジェクト一覧 →
 * プロジェクト詳細（カテゴリ/曲管理・並べ替え・取り込み） → 曲の微調整（トリム/ループ点）/再生プレビュー。
 * バックアップ（エクスポート/インポート）はプロジェクト詳細から独立して開く。
 */
@Composable
fun BgmJukeboxNavGraph() {
    val navController = rememberNavController()
    val context = LocalContext.current
    val startDestination = remember {
        if (TutorialPrefs.hasSeenTutorial(context)) ROUTE_PROJECTS else ROUTE_ONBOARDING
    }
    NavHost(navController = navController, startDestination = startDestination) {
        composable(ROUTE_ONBOARDING) {
            OnboardingScreen(
                onFinish = {
                    TutorialPrefs.markTutorialSeen(context)
                    navController.navigate(ROUTE_PROJECTS) {
                        popUpTo(ROUTE_ONBOARDING) { inclusive = true }
                    }
                },
            )
        }
        composable(ROUTE_PROJECTS) {
            ProjectListScreen(
                onOpenProject = { id -> navController.navigate("project/$id") },
            )
        }
        composable(
            ROUTE_PROJECT_DETAIL,
            arguments = listOf(navArgument("projectId") { type = NavType.LongType }),
        ) { backStackEntry ->
            val projectId = backStackEntry.arguments?.getLong("projectId") ?: return@composable
            ProjectDetailScreen(
                projectId = projectId,
                onBack = { navController.popBackStack() },
                onOpenSong = { songId -> navController.navigate("song/$projectId/$songId") },
                onOpenPlayer = { songId -> navController.navigate("player/$projectId/$songId") },
                onOpenBackup = { navController.navigate("backup/$projectId") },
            )
        }
        composable(
            ROUTE_SONG_EDIT,
            arguments = listOf(
                navArgument("projectId") { type = NavType.LongType },
                navArgument("songId") { type = NavType.LongType },
            ),
        ) { backStackEntry ->
            val songId = backStackEntry.arguments?.getLong("songId") ?: return@composable
            SongEditScreen(
                songId = songId,
                onBack = { navController.popBackStack() },
            )
        }
        composable(
            ROUTE_PLAYER,
            arguments = listOf(
                navArgument("projectId") { type = NavType.LongType },
                navArgument("songId") { type = NavType.LongType },
            ),
        ) { backStackEntry ->
            val projectId = backStackEntry.arguments?.getLong("projectId") ?: return@composable
            val songId = backStackEntry.arguments?.getLong("songId") ?: return@composable
            PlayerScreen(
                projectId = projectId,
                songId = songId,
                onBack = { navController.popBackStack() },
            )
        }
        composable(
            ROUTE_BACKUP,
            arguments = listOf(navArgument("projectId") { type = NavType.LongType }),
        ) { backStackEntry ->
            val projectId = backStackEntry.arguments?.getLong("projectId") ?: return@composable

            var exportContinuation by remember { mutableStateOf<CompletableDeferred<Uri?>?>(null) }
            var importContinuation by remember { mutableStateOf<CompletableDeferred<Uri?>?>(null) }

            val exportLauncher = rememberLauncherForActivityResult(
                ActivityResultContracts.CreateDocument("application/zip"),
            ) { uri ->
                exportContinuation?.complete(uri)
                exportContinuation = null
            }
            val importLauncher = rememberLauncherForActivityResult(
                ActivityResultContracts.OpenDocument(),
            ) { uri ->
                importContinuation?.complete(uri)
                importContinuation = null
            }

            BackupScreen(
                projectId = projectId,
                pickExportDestination = {
                    val deferred = CompletableDeferred<Uri?>()
                    exportContinuation = deferred
                    exportLauncher.launch("backup.zip")
                    deferred.await()
                },
                pickImportSource = {
                    val deferred = CompletableDeferred<Uri?>()
                    importContinuation = deferred
                    importLauncher.launch(arrayOf("*/*"))
                    deferred.await()
                },
                onImported = { result ->
                    result.getOrNull()?.let { newProjectId ->
                        navController.navigate("project/$newProjectId") {
                            popUpTo(ROUTE_PROJECTS)
                        }
                    }
                },
                onBack = { navController.popBackStack() },
            )
        }
    }
}
