plugins {
    alias(libs.plugins.kotlin.jvm)
}

// 意図的に Android 依存ゼロ。Android SDK が無い環境でも `gradlew :core:test` で
// 曲ID採番・上限チェック・自動検出ロジック・カタログ/manifest生成の単体テストが走る。
dependencies {
    testImplementation(kotlin("test-junit"))
}

kotlin {
    jvmToolchain(17)
}
