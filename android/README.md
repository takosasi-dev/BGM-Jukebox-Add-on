# BGMジュークボックスアドオン生成ツール（Android版）

[../tool/](../tool/)（Windows向け）と同じ役割を果たす、Android向けの作り直し。
PC版とのコード共有はなし。生成物（`.mcaddon`の内部構造・命名規則・ラウドネス正規化値）は
PC版・[../addon/](../addon/)（アドオン本体）と完全互換。

**すぐ使いたい場合は [Releases](https://github.com/takosasi-dev/BGM-Jukebox-Add-on/releases)
からビルド済みのAPKをダウンロードする**（デバッグビルド・署名なし。「提供元不明のアプリ」の
インストールを許可する必要がある）。

## ビルド方法

1. Android Studio で `android/` フォルダを開く（Gradle Sync が自動で走る）か、
   コマンドラインの場合は `local.properties.example` を `local.properties` に
   リネームして自分の Android SDK のパスに書き換える
2. `./gradlew :app:assembleDebug`（Windows は `gradlew.bat`）
3. `app/build/outputs/apk/debug/app-debug.apk` が生成される

`./gradlew :core:test` は Android SDK が無くても実行できる（`core/` は
Android 依存ゼロの純 Kotlin(JVM) モジュールのため）。

**NDK が必要。** `app/src/main/cpp/`（ネイティブ Vorbis エンコーダ）は CMake の
`FetchContent` で libogg/libvorbis のソースをビルド時に取得する。オフライン環境では
`third_party/` にソースを手動配置し `CMakeLists.txt` の URL を差し替えること。

## モジュール構成

- `core/` — Android依存ゼロの純Kotlin(JVM)モジュール。スラッグ生成・上限チェック・
  自動検出ロジック・カタログ/manifest生成など「アルゴリズムの核」を置く。
- `app/` — Compose UI・Room・SAF・ExoPlayer・Foreground Service・ネイティブVorbisエンコーダ
  など Android 側の実装一式。

## PC版との互換要件（実装済み・core/Slug.kt, Limits.kt, LoudnessTarget.kt 参照）

- サウンドイベント名前空間: `bgmjb.<slug>`
- 上限: 1カテゴリ50曲・20カテゴリ
- ラウドネス正規化目標: -16 LUFS / True Peak -1.5dBTP / LRA 11
  （PC版 `loudnorm=I=-16:TP=-1.5:LRA=11` と一致）
- `app/src/main/assets/templates/` 以下は [../addon/](../addon/) の固定コピー。
  生成時にここへ `bgm_catalog.json` / `sound_definitions.json` /
  `manifest.json`（UUID/version差し替え）/ `scripts/data/catalog_data.js` を
  書き足して `.mcaddon` にまとめる。**`../addon/` を直したらここも手動で
  コピーし直す必要がある**（PC版の `tool/sync_templates.py` に相当する
  自動同期スクリプトはまだ無い）。

## 既知の注意点

- パッケージ名は `com.takosasi.bgmjukeboxtool`。変更したい場合は
  `applicationId`/`namespace`（`app/build.gradle.kts`）とディレクトリ構成、
  `vorbis_encoder.cpp` の JNI 関数名を合わせて変更すること。
