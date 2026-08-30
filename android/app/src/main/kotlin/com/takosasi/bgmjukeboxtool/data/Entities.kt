package com.takosasi.bgmjukeboxtool.data

import androidx.room.ColumnInfo
import androidx.room.Embedded
import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey
import androidx.room.Relation

/**
 * プロジェクト（=アドオン1本）。PC版 models.Addon に相当。
 * UUID/バージョンは初回作成時に確定し、再生成のたびに patch のみ +1 する（FR-20）。
 */
@Entity(tableName = "projects")
data class ProjectEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val name: String,
    val slug: String,
    val bpHeaderUuid: String,
    val bpModuleUuid: String,
    val bpScriptUuid: String,
    val rpHeaderUuid: String,
    val rpModuleUuid: String,
    val versionMajor: Int = 1,
    val versionMinor: Int = 0,
    val versionPatch: Int = 0,
    val generated: Boolean = false,
    val createdAtEpochMs: Long,
    val updatedAtEpochMs: Long,
    /** 前回 SAF で選んだ出力先ツリーの URI（Persistable URI Permission済み）。FR-19。 */
    val outputTreeUri: String? = null,
    /** アプリ削除でデータが消えるリスクをまだ知らせていないプロジェクトかどうか（FR-26）。 */
    val backupReminderDismissed: Boolean = false,
    /** Vorbisエンコード品質のプリセットキー（[com.takosasi.bgmjukeboxtool.core.AudioQuality]）。PC版のaudio_qualityに対応。 */
    @ColumnInfo(defaultValue = "standard")
    val audioQualityKey: String = "standard",
)

@Entity(
    tableName = "categories",
    foreignKeys = [
        ForeignKey(
            entity = ProjectEntity::class,
            parentColumns = ["id"],
            childColumns = ["projectId"],
            onDelete = ForeignKey.CASCADE,
        )
    ],
    indices = [Index("projectId")],
)
data class CategoryEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val projectId: Long,
    val name: String,
    val slug: String,
    val sortOrder: Int,
)

/**
 * 曲。PC版 models.Song に相当するが、Android版のスコープ（4.3章）に合わせて
 * EQ/エフェクト/カットなど非スコープの項目は持たない。
 */
@Entity(
    tableName = "songs",
    foreignKeys = [
        ForeignKey(
            entity = CategoryEntity::class,
            parentColumns = ["id"],
            childColumns = ["categoryId"],
            onDelete = ForeignKey.CASCADE,
        )
    ],
    indices = [Index("categoryId")],
)
data class SongEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val categoryId: Long,
    val displayName: String,
    /** 初回登録時に確定。以降、表示名を変えても変更しない（アドオン本体の記憶が切れるため）。 */
    val slug: String,
    val soundEventId: String,
    /** アプリ内プライベートストレージ上の、取り込んだ原本のファイル名（FR-02）。 */
    @ColumnInfo(defaultValue = "")
    val sourceFileName: String,
    val durationSeconds: Double,
    val loop: Boolean,
    @ColumnInfo(defaultValue = "1.0")
    val volume: Float = 1.0f,
    val sortOrder: Int,

    // --- 自動検出・微調整結果（FR-08〜13）。非破壊：生成のたびに掛け直す。 ---
    @ColumnInfo(defaultValue = "0.0")
    val trimStartSeconds: Double = 0.0,
    /** null は「曲の最後まで」。0 と区別する。 */
    val trimEndSeconds: Double? = null,
    val loopStartSeconds: Double? = null,
    val loopEndSeconds: Double? = null,
    /** false の場合、無音トリムの自動検出に失敗しフォールバック中（FR-11）。 */
    @ColumnInfo(defaultValue = "0")
    val silenceDetected: Boolean = false,
    /** false の場合、ループ点の自動検出に失敗しフォールバック中（FR-11・ループ無し扱い）。 */
    @ColumnInfo(defaultValue = "0")
    val loopDetected: Boolean = false,

    /** 測定済み統合ラウドネス（LUFS）。素材未加工の状態を測る。FR-17。 */
    val loudnessLufs: Double? = null,

    // --- 差分再生成（FR-21）用のキャッシュ管理 ---
    @ColumnInfo(defaultValue = "")
    val buildKey: String = "",
    val buildDurationSeconds: Double? = null,

    /** 取り込み時にMP3等から抽出したジャケット画像（sourceFileNameと同じディレクトリに保存）。無ければnull。 */
    val artworkFileName: String? = null,
)

data class CategoryWithSongs(
    @Embedded val category: CategoryEntity,
    @Relation(parentColumn = "id", entityColumn = "categoryId")
    val songs: List<SongEntity>,
)

data class ProjectWithCategories(
    @Embedded val project: ProjectEntity,
    // `categories` の型がPOJO(CategoryWithSongs)でありEntityそのものではないため、
    // 結合対象のEntityを明示しないとRoomが projectId 列の持ち主を解決できない。
    @Relation(entity = CategoryEntity::class, parentColumn = "id", entityColumn = "projectId")
    val categories: List<CategoryWithSongs>,
)
