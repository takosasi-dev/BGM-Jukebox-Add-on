package com.takosasi.bgmjukeboxtool.data

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase

@Database(
    entities = [ProjectEntity::class, CategoryEntity::class, SongEntity::class],
    version = 3,
    exportSchema = false,
)
abstract class AppDatabase : RoomDatabase() {
    abstract fun projectDao(): ProjectDao
    abstract fun categoryDao(): CategoryDao
    abstract fun songDao(): SongDao

    companion object {
        @Volatile private var instance: AppDatabase? = null

        fun get(context: Context): AppDatabase =
            instance ?: synchronized(this) {
                instance ?: Room.databaseBuilder(
                    context.applicationContext,
                    AppDatabase::class.java,
                    "bgm_jukebox_tool.db",
                )
                    // まだ実機配布前のため、正式なMigrationは書かずスキーマ変更時は作り直す。
                    .fallbackToDestructiveMigration()
                    .build().also { instance = it }
            }
    }
}
