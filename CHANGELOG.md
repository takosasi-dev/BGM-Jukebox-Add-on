# Changelog

このプロジェクトの変更点は [Keep a Changelog](https://keepachangelog.com/ja/1.0.0/) の
書式に、バージョン番号は [Semantic Versioning](https://semver.org/lang/ja/) に従う。

## [0.2.0] - 2026-08-31

### Added

- **Android版のアドオン生成ツール(Part 3)を同一リポジトリへ統合**(`android/`)。
  Kotlin / Jetpack Compose、Windows版とのコード共有はないが生成物は完全互換
  (ラウドネス正規化目標・命名規則等)。Release にビルド済み APK(デバッグビルド)を添付

## [0.1.0] - 2026-08-31

初回公開。

### Added

- **アドオン本体(Part 1)**: BGM ジュークボックスブロック + リモコンアイテム
  - ジュークボックス型(その場の全員に聞こえる)/ 個人BGM型(操作した本人だけ)の2方式
  - 曲ごとのループ・連続再生(順番/シャッフル/カスタムプレイリスト)・次の曲の予約キュー
  - 投票制の選曲・お気に入り・曲の名前検索(10曲以上で表示)
  - レッドストーン連動(既定OFF)。**信号が切れても曲を最後まで鳴らす設定**にも対応
  - 到達範囲・音量をゲーム内の設定画面から調整可能
- **アドオン生成ツール(Part 2, Windows / Python+Tkinter)**
  - mp3/wav/ogg/flac を取り込み、Vorbis(.ogg)へ変換して `.mcaddon` を生成
  - 音量の自動そろえ(ラウドネス正規化)・モノラル化・前後無音カットなどの一括加工
  - 波形を見ながら曲を切って整える簡易音源エディタ(区間・フェード・カット・ループ継ぎ目の自動探索)
  - イコライザ・エフェクト(残響・歪み・コーラス・フランジャー・フェイザー・トレモロ・ビブラート・
    アンプモデル・ブースター等)とペダルボード式の繋ぎ替え
  - タグ付け・全体を見渡す分析画面・変更履歴・差分再生成・容量見積り
[0.2.0]: https://github.com/takosasi-dev/BGM-Jukebox-Add-on/releases/tag/v0.2.0
[0.1.0]: https://github.com/takosasi-dev/BGM-Jukebox-Add-on/releases/tag/v0.1.0
