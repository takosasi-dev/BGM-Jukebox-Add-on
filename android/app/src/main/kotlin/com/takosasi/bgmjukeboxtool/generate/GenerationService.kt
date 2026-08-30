package com.takosasi.bgmjukeboxtool.generate

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.takosasi.bgmjukeboxtool.NotificationChannels
import com.takosasi.bgmjukeboxtool.R
import com.takosasi.bgmjukeboxtool.data.AppDatabase
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * `.mcaddon`生成をForeground Serviceとして実行する（FR-22/23, NFR-04）。
 * Doze等のバックグラウンド実行制限に関わらず処理を継続させるのが目的なので、
 * WorkManager/JobIntentServiceではなく素のForeground Serviceにしている。
 *
 * ステージング方式のall-or-nothing設計（[Packager]参照）により、プロセスが途中で
 * 死んでも半端な成果物は残らない。そのため再起動時の「途中から再開」処理は不要で、
 * START_NOT_STICKYで単純に「死んだらそのまま」にしている（再度呼べば最初からやり直すだけ）。
 */
class GenerationService : Service() {
    private val scope = CoroutineScope(Dispatchers.Default + SupervisorJob())

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val projectId = intent?.getLongExtra(EXTRA_PROJECT_ID, -1L) ?: -1L
        if (projectId < 0) {
            stopSelf()
            return START_NOT_STICKY
        }

        startForeground(NOTIFICATION_ID, progressNotification("生成を準備しています…", 0, 0, indeterminate = true))
        GenerationProgress.update(GenerationProgressState(projectId, "生成を準備しています…", 0, 0, indeterminate = true))

        scope.launch {
            runGeneration(projectId)
        }

        return START_NOT_STICKY
    }

    private suspend fun runGeneration(projectId: Long) {
        val db = AppDatabase.get(applicationContext)
        val project = db.projectDao().get(projectId)
        if (project == null) {
            finish(failureNotification("プロジェクトが見つかりません"))
            return
        }

        val graph = db.projectDao().observeWithCategories(projectId).filterNotNull().first()

        val outcome = Packager(applicationContext).generate(
            project = project,
            graph = graph,
            songDao = db.songDao(),
            projectDao = db.projectDao(),
            onProgress = { done, total, currentSongName ->
                val percent = if (total > 0) done * 100 / total else 0
                val message = "エンコード中: $currentSongName ($done/$total, $percent%)"
                NotificationManagerCompat.from(this@GenerationService)
                    .notify(NOTIFICATION_ID, progressNotification(message, total, done, indeterminate = false))
                GenerationProgress.update(GenerationProgressState(projectId, message, done, total, indeterminate = false))
            },
        )

        val notification = when (outcome) {
            is GenerationOutcome.Success -> successNotification(outcome)
            is GenerationOutcome.Failure -> failureNotification(outcome.reason)
        }
        finish(notification)
    }

    private fun finish(notification: Notification) {
        NotificationManagerCompat.from(this).notify(NOTIFICATION_ID, notification)
        GenerationProgress.update(null)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun successNotification(outcome: GenerationOutcome.Success): Notification {
        val text = buildString {
            append("${outcome.songCount}曲を生成しました")
            if (!outcome.savedToOutputTree) append(" / 出力先は未保存です（アプリ内に保存済み）")
            if (outcome.warnings.isNotEmpty()) append(" / 警告${outcome.warnings.size}件")
        }
        val openIntent = McaddonOpener.viewIntent(this, outcome.mcaddonFile)
        val openPendingIntent = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, NotificationChannels.GENERATION)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("生成完了")
            .setContentText(text)
            .setOngoing(false)
            .setAutoCancel(true)
            .addAction(0, "Minecraftで開く", openPendingIntent)
            .build()
    }

    private fun progressNotification(text: String, max: Int, progress: Int, indeterminate: Boolean): Notification =
        NotificationCompat.Builder(this, NotificationChannels.GENERATION)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle("BGMアドオンを生成中")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setProgress(max, progress, indeterminate)
            .build()

    private fun failureNotification(reason: String): Notification = finalNotification("生成に失敗しました", reason)

    private fun finalNotification(title: String, text: String): Notification =
        NotificationCompat.Builder(this, NotificationChannels.GENERATION)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(false)
            .setAutoCancel(true)
            .build()

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_PROJECT_ID = "project_id"
        private const val NOTIFICATION_ID = 1
    }
}
