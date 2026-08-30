package com.takosasi.bgmjukeboxtool.generate

import android.content.Context
import android.net.Uri
import com.takosasi.bgmjukeboxtool.core.SemVer
import com.takosasi.bgmjukeboxtool.core.catalog.CatalogBuilder
import com.takosasi.bgmjukeboxtool.core.catalog.CatalogCategoryInput
import com.takosasi.bgmjukeboxtool.core.catalog.CatalogSongInput
import com.takosasi.bgmjukeboxtool.core.catalog.SoundDefinitionsBuilder
import com.takosasi.bgmjukeboxtool.core.nextVersion
import com.takosasi.bgmjukeboxtool.data.ProjectDao
import com.takosasi.bgmjukeboxtool.data.ProjectEntity
import com.takosasi.bgmjukeboxtool.data.ProjectWithCategories
import com.takosasi.bgmjukeboxtool.data.SongDao
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

sealed interface GenerationOutcome {
    data class Success(
        val songCount: Int,
        val warnings: List<String>,
        /** アプリ内プライベートストレージ上に確定した`.mcaddon`（SAF出力先の選択有無に関わらず常に残る）。 */
        val mcaddonFile: File,
        /** 記憶済みSAF出力先へは保存できたか（未設定 or 書き込み失敗ならfalse）。 */
        val savedToOutputTree: Boolean,
    ) : GenerationOutcome

    data class Failure(val reason: String) : GenerationOutcome
}

/**
 * 生成処理の本体（FR-16〜FR-23）。一時ステージングで全工程を組み立て、成功したときだけ
 * アプリ内の確定保存先へ確定させ、記憶済みのSAF出力先があればそこへも書き出す。
 *
 * 設計判断: 「SAF出力先が一度も選ばれていない」「SAF書き込み自体が失敗した」場合でも、
 * トランスコード・カタログ生成・パッケージングという生成処理本体が成功していれば
 * バージョンは+1し`generated=true`にする。エッジケース表の「SAFで保存先の選択をキャンセル
 * した場合→完了済みの一時ファイルを保持し、後から保存先を選び直せるようにする」を成立させる
 * には、SAF出力先の有無に生成成功そのものを引きずられせない必要があるため。
 * `.mcaddon`は都度 `filesDir/projects/<id>/last_generated.mcaddon` にも確定保存するので、
 * 出力先を選び直した後にそこから改めてコピーできる。
 */
class Packager(private val context: Context) {

    suspend fun generate(
        project: ProjectEntity,
        graph: ProjectWithCategories,
        songDao: SongDao,
        projectDao: ProjectDao,
        onProgress: (done: Int, total: Int, currentSongName: String) -> Unit = { _, _, _ -> },
    ): GenerationOutcome {
        purgeStaleStaging()
        val staging = File(context.cacheDir, "generate_${System.currentTimeMillis()}")

        return try {
            staging.mkdirs()
            val bpDir = File(staging, "BgmJukeboxBP")
            val rpDir = File(staging, "BgmJukeboxRP")
            copyAssetTree("templates/BgmJukeboxBP", bpDir)
            copyAssetTree("templates/BgmJukeboxRP", rpDir)

            val pipelineResult = AudioPipeline(context, songDao).run(project, graph, onProgress)
            if (pipelineResult.categories.isEmpty()) {
                return GenerationOutcome.Failure(
                    "生成できる曲がありません（曲が登録されていないか、全曲がエンコードに失敗しました）"
                )
            }

            val soundsBgmDir = File(rpDir, "sounds/bgm").apply { mkdirs() }
            val allSongs = mutableListOf<CatalogSongInput>()
            val catalogCategories = pipelineResult.categories.map { built ->
                val songInputs = built.songs.map { builtSong ->
                    val entity = builtSong.song
                    builtSong.oggFile.copyTo(File(soundsBgmDir, "${entity.slug}.ogg"), overwrite = true)
                    CatalogSongInput(
                        slug = entity.slug,
                        displayName = entity.displayName,
                        soundEventId = entity.soundEventId,
                        durationSeconds = builtSong.durationSeconds,
                        loop = entity.loop,
                    )
                }
                allSongs += songInputs
                CatalogCategoryInput(built.category.slug, built.category.name, songInputs)
            }

            val catalogJson = toJsonObject(CatalogBuilder.build(catalogCategories))
            val soundDefsJson = toJsonObject(SoundDefinitionsBuilder.build(allSongs))

            File(bpDir, "data").mkdirs()
            File(bpDir, "data/bgm_catalog.json").writeText(catalogJson.toString(2))
            File(rpDir, "sounds").mkdirs()
            File(rpDir, "sounds/sound_definitions.json").writeText(soundDefsJson.toString(2))

            val version = nextVersion(
                SemVer(project.versionMajor, project.versionMinor, project.versionPatch),
                project.generated,
            )

            ManifestPatcher.patchBpManifest(
                File(bpDir, "manifest.json"),
                headerUuid = project.bpHeaderUuid,
                dataModuleUuid = project.bpModuleUuid,
                scriptModuleUuid = project.bpScriptUuid,
                rpHeaderUuid = project.rpHeaderUuid,
                version = version,
            )
            ManifestPatcher.patchRpManifest(
                File(rpDir, "manifest.json"),
                headerUuid = project.rpHeaderUuid,
                resourcesModuleUuid = project.rpModuleUuid,
                version = version,
            )

            val songCount = allSongs.size
            val description = "${project.name}（BGMジュークボックス / ${songCount}曲）"
            for ((packDir, label) in listOf(bpDir to "BP", rpDir to "RP")) {
                val nameLine = "pack.name=${project.name} $label v$version"
                val descriptionLine = "pack.description=$description"
                for (lang in listOf("texts/en_US.lang", "texts/ja_JP.lang")) {
                    ManifestPatcher.patchLang(File(packDir, lang), nameLine, descriptionLine)
                }
            }

            val scriptsDataDir = File(bpDir, "scripts/data").apply { mkdirs() }
            val soundEventNames = JSONArray(
                soundDefsJson.getJSONObject("sound_definitions").keys().asSequence().sorted().toList()
            )
            File(scriptsDataDir, "catalog_data.js").writeText(
                "export const CATALOG = ${catalogJson.toString(2)};\n\n" +
                    "export const SOUND_EVENTS = ${soundEventNames.toString(2)};\n"
            )

            val mcaddonInStaging = File(staging, "output.mcaddon")
            zipPacks(bpDir, rpDir, mcaddonInStaging)

            val stableFile = File(context.filesDir, "projects/${project.id}/last_generated.mcaddon")
            stableFile.parentFile?.mkdirs()
            mcaddonInStaging.copyTo(stableFile, overwrite = true)

            val warnings = pipelineResult.warnings.toMutableList()
            var savedToOutputTree = false
            project.outputTreeUri?.let { treeUriString ->
                try {
                    val fileName = OutputLocationStore.sanitizeFileName("${project.name}.mcaddon")
                    OutputLocationStore.writeToTree(context, Uri.parse(treeUriString), fileName, stableFile)
                    savedToOutputTree = true
                } catch (e: Exception) {
                    warnings += "出力先への保存に失敗しました（ファイルはアプリ内に保存済みです）: ${e.message ?: e.javaClass.simpleName}"
                }
            }

            projectDao.update(
                project.copy(
                    versionMajor = version.major,
                    versionMinor = version.minor,
                    versionPatch = version.patch,
                    generated = true,
                    updatedAtEpochMs = System.currentTimeMillis(),
                )
            )

            GenerationOutcome.Success(songCount, warnings, stableFile, savedToOutputTree)
        } catch (e: Exception) {
            GenerationOutcome.Failure(e.message ?: e.javaClass.simpleName)
        } finally {
            staging.deleteRecursively()
        }
    }

    private fun purgeStaleStaging() {
        context.cacheDir.listFiles { f -> f.isDirectory && f.name.startsWith("generate_") }
            ?.forEach { it.deleteRecursively() }
    }

    /**
     * assetsのテンプレートツリーを丸ごとコピーする。`assets.list(path)`がnullまたは空なら
     * ファイル、非空ならディレクトリと判定する（AssetManagerにはファイル/ディレクトリを
     * 直接区別するAPIが無いため）。
     */
    private fun copyAssetTree(assetPath: String, destDir: File) {
        val children = context.assets.list(assetPath) ?: return
        destDir.mkdirs()
        for (child in children) {
            val childAssetPath = "$assetPath/$child"
            val grandChildren = try {
                context.assets.list(childAssetPath)
            } catch (e: Exception) {
                null
            }
            if (grandChildren != null && grandChildren.isNotEmpty()) {
                copyAssetTree(childAssetPath, File(destDir, child))
            } else {
                context.assets.open(childAssetPath).use { input ->
                    File(destDir, child).outputStream().use { output -> input.copyTo(output) }
                }
            }
        }
    }

    private fun zipPacks(bpDir: File, rpDir: File, output: File) {
        ZipOutputStream(output.outputStream().buffered()).use { zos ->
            zipDir(bpDir, "BgmJukeboxBP", zos)
            zipDir(rpDir, "BgmJukeboxRP", zos)
        }
    }

    private fun zipDir(dir: File, entryPrefix: String, zos: ZipOutputStream) {
        dir.listFiles()?.sortedBy { it.name }?.forEach { child ->
            val entryName = "$entryPrefix/${child.name}"
            if (child.isDirectory) {
                zipDir(child, entryName, zos)
            } else {
                zos.putNextEntry(ZipEntry(entryName))
                child.inputStream().use { it.copyTo(zos) }
                zos.closeEntry()
            }
        }
    }

    /** [CatalogBuilder]/[SoundDefinitionsBuilder] が返す素のKotlin構造(Map/List/scalar)をorg.jsonへ変換する。 */
    private fun toJsonObject(map: Map<String, Any?>): JSONObject = toJsonValue(map) as JSONObject

    private fun toJsonValue(value: Any?): Any = when (value) {
        null -> JSONObject.NULL
        is Map<*, *> -> JSONObject().apply {
            value.forEach { (k, v) -> put(k.toString(), toJsonValue(v)) }
        }
        is List<*> -> JSONArray().apply {
            value.forEach { put(toJsonValue(it)) }
        }
        else -> value
    }
}
