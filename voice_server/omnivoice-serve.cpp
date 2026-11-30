// omnivoice-serve: OmniVoice carregado uma vez, um trecho de fala por pedido.
//
// O omnivoice-tts carrega modelo e codec (~2 s) a cada chamada. Este processo
// fica vivo: o servidor de voz manda um pedido por vez pelo stdin e recebe o
// PCM pelo stdout. Quem chama divide o texto em trechos curtos, então cada
// pedido leva poucos segundos e ninguém segura a placa enquanto espera um
// cliente lento.
//
// Uso: omnivoice-serve --model <gguf> --codec <gguf> [--lang <str>] [--no-fa]
//
// Pedido (stdin): uma linha
//   SYN <num_step> <seed> <text_bytes> <ref_text_bytes> <rvq_path>\n
// seguida de <text_bytes> bytes de texto e <ref_text_bytes> bytes do texto da
// referência (UTF-8, sem separador).
//
// Resposta (stdout): quadros [tipo 1 byte][tamanho u32 LE][dados]
//   'R' pronto (uma vez, no início)
//   'A' PCM16 mono 24 kHz do trecho
//   'E' fim do pedido
//   'X' erro (mensagem), o processo continua aceitando pedidos
//
// Compila como o omnivoice-tts (mesmos includes e bibliotecas).

#include "omnivoice.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

static FILE * g_out = nullptr;

static void frame(char type, const void * data, uint32_t n) {
    unsigned char hdr[5] = { (unsigned char) type, (unsigned char) (n & 0xff), (unsigned char) ((n >> 8) & 0xff),
                             (unsigned char) ((n >> 16) & 0xff), (unsigned char) ((n >> 24) & 0xff) };
    fwrite(hdr, 1, 5, g_out);
    if (n) fwrite(data, 1, n, g_out);
    fflush(g_out);
}

static void fail(const std::string & msg) {
    frame('X', msg.data(), (uint32_t) msg.size());
}

// .rvq: fluxo de códigos de 11 bits, LSB primeiro, [K, T] por linha, sem cabeçalho
// (o mesmo formato que o omnivoice-codec grava e o --ref-rvq do omnivoice-tts lê).
static bool read_rvq(const std::string & path, int K, std::vector<int32_t> & codes, int * n_frames) {
    FILE * f = fopen(path.c_str(), "rb");
    if (!f) return false;
    std::vector<uint8_t> buf;
    unsigned char        tmp[65536];
    size_t               r;
    while ((r = fread(tmp, 1, sizeof(tmp), f)) > 0) buf.insert(buf.end(), tmp, tmp + r);
    fclose(f);
    const size_t n_codes = (buf.size() * 8) / 11;
    if (n_codes == 0 || n_codes % (size_t) K != 0) return false;
    codes.resize(n_codes);
    uint64_t acc = 0;
    int      bits = 0;
    size_t   pos = 0;
    for (size_t i = 0; i < n_codes; i++) {
        while (bits < 11 && pos < buf.size()) {
            acc |= ((uint64_t) buf[pos++]) << bits;
            bits += 8;
        }
        codes[i] = (int32_t) (acc & 0x7ff);
        acc >>= 11;
        bits -= 11;
    }
    *n_frames = (int) (n_codes / (size_t) K);
    return true;
}

struct Ref {
    std::vector<int32_t> codes;
    int                  T = 0;
    long long            mtime = 0;
};

static bool read_exact(std::string & out, size_t n) {
    out.resize(n);
    size_t got = 0;
    while (got < n) {
        size_t r = fread(&out[got], 1, n - got, stdin);
        if (r == 0) return false;
        got += r;
    }
    return true;
}

int main(int argc, char ** argv) {
    const char * model = nullptr;
    const char * codec = nullptr;
    std::string  lang  = "Portuguese";
    bool         fa    = true;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--model") && i + 1 < argc) model = argv[++i];
        else if (!strcmp(argv[i], "--codec") && i + 1 < argc) codec = argv[++i];
        else if (!strcmp(argv[i], "--lang") && i + 1 < argc) lang = argv[++i];
        else if (!strcmp(argv[i], "--no-fa")) fa = false;
    }
    if (!model || !codec) {
        fprintf(stderr, "uso: %s --model <gguf> --codec <gguf> [--lang <str>] [--no-fa]\n", argv[0]);
        return 2;
    }

    // Os quadros saem por uma cópia do stdout; o fd 1 vira stderr, para que
    // nenhum log da biblioteca ou do ggml se misture com o áudio.
    int out_fd = dup(1);
    dup2(2, 1);
    g_out = fdopen(out_fd, "wb");

    ov_init_params ip;
    ov_init_default_params(&ip);
    ip.model_path = model;
    ip.codec_path = codec;
    ip.use_fa     = fa;
    ov_context * ov = ov_init(&ip);
    if (!ov) {
        fprintf(stderr, "[serve] ov_init falhou: %s\n", ov_last_error());
        return 1;
    }
    frame('R', nullptr, 0);

    std::map<std::string, Ref> refs;
    char                       line[4096];
    while (fgets(line, sizeof(line), stdin)) {
        int  num_step = 0;
        long long seed = 42;
        size_t text_n = 0, ref_n = 0;
        char rvq_path[3000] = { 0 };
        if (sscanf(line, "SYN %d %lld %zu %zu %2999s", &num_step, &seed, &text_n, &ref_n, rvq_path) != 5) {
            fail("pedido inválido");
            continue;
        }
        std::string text, ref_text;
        if (!read_exact(text, text_n) || !read_exact(ref_text, ref_n)) break;

        struct stat st;
        if (stat(rvq_path, &st) != 0) {
            fail(std::string("referencia ausente: ") + rvq_path);
            continue;
        }
        Ref & ref = refs[rvq_path];
        if (ref.mtime != (long long) st.st_mtime || ref.codes.empty()) {
            if (!read_rvq(rvq_path, 8, ref.codes, &ref.T)) {
                refs.erase(rvq_path);
                fail(std::string("rvq inválido: ") + rvq_path);
                continue;
            }
            ref.mtime = (long long) st.st_mtime;
        }

        ov_tts_params p;
        ov_tts_default_params(&p);
        p.text                = text.c_str();
        p.lang                = lang.c_str();
        p.instruct            = "";
        p.chunk_duration_sec  = 0.0f;  // quem chama já mandou um trecho curto
        p.ref_audio_tokens    = ref.codes.data();
        p.ref_T               = ref.T;
        p.ref_text            = ref_text.c_str();
        p.mg_seed             = (uint64_t) seed;
        if (num_step > 0) p.mg_num_step = num_step;

        ov_audio audio = {};
        ov_status status = ov_synthesize(ov, &p, &audio);
        if (status != OV_STATUS_OK) {
            fail(std::string("omnivoice falhou: ") + ov_last_error());
            ov_audio_free(&audio);
            continue;
        }
        std::vector<int16_t> pcm((size_t) audio.n_samples);
        for (int i = 0; i < audio.n_samples; i++) {
            float s = audio.samples[i];
            if (!std::isfinite(s)) s = 0.0f;
            s = s > 1.0f ? 1.0f : (s < -1.0f ? -1.0f : s);
            pcm[(size_t) i] = (int16_t) (s * 32767.0f);
        }
        ov_audio_free(&audio);
        frame('A', pcm.data(), (uint32_t) (pcm.size() * sizeof(int16_t)));
        frame('E', nullptr, 0);
    }
    ov_free(ov);
    return 0;
}
