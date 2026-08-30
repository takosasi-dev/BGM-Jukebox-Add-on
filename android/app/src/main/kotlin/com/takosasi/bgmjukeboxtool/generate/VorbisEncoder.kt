package com.takosasi.bgmjukeboxtool.generate

/**
 * libvorbis(+libogg)をCMakeでNDKビルドしたネイティブVorbisエンコーダへのKotlin側ブリッジ。
 * Bedrockのカスタムサウンドは .ogg(Vorbis) が必須だが、Android標準API(MediaCodec)には
 * Vorbisエンコーダが無いためこの橋渡しが要る（要件定義書5.2章）。
 *
 * デコード（mp3/wav/ogg/flac → PCM）は audio.PcmDecoder が標準APIだけで完結させている。
 * ここに渡す `pcm` はその出力（モノラル・-1.0〜1.0正規化済み）をそのまま、
 * あるいはトリム/ループ切り出し・音量・ラウドネス正規化を掛けた後のものを渡す。
 */
object VorbisEncoder {
    init {
        System.loadLibrary("vorbisencoder")
    }

    /**
     * @param quality libvorbisのVBR品質(-0.1〜1.0、大きいほど高音質・高ビットレート)。
     * @return 成功したらtrue。失敗時はoggPathに不完全なファイルが残りうるため、
     *   呼び出し側が削除すること。
     */
    external fun nativeEncode(
        pcm: FloatArray,
        sampleRate: Int,
        quality: Float,
        oggPath: String,
    ): Boolean
}
