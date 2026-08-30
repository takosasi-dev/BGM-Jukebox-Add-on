// PCM(モノラル, -1.0〜1.0 float) を libvorbis + libogg で .ogg(Vorbis) にエンコードする。
// 標準的な libvorbis エンコード手順（vorbis_analysis → block → bitrate → ogg page 出力）に
// 沿った実装。NDK/CMakeが無い環境では未コンパイル・未検証（CMakeLists.txt参照）。

#include <jni.h>
#include <algorithm>
#include <cstdio>
#include <vorbis/vorbisenc.h>

extern "C" JNIEXPORT jboolean JNICALL
Java_com_takosasi_bgmjukeboxtool_generate_VorbisEncoder_nativeEncode(
        JNIEnv *env, jobject /*thiz*/,
        jfloatArray pcmSamples, jint sampleRate, jfloat quality, jstring oggPathJ) {

    const char *oggPathChars = env->GetStringUTFChars(oggPathJ, nullptr);
    FILE *out = fopen(oggPathChars, "wb");
    env->ReleaseStringUTFChars(oggPathJ, oggPathChars);
    if (out == nullptr) {
        return JNI_FALSE;
    }

    jsize sampleCount = env->GetArrayLength(pcmSamples);
    jfloat *samples = env->GetFloatArrayElements(pcmSamples, nullptr);
    if (samples == nullptr) {
        fclose(out);
        return JNI_FALSE;
    }

    vorbis_info vi;
    vorbis_info_init(&vi);
    // モノラル固定。PcmDecoder が常にモノラルへ落としているため（アドオン側の
    // ジュークボックス型距離減衰の前提と、既存アドオン本体・PC版との一致のため）。
    int initResult = vorbis_encode_init_vbr(&vi, 1, sampleRate, quality);
    if (initResult != 0) {
        vorbis_info_clear(&vi);
        env->ReleaseFloatArrayElements(pcmSamples, samples, JNI_ABORT);
        fclose(out);
        return JNI_FALSE;
    }

    vorbis_comment vc;
    vorbis_comment_init(&vc);
    vorbis_comment_add_tag(&vc, "ENCODER", "BgmJukeboxAndroidTool");

    vorbis_dsp_state vd;
    vorbis_analysis_init(&vd, &vi);
    vorbis_block vb;
    vorbis_block_init(&vd, &vb);

    ogg_stream_state os;
    // 1ファイル=1ストリームなので固定シリアル番号でよい。
    ogg_stream_init(&os, 0);

    {
        ogg_packet header, headerComm, headerCode;
        vorbis_analysis_headerout(&vd, &vc, &header, &headerComm, &headerCode);
        ogg_stream_packetin(&os, &header);
        ogg_stream_packetin(&os, &headerComm);
        ogg_stream_packetin(&os, &headerCode);

        ogg_page og;
        while (ogg_stream_flush(&os, &og) != 0) {
            fwrite(og.header, 1, og.header_len, out);
            fwrite(og.body, 1, og.body_len, out);
        }
    }

    const long kBlockFrames = 1024;
    long position = 0;
    bool endOfStream = false;

    while (!endOfStream) {
        long framesThisBlock = (position < sampleCount)
                ? std::min<long>(kBlockFrames, sampleCount - position)
                : 0;

        if (framesThisBlock > 0) {
            float **buffer = vorbis_analysis_buffer(&vd, (int) framesThisBlock);
            for (long i = 0; i < framesThisBlock; i++) {
                buffer[0][i] = samples[position + i];
            }
            vorbis_analysis_wrote(&vd, (int) framesThisBlock);
            position += framesThisBlock;
        } else {
            // 入力終端を宣言する（0フレームで wrote を呼ぶのが libvorbis の作法）。
            vorbis_analysis_wrote(&vd, 0);
        }

        while (vorbis_analysis_blockout(&vd, &vb) == 1) {
            vorbis_analysis(&vb, nullptr);
            vorbis_bitrate_addblock(&vb);

            ogg_packet packet;
            while (vorbis_bitrate_flushpacket(&vd, &packet)) {
                ogg_stream_packetin(&os, &packet);

                ogg_page page;
                while (!endOfStream) {
                    int pageResult = ogg_stream_pageout(&os, &page);
                    if (pageResult == 0) break;
                    fwrite(page.header, 1, page.header_len, out);
                    fwrite(page.body, 1, page.body_len, out);
                    if (ogg_page_eos(&page)) {
                        endOfStream = true;
                    }
                }
            }
        }
    }

    ogg_stream_clear(&os);
    vorbis_block_clear(&vb);
    vorbis_dsp_clear(&vd);
    vorbis_comment_clear(&vc);
    vorbis_info_clear(&vi);
    env->ReleaseFloatArrayElements(pcmSamples, samples, JNI_ABORT);
    fclose(out);

    return JNI_TRUE;
}
