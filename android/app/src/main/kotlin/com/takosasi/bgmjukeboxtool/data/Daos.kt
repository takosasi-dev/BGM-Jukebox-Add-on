package com.takosasi.bgmjukeboxtool.data

import androidx.room.Dao
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.Query
import androidx.room.Transaction
import androidx.room.Update
import kotlinx.coroutines.flow.Flow

@Dao
interface ProjectDao {
    @Insert
    suspend fun insert(project: ProjectEntity): Long

    @Update
    suspend fun update(project: ProjectEntity)

    @Delete
    suspend fun delete(project: ProjectEntity)

    @Query("SELECT * FROM projects ORDER BY updatedAtEpochMs DESC")
    fun observeAll(): Flow<List<ProjectEntity>>

    @Query("SELECT * FROM projects WHERE id = :id")
    suspend fun get(id: Long): ProjectEntity?

    @Transaction
    @Query("SELECT * FROM projects WHERE id = :id")
    fun observeWithCategories(id: Long): Flow<ProjectWithCategories?>

    @Query("SELECT slug FROM projects")
    suspend fun allSlugs(): List<String>
}

@Dao
interface CategoryDao {
    @Insert
    suspend fun insert(category: CategoryEntity): Long

    @Update
    suspend fun update(category: CategoryEntity)

    @Delete
    suspend fun delete(category: CategoryEntity)

    @Query("SELECT * FROM categories WHERE projectId = :projectId ORDER BY sortOrder")
    fun observeForProject(projectId: Long): Flow<List<CategoryEntity>>

    @Query("SELECT COUNT(*) FROM categories WHERE projectId = :projectId")
    suspend fun countForProject(projectId: Long): Int

    @Query("SELECT slug FROM categories WHERE projectId = :projectId")
    suspend fun slugsForProject(projectId: Long): List<String>

    @Query("UPDATE categories SET sortOrder = :sortOrder WHERE id = :id")
    suspend fun updateSortOrder(id: Long, sortOrder: Int)
}

@Dao
interface SongDao {
    @Insert
    suspend fun insert(song: SongEntity): Long

    @Update
    suspend fun update(song: SongEntity)

    @Delete
    suspend fun delete(song: SongEntity)

    @Query("SELECT * FROM songs WHERE categoryId = :categoryId ORDER BY sortOrder")
    fun observeForCategory(categoryId: Long): Flow<List<SongEntity>>

    @Query("SELECT * FROM songs WHERE id = :id")
    suspend fun get(id: Long): SongEntity?

    @Query("SELECT COUNT(*) FROM songs WHERE categoryId = :categoryId")
    suspend fun countForCategory(categoryId: Long): Int

    @Query(
        "SELECT songs.slug FROM songs " +
            "INNER JOIN categories ON songs.categoryId = categories.id " +
            "WHERE categories.projectId = :projectId"
    )
    suspend fun slugsForProject(projectId: Long): List<String>

    @Query(
        "SELECT songs.* FROM songs " +
            "INNER JOIN categories ON songs.categoryId = categories.id " +
            "WHERE categories.projectId = :projectId"
    )
    suspend fun allForProject(projectId: Long): List<SongEntity>
}
