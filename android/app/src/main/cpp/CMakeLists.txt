cmake_minimum_required(VERSION 3.22.1)
project(vorbisencoder)

# Bedrock のカスタムサウンドは .ogg(Vorbis) 形式が必須だが、Android標準の MediaCodec には
# Vorbisエンコーダが無い（デコードのみ対応）。デコード側は PcmDecoder.kt が
# MediaExtractor/MediaCodec で完結させているため、ネイティブ実装が要るのは
# 「PCM→Vorbisエンコード」の一点だけに絞られている（要件定義書 5.2章の検討）。
#
# 実機(Android Studio + NDK 27 + CMake 3.22.1)でのビルドを実際に検証済み。
#
# libogg は FetchContent + add_subdirectory でそのまま使える(libogg自身のCMakeLists.txt
# が Ogg::ogg ターゲットを用意してくれる)。しかし libvorbis 側のCMakeLists.txtは
# find_package(Ogg REQUIRED) を呼び、これは同梱の cmake/FindOgg.cmake
# (find_library/find_pathベースの旧式モジュール)を使うため、FetchContentで
# 兄弟プロジェクトとして持ち込んだビルドツリー上のターゲットを発見できず
# 「Could NOT find Ogg (missing: OGG_LIBRARY OGG_INCLUDE_DIR)」で失敗する
# (libogg共有ライブラリがまだビルドされておらずfind_libraryで見つかるファイルが
# 存在しないため)。回避策として、libvorbisは FetchContent_Populate でソースだけ
# 取得し(add_subdirectoryせず、壊れたfind_package呼び出しを踏ませない)、
# 必要なソースファイルだけ自前で静的ライブラリとしてビルドする。
# ソース一覧は lib/Makefile.am の libvorbis_la_SOURCES / libvorbisenc_la_SOURCES と
# 完全に一致させてある。
#
# オフラインでビルドする場合は、下のURLからの取得に失敗するため、
# third_party/libogg, third_party/libvorbis にソース一式を手動配置し、
# FetchContent_Declare の URL 行を local ディレクトリの指定に差し替えること。

include(FetchContent)
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)

FetchContent_Declare(
    ogg
    URL https://downloads.xiph.org/releases/ogg/libogg-1.3.5.tar.gz
)
FetchContent_MakeAvailable(ogg)

FetchContent_Declare(
    vorbis
    URL https://downloads.xiph.org/releases/vorbis/libvorbis-1.3.7.tar.gz
)
FetchContent_GetProperties(vorbis)
if(NOT vorbis_POPULATED)
    FetchContent_Populate(vorbis)
endif()

# libvorbis本体(デコードも含む。エンコードだけに絞ると内部で相互参照するため
# lib/Makefile.am の libvorbis_la_SOURCES をそのまま使うのが確実)。
add_library(vorbis_core STATIC
    ${vorbis_SOURCE_DIR}/lib/mdct.c
    ${vorbis_SOURCE_DIR}/lib/smallft.c
    ${vorbis_SOURCE_DIR}/lib/block.c
    ${vorbis_SOURCE_DIR}/lib/envelope.c
    ${vorbis_SOURCE_DIR}/lib/window.c
    ${vorbis_SOURCE_DIR}/lib/lsp.c
    ${vorbis_SOURCE_DIR}/lib/lpc.c
    ${vorbis_SOURCE_DIR}/lib/analysis.c
    ${vorbis_SOURCE_DIR}/lib/synthesis.c
    ${vorbis_SOURCE_DIR}/lib/psy.c
    ${vorbis_SOURCE_DIR}/lib/info.c
    ${vorbis_SOURCE_DIR}/lib/floor1.c
    ${vorbis_SOURCE_DIR}/lib/floor0.c
    ${vorbis_SOURCE_DIR}/lib/res0.c
    ${vorbis_SOURCE_DIR}/lib/mapping0.c
    ${vorbis_SOURCE_DIR}/lib/registry.c
    ${vorbis_SOURCE_DIR}/lib/codebook.c
    ${vorbis_SOURCE_DIR}/lib/sharedbook.c
    ${vorbis_SOURCE_DIR}/lib/lookup.c
    ${vorbis_SOURCE_DIR}/lib/bitrate.c
)
target_include_directories(vorbis_core
    PUBLIC ${vorbis_SOURCE_DIR}/include
    PRIVATE ${vorbis_SOURCE_DIR}/lib
)
target_link_libraries(vorbis_core PUBLIC ogg)

# libvorbisenc相当(VBRエンコード設定を組み立てる部分)。
add_library(vorbisenc_core STATIC ${vorbis_SOURCE_DIR}/lib/vorbisenc.c)
target_include_directories(vorbisenc_core
    PUBLIC ${vorbis_SOURCE_DIR}/include
    PRIVATE ${vorbis_SOURCE_DIR}/lib
)
target_link_libraries(vorbisenc_core PUBLIC vorbis_core)

add_library(vorbisencoder SHARED vorbis_encoder.cpp)

find_library(log-lib log)

target_link_libraries(vorbisencoder vorbisenc_core vorbis_core ogg ${log-lib})
