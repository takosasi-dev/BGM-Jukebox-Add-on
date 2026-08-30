package com.takosasi.bgmjukeboxtool.audio

import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import java.nio.ByteOrder

data class DecodedAudio(
    /** モノラルPCM。-1.0〜1.0 に正規化済み。 */
    val pcm: FloatArray,
    val sampleRate: Int,
    val durationSeconds: Double,
)

/**
 * 対応形式(mp3/wav/ogg/flac)の音声ファイルを Android 標準の MediaExtractor/MediaCodec で
 * デコードし、モノラルPCMへ変換する共有ユーティリティ。
 *
 * 無音トリム検出・ループ点検出・ラウドネス測定（FR-08/09/17）・生成時のVorbisエンコード
 * （FR-16）は、すべてここを入口として同じPCMを使う。5.2章の検討で「ffmpegが要るのは
 * Vorbisへの“エンコード”だけで、デコード側はAndroid標準APIで完結する」と分かったため、
 * ネイティブ実装（方針A/B）はエンコード部分だけに閉じ込められる。
 *
 * 常にモノラル化する（アドオン側はジュークボックス型の距離減衰を前提にしており、
 * ステレオのままだと減衰が効かないため。既存アドオン本体・PC版と同じ前提）。
 *
 * 取り込み時のフォーマット検証（FR-05）は、ここが例外を投げるかどうかで判定する
 * （音声トラックが無い・デコーダー生成に失敗する＝非対応/破損ファイル）。
 */
object PcmDecoder {
    fun decode(filePath: String): DecodedAudio {
        val extractor = MediaExtractor()
        try {
            extractor.setDataSource(filePath)
            return decodeFromExtractor(extractor)
        } finally {
            extractor.release()
        }
    }

    private fun decodeFromExtractor(extractor: MediaExtractor): DecodedAudio {
        var trackIndex = -1
        var format: MediaFormat? = null
        for (i in 0 until extractor.trackCount) {
            val f = extractor.getTrackFormat(i)
            val mime = f.getString(MediaFormat.KEY_MIME) ?: continue
            if (mime.startsWith("audio/")) {
                trackIndex = i
                format = f
                break
            }
        }
        if (trackIndex < 0 || format == null) {
            throw IllegalArgumentException("音声トラックが見つかりません（非対応形式または破損しています）")
        }
        extractor.selectTrack(trackIndex)

        val mime = format.getString(MediaFormat.KEY_MIME)!!
        val inputChannels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
        val sampleRate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)

        val codec = MediaCodec.createDecoderByType(mime)
        codec.configure(format, null, null, 0)
        codec.start()

        // ponytail: 素直な ArrayList<Float>（ボクシングあり）。NFR-01でハイエンド端末前提・
        // 性能最適化は非対象と明言されているため、長尺曲でのGC負荷が実機で問題になったら
        // 生の FloatArray を倍々に拡張する実装に差し替える。
        val samples = ArrayList<Float>(sampleRate * 60)
        val bufferInfo = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false

        try {
            while (!outputDone) {
                if (!inputDone) {
                    val inputIndex = codec.dequeueInputBuffer(10_000)
                    if (inputIndex >= 0) {
                        val inputBuffer = codec.getInputBuffer(inputIndex)!!
                        val sampleSize = extractor.readSampleData(inputBuffer, 0)
                        if (sampleSize < 0) {
                            codec.queueInputBuffer(inputIndex, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            val presentationTimeUs = extractor.sampleTime
                            codec.queueInputBuffer(inputIndex, 0, sampleSize, presentationTimeUs, 0)
                            extractor.advance()
                        }
                    }
                }

                val outputIndex = codec.dequeueOutputBuffer(bufferInfo, 10_000)
                if (outputIndex >= 0) {
                    if (bufferInfo.size > 0) {
                        val outputBuffer = codec.getOutputBuffer(outputIndex)!!
                        outputBuffer.order(ByteOrder.LITTLE_ENDIAN)
                        outputBuffer.position(bufferInfo.offset)
                        outputBuffer.limit(bufferInfo.offset + bufferInfo.size)
                        val shortBuffer = outputBuffer.asShortBuffer()
                        val frameCount = shortBuffer.remaining() / inputChannels
                        for (frame in 0 until frameCount) {
                            var sum = 0f
                            for (ch in 0 until inputChannels) {
                                sum += shortBuffer.get(frame * inputChannels + ch) / 32768f
                            }
                            samples.add(sum / inputChannels)
                        }
                    }
                    codec.releaseOutputBuffer(outputIndex, false)
                    if (bufferInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) {
                        outputDone = true
                    }
                }
            }
        } finally {
            codec.stop()
            codec.release()
        }

        val pcm = FloatArray(samples.size)
        for (i in samples.indices) pcm[i] = samples[i]
        return DecodedAudio(pcm, sampleRate, pcm.size.toDouble() / sampleRate)
    }
}
