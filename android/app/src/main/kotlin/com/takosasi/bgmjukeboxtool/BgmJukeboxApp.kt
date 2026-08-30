package com.takosasi.bgmjukeboxtool

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build

class BgmJukeboxApp : Application() {
    override fun onCreate() {
        super.onCreate()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                NotificationChannels.GENERATION,
                getString(R.string.notification_channel_generation),
                NotificationManager.IMPORTANCE_LOW,
            )
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }
}
