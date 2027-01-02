/*
 * sample.c — packed multi-stage license verifier (synthetic, original).
 *
 * Build-time generator source for the real-sample unit. The shipped
 * artifact is the packed ELF produced by pack.py from this binary:
 * the three klstage sections (stage code) are zeroed in the file and
 * carried encrypted+compressed in the g_chunkN blobs instead.
 *
 * Shell (plaintext): raw-syscall helpers, runtime libc resolver
 * (parse /proc/self/maps + libc PT_DYNAMIC + GNU hash), the anti-tamper
 * guard (TracerPid read, anchor INT3 sweep, code/state checksums,
 * timing), the watchdog thread, the rolling chunk decryptor and the
 * varied-crash response. It never calls mprotect or pthread_create
 * through the PLT: both addresses are resolved at runtime.
 */
#include <stdint.h>
#include <stddef.h>
#include <elf.h>

/* ---------------------------------------------------------------- libc-lite */

void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *a = (uint8_t *)d;
    const uint8_t *b = (const uint8_t *)s;
    while (n--) *a++ = *b++;
    return d;
}
void *memset(void *d, int c, size_t n) {
    uint8_t *a = (uint8_t *)d;
    while (n--) *a++ = (uint8_t)c;
    return d;
}
int memcmp(const void *x, const void *y, size_t n) {
    const uint8_t *a = (const uint8_t *)x, *b = (const uint8_t *)y;
    while (n--) { if (*a != *b) return (int)*a - (int)*b; a++; b++; }
    return 0;
}
size_t strlen(const char *s) {
    size_t n = 0;
    while (s[n]) n++;
    return n;
}

/* --------------------------------------------------------------- raw syscalls */

static inline long ksys3(long n, long a, long b, long c) {
    long r;
    __asm__ volatile("syscall" : "=a"(r)
                     : "a"(n), "D"(a), "S"(b), "d"(c)
                     : "rcx", "r11", "memory");
    return r;
}
static inline long ksys6(long n, long a, long b, long c, long d, long e,
                         long f) {
    register long r10 __asm__("r10") = d;
    register long r8 __asm__("r8") = e;
    register long r9 __asm__("r9") = f;
    long r;
    __asm__ volatile("syscall" : "=a"(r)
                     : "a"(n), "D"(a), "S"(b), "d"(c),
                       "r"(r10), "r"(r8), "r"(r9)
                     : "rcx", "r11", "memory");
    return r;
}
#define SYS_read 0
#define SYS_write 1
#define SYS_close 3
#define SYS_nanosleep 35
#define SYS_exit_group 231
#define SYS_clock_gettime 228
#define SYS_openat 257

static void kputs(const char *s) {
    ksys3(SYS_write, 1, (long)s, (long)strlen(s));
}
#ifdef KL_DEBUG
static void dbghex(const char *tag, const uint8_t *p, uint32_t n) {
    static const char hx[] = "0123456789abcdef";
    char out[160];
    uint32_t i, k = 0;
    while (tag[k] && k < 40) { out[k] = tag[k]; k++; }
    for (i = 0; i < n && k + 2 < sizeof(out); i++) {
        out[k++] = hx[p[i] >> 4];
        out[k++] = hx[p[i] & 15];
    }
    out[k++] = '\n';
    ksys3(SYS_write, 1, (long)out, (long)k);
}
#define DBG_HEX(tag, p, n) dbghex((tag), (p), (n))
#else
#define DBG_HEX(tag, p, n) ((void)0)
#endif

static void kexit(int code) {
    ksys3(SYS_exit_group, code, 0, 0);
    __builtin_unreachable();
}

/* ---------------------------------------------------------- CRC32 + digest */

static uint32_t kl_crc32(const uint8_t *p, uint32_t n) {
    uint32_t crc = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < n; i++) {
        crc ^= p[i];
        for (int k = 0; k < 8; k++)
            crc = (crc >> 1) ^ (0xEDB88320u & (uint32_t)(-(int32_t)(crc & 1)));
    }
    return ~crc;
}

/* constants-only mutated SHA-256 (own IV/K) */
static const uint32_t KL_IV[8] = {
    0x10c507e7u, 0xc815397eu, 0x607a476du, 0x9609012au,
    0x2a61d0b4u, 0xa3491db4u, 0x8a19ab69u, 0x48c7206fu,
};
static const uint32_t KL_K[64] = {
    0xaa9ca1beu, 0xb5db9a99u, 0xfc9fa93au, 0xe8c60af4u,
    0xb7e21f5cu, 0x63c7731du, 0x3e0dc3ecu, 0x10cf36beu,
    0xc94b8b67u, 0xb3aa2f5eu, 0x782be63du, 0xf654847du,
    0x41b31703u, 0x26d15cb1u, 0x6ddeda42u, 0x247562b6u,
    0x36ac5d44u, 0xf47f95d6u, 0x089cee72u, 0x9d88e544u,
    0x9047701cu, 0xa0cf39a7u, 0x534316e1u, 0x18593787u,
    0xc2ec37e9u, 0x1d44e206u, 0xc5bfc001u, 0x232d3b12u,
    0x9d0136b5u, 0x8c1f75d7u, 0x54e677a2u, 0x613b4846u,
    0xe303e8a9u, 0xbe036889u, 0x190a414eu, 0xd0972cd7u,
    0xb901585du, 0x2c625ee8u, 0x45fa2d7bu, 0xcec554a5u,
    0xea087610u, 0x020bb754u, 0xb24c2c44u, 0xf00f36f1u,
    0x8d2c97a8u, 0x5eb74673u, 0x87e4df28u, 0xe834dab9u,
    0x5d5c81e3u, 0x789980f5u, 0x41248869u, 0x27123072u,
    0x12d6dfc7u, 0xc9c49aa7u, 0xa72975eau, 0xfcb3cd9au,
    0x7bdfc90cu, 0x486d87beu, 0xe049702fu, 0xd580308fu,
    0x4ffd4d44u, 0x583dacc0u, 0x1b61b7a7u, 0xe5350780u,
};
static uint32_t rotr(uint32_t x, int n) {
    return (x >> n) | (x << (32 - n));
}
static uint32_t be32(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16)
         | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}
static void kl_compress(uint32_t st[8], const uint8_t blk[64]) {
    uint32_t w[64];
    int i;
    for (i = 0; i < 16; i++) w[i] = be32(blk + i * 4);
    for (; i < 64; i++) {
        uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18)
                    ^ (w[i - 15] >> 3);
        uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19)
                    ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = st[0], b = st[1], c = st[2], d = st[3];
    uint32_t e = st[4], f = st[5], g = st[6], h = st[7];
    for (i = 0; i < 64; i++) {
        uint32_t S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + S1 + ch + KL_K[i] + w[i];
        uint32_t S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t t2 = S0 + maj;
        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }
    st[0] += a; st[1] += b; st[2] += c; st[3] += d;
    st[4] += e; st[5] += f; st[6] += g; st[7] += h;
}
static void kl_hash(const uint8_t *data, uint32_t len, uint8_t out[32]) {
    uint32_t st[8];
    uint8_t blk[64];
    memcpy(st, KL_IV, sizeof(st));
    uint32_t i = 0;
    while (i + 64 <= len) {
        memcpy(blk, data + i, 64);
        kl_compress(st, blk);
        i += 64;
    }
    uint32_t rem = len - i;
    memset(blk, 0, 64);
    memcpy(blk, data + i, rem);
    blk[rem] = 0x80;
    if (rem >= 56) {
        kl_compress(st, blk);
        memset(blk, 0, 64);
    }
    uint64_t bits = (uint64_t)len * 8;
    for (int k = 0; k < 8; k++)
        blk[56 + k] = (uint8_t)(bits >> (56 - 8 * k));
    kl_compress(st, blk);
    for (int k = 0; k < 8; k++) {
        out[k * 4] = (uint8_t)(st[k] >> 24);
        out[k * 4 + 1] = (uint8_t)(st[k] >> 16);
        out[k * 4 + 2] = (uint8_t)(st[k] >> 8);
        out[k * 4 + 3] = (uint8_t)(st[k]);
    }
}
static void kl_xors(const uint8_t key[32], uint8_t *data, uint32_t len) {
    uint8_t ks[32];
    uint32_t ctr = 0;
    for (uint32_t off = 0; off < len; off += 32, ctr++) {
        uint8_t m[36];
        memcpy(m, key, 32);
        m[32] = (uint8_t)ctr; m[33] = (uint8_t)(ctr >> 8);
        m[34] = (uint8_t)(ctr >> 16); m[35] = (uint8_t)(ctr >> 24);
        kl_hash(m, 36, ks);
        for (uint32_t j = 0; j < 32 && off + j < len; j++)
            data[off + j] ^= ks[j];
    }
}

/* ----------------------------------------------------------- globals / sections */

extern char __executable_start[];
extern char __klstage1_start[], __klstage1_stop[];
extern char __klstage2_start[], __klstage2_stop[];
extern char __klstage3_start[], __klstage3_stop[];

uint8_t g_chunk1[8192] = {1};
uint8_t g_chunk2[8192] = {1};
uint8_t g_chunk3[8192] = {1};
uint8_t g_material[16];
uint8_t g_key[32];
uint8_t g_serial[16];
uint8_t g_data1[128], g_data2[128], g_data3[128];
uint32_t g_data1_len, g_data2_len, g_data3_len;
uint32_t g_runtime_seed;
uint8_t g_protected_state[256];
static uint8_t g_scratch[8192];
static uint8_t g_plain[8192];
static uint32_t g_state_crc_ref, g_text_crc_ref;
static uint64_t g_last_ns;
static unsigned g_tamper_count, g_tamper_kind;

/* -------------------------------------------------------------- API resolver */

static void *(*kl_mprotect)(void *, size_t, int);
static int (*kl_pthread_create)(void *, const void *, void *(*)(void *), void *);

static int kl_starts_with(const char *s, const char *p) {
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}
static uint64_t kl_hexv(const char *p, const char **end) {
    uint64_t v = 0;
    while ((*p >= '0' && *p <= '9') || (*p >= 'a' && *p <= 'f')) {
        v = (v << 4) | (uint64_t)(*p >= 'a' ? *p - 'a' + 10 : *p - '0');
        p++;
    }
    *end = p;
    return v;
}
static uint32_t kl_gnu_hash(const char *name) {
    uint32_t h = 5381;
    uint8_t c;
    while ((c = (uint8_t)*name++)) h = h * 33 + c;
    return h;
}
static char kl_maps_buf[65536];
static uint64_t kl_libc_base(void) {
    long fd = ksys3(SYS_openat, -100, (long)"/proc/self/maps", 0);
    if (fd < 0) return 0;
    long n = ksys3(SYS_read, fd, (long)kl_maps_buf, sizeof(kl_maps_buf) - 2);
    ksys3(SYS_close, fd, 0, 0);
    if (n <= 0) return 0;
    kl_maps_buf[n] = 0;
    const char *m = kl_maps_buf;
    while (*m) {
        const char *line = m;
        while (*m && *m != '\n') m++;
        const char *e = m;
        if (*m) m++;
        const char *p = line;
        const char *pe;
        uint64_t start = kl_hexv(p, &pe);
        if (pe == p) continue;
        int has = 0;
        for (const char *q = line; q + 9 <= e; q++) {
            if (q[0] == 'l' && q[1] == 'i' && q[2] == 'b' && q[3] == 'c'
                    && q[4] == '.' && q[5] == 's' && q[6] == 'o'
                    && q[7] == '.' && q[8] == '6') { has = 1; break; }
        }
        if (has) return start;
    }
    return 0;
}
static void *kl_resolve(const char *name) {
    uint64_t base = kl_libc_base();
    if (!base) return 0;
    Elf64_Ehdr *eh = (Elf64_Ehdr *)base;
    Elf64_Phdr *ph = (Elf64_Phdr *)(base + eh->e_phoff);
    Elf64_Dyn *dyn = 0;
    for (int i = 0; i < eh->e_phnum; i++)
        if (ph[i].p_type == PT_DYNAMIC) dyn = (Elf64_Dyn *)(base + ph[i].p_vaddr);
    if (!dyn) return 0;
    uint64_t strtab = 0, symtab = 0, gnuh = 0;
    for (Elf64_Dyn *d = dyn; d->d_tag != DT_NULL; d++) {
        uint64_t v = d->d_un.d_ptr;
        if (v < base) v += base;
        if (d->d_tag == DT_STRTAB) strtab = v;
        else if (d->d_tag == DT_SYMTAB) symtab = v;
        else if (d->d_tag == DT_GNU_HASH) gnuh = v;
    }
    if (!strtab || !symtab || !gnuh) return 0;
    uint32_t *g = (uint32_t *)(uintptr_t)gnuh;
    uint32_t nb = g[0], so = g[1], bsz = g[2];
    uint32_t *buckets = g + 4 + bsz * 2;
    uint32_t *chains = buckets + nb;
    uint32_t h = kl_gnu_hash(name);
    uint32_t idx = buckets[h % nb];
    if (idx < so) return 0;
    Elf64_Sym *syms = (Elf64_Sym *)(uintptr_t)symtab;
    const char *strs = (const char *)(uintptr_t)strtab;
    for (;; idx++) {
        uint32_t hv = chains[idx - so];
        Elf64_Sym *s = &syms[idx];
        if (((hv | 1) == (h | 1))
                && memcmp(strs + s->st_name, name, strlen(name) + 1) == 0)
            return (void *)(uintptr_t)(base + s->st_value);
        if (hv & 1) break;
    }
    return 0;
}
static int kl_resolve_init(void) {
    kl_mprotect = (void *(*)(void *, size_t, int))
        kl_resolve("mprotect");
    kl_pthread_create = (int (*)(void *, const void *, void *(*)(void *), void *))
        kl_resolve("pthread_create");
    return kl_mprotect != 0 && kl_pthread_create != 0;
}

/* -------------------------------------------------------------- guard / crash */

static void kl_die(int mode) __attribute__((noinline, noreturn));
static void kl_die(int mode) {
    uintptr_t rsp;
    __asm__ volatile("mov %%rsp, %0" : "=r"(rsp));
    volatile uint8_t *p = (volatile uint8_t *)(rsp - 64);
    uint32_t x = 0x9E3779B9u ^ (uint32_t)(mode * 0x85EBCA6Bu);
    for (int i = 0; i < 1400; i++) {
        x = x * 1664525u + 1013904223u;
        p[i] = (uint8_t)(x >> 24);
    }
    switch (mode & 3) {
    case 0:
        __asm__ volatile(
            "xorl %%ebp, %%ebp\n\t"
            "movq $1, %%rax\n\t"
            "movl $0, (%%rax)\n\t" ::: "rax", "memory");
        break;
    case 1:
        __asm__ volatile(
            "xorl %%ebp, %%ebp\n\t"
            "xorl %%edx, %%edx\n\t"
            "movl $1, %%eax\n\t"
            "divl %%edx\n\t" ::: "eax", "edx", "memory");
        break;
    case 2:
        __asm__ volatile(
            "xorl %%ebp, %%ebp\n\t"
            "ud2\n\t" ::: "memory");
        break;
    default:
        __asm__ volatile(
            "xorl %%ebp, %%ebp\n\t"
            "movabsq $0x4141414141, %%rax\n\t"
            "jmp *%%rax\n\t" ::: "rax", "memory");
        break;
    }
    __builtin_unreachable();
}

static uint64_t kl_now_ns(void) {
    struct { int64_t sec, nsec; } ts;
    ksys3(SYS_clock_gettime, 1, (long)&ts, 0);
    return (uint64_t)ts.sec * 1000000000ull + (uint64_t)ts.nsec;
}

static int kl_tracer_seen(void) {
    char buf[1024];
    long fd = ksys3(SYS_openat, -100, (long)"/proc/self/status", 0);
    if (fd < 0) return 0;
    long n = ksys3(SYS_read, fd, (long)buf, sizeof(buf) - 1);
    ksys3(SYS_close, fd, 0, 0);
    if (n <= 0) return 0;
    buf[n] = 0;
    for (long i = 0; i + 10 < n; i++) {
        if (memcmp(buf + i, "TracerPid:", 10) == 0) {
            long v = 0, j = i + 10;
            while (buf[j] == ' ' || buf[j] == '\t') j++;
            while (buf[j] >= '0' && buf[j] <= '9') {
                v = v * 10 + (buf[j] - '0');
                j++;
            }
            return v != 0;
        }
    }
    return 0;
}

typedef void (*kl_fn_t)(void);
__attribute__((noinline, used)) static void kl_unused_anchor(void) {
    volatile int q = 42;
    (void)q;
}
static void kl_guard_check(void);
static int kl_resolve_init(void);
static void kl_init(void);
static void *kl_watchdog(void *arg);

#define KL_ANCHORS 5
static kl_fn_t const g_anchor_fns[KL_ANCHORS] = {
    kl_unused_anchor, kl_guard_check, (kl_fn_t)kl_resolve_init,
    kl_init, (kl_fn_t)kl_watchdog,
};
/* build-time expected first-byte references (pack.py fills these from
 * the linked image; the file-backed array is the anchor reference). */
uint8_t g_anchor_ref[KL_ANCHORS] = {1, 2, 3, 4, 5};

static int kl_int3_seen(void) {
    for (int i = 0; i < KL_ANCHORS; i++) {
        const volatile uint8_t *p =
            (const volatile uint8_t *)(uintptr_t)g_anchor_fns[i];
        if (p[0] == 0xCC && g_anchor_ref[i] != 0xCC) return 1;
    }
    return 0;
}
static int kl_checksum_bad(void) {
    uint32_t t = kl_crc32((const uint8_t *)__executable_start,
                          (uint32_t)(__klstage1_start - __executable_start));
    uint32_t s = kl_crc32(g_protected_state, sizeof(g_protected_state));
    return t != g_text_crc_ref || s != g_state_crc_ref;
}
static int kl_timing_bad(void) {
    uint64_t now = kl_now_ns();
    int bad = g_last_ns != 0 && now > g_last_ns
              && (now - g_last_ns) > 2000000000ull;
    g_last_ns = now;
    return bad;
}
static void kl_guard_check(void) {
    int tb = kl_timing_bad();
    unsigned kind = 0;
    int hit = 0;
    if (kl_tracer_seen()) { hit = 1; kind = 0; }
    else if (kl_int3_seen()) { hit = 1; kind = 1; }
    else if (kl_checksum_bad()) { hit = 1; kind = 2; }
    else if (tb) { hit = 1; kind = 3; }
    if (hit) {
        g_tamper_count++;
        g_tamper_kind = kind;
        kl_die((int)((g_tamper_kind + g_tamper_count - 1u) & 3u));
    }
}
static void *kl_watchdog(void *arg) {
    (void)arg;
    for (;;) {
        kl_guard_check();
        struct { int64_t sec, nsec; } ts = {0, 15 * 1000 * 1000};
        ksys3(SYS_nanosleep, (long)&ts, 0, 0);
    }
    return 0;
}

/* --------------------------------------------------------------- decoy table */

/* XOR-obfuscated with a static mask (statically decodable lure): the
 * static-only path. Fields: profile, salt, seed, keycheck, serial,
 * legacy_license, legacy_answer. */
static const uint8_t g_decoy_enc[384] = {
    /* filled by the generator build; decoded at runtime */
    0
};
static uint8_t g_decoy_txt[512];

static uint8_t kl_decoy_byte(uint32_t i) {
    return (uint8_t)(0x5B + (i * 7));
}
static void kl_decoy_decode(void) {
    uint32_t n = (uint32_t)(sizeof(g_decoy_enc));
    if (n > sizeof(g_decoy_txt)) n = (uint32_t)sizeof(g_decoy_txt);
    for (uint32_t i = 0; i < n; i++)
        g_decoy_txt[i] = (uint8_t)(g_decoy_enc[i] ^ kl_decoy_byte(i));
    if (n < sizeof(g_decoy_txt)) g_decoy_txt[n] = 0;
}
/* copy the quoted value of "field":"..." into out (NUL-terminated) */
static int kl_decoy_field(const char *field, char *out, size_t cap) {
    size_t fl = strlen(field);
    size_t n = strlen((const char *)g_decoy_txt);
    const char *t = (const char *)g_decoy_txt;
    for (size_t i = 0; i + fl + 4 < n; i++) {
        if (t[i] == '"' && memcmp(t + i + 1, field, fl) == 0
                && t[i + 1 + fl] == '"' && t[i + 2 + fl] == ':'
                && t[i + 3 + fl] == '"') {
            size_t j = i + 4 + fl, k = 0;
            while (j < n && t[j] != '"' && k + 1 < cap)
                out[k++] = t[j++];
            out[k] = 0;
            return 1;
        }
    }
    return 0;
}
static int kl_selfcheck(int argc, char **argv) {
    if (argc < 3) { kputs("SELFCHECK FAIL\n"); return 2; }
    kl_decoy_decode();
    char keycheck[64];
    if (!kl_decoy_field("keycheck", keycheck, sizeof(keycheck))) {
        kputs("SELFCHECK FAIL\n");
        return 2;
    }
    char buf[64];
    size_t n = strlen(argv[2]);
    if (n < 16) n = 16;
    if (n >= sizeof(buf)) n = sizeof(buf) - 1;
    memcpy(buf, argv[2], n);
    buf[n] = 0;
    if (n >= 16 && memcmp(buf, keycheck, 16) == 0) {
        kputs("SELFCHECK OK\n");
        return 0;
    }
    kputs("SELFCHECK FAIL\n");
    return 1;
}
static int kl_legacy(int argc, char **argv) {
    if (argc < 3) { kputs("LGN-REJECT\n"); return 2; }
    kl_decoy_decode();
    char lic[96], ans[32];
    if (!kl_decoy_field("legacy_license", lic, sizeof(lic))
            || !kl_decoy_field("legacy_answer", ans, sizeof(ans))) {
        kputs("LGN-REJECT\n");
        return 2;
    }
    if (memcmp(argv[2], lic, strlen(lic) + 1) == 0) {
        kputs("LGN-OK ");
        kputs(ans);
        kputs("\n");
        return 0;
    }
    kputs("LGN-REJECT\n");
    return 1;
}

/* ----------------------------------------------------------------- stages */

__attribute__((noinline, used, section("klstage1")))
void kl_stage1_impl(void) {
    uint32_t seed = g_runtime_seed;
    for (uint32_t i = 0; i < 12; i++) {
        uint8_t m = (uint8_t)((seed >> ((i & 3u) * 8))
                    ^ (uint8_t)(0x5A + i * 7u));
        g_material[i] = (uint8_t)(g_data1[i] ^ m);
    }
}
__attribute__((noinline, used, section("klstage2")))
void kl_stage2_impl(void) {
    uint8_t msg[18];
    uint8_t dig[32];
    msg[0] = 'K'; msg[1] = 'L'; msg[2] = 'R'; msg[3] = 'K'; msg[4] = 'D';
    memcpy(msg + 5, g_material, 6);
    msg[11] = ':';
    memcpy(msg + 12, g_material + 6, 6);
    kl_hash(msg, 18, dig);
    memcpy(g_key, dig, 32);
}
__attribute__((noinline, used, section("klstage3")))
void kl_stage3_impl(void) {
    uint8_t ks[32];
    uint8_t pt[128];
    uint32_t len = g_data3_len;
    if (len < 21 || len > 128) return;
    for (uint32_t off = 0, ctr = 0; off < len; off += 32, ctr++) {
        uint8_t m[40];
        m[0] = 'K'; m[1] = 'L'; m[2] = 'C'; m[3] = 'T';
        memcpy(m + 4, g_key, 32);
        m[36] = (uint8_t)ctr; m[37] = (uint8_t)(ctr >> 8);
        m[38] = (uint8_t)(ctr >> 16); m[39] = (uint8_t)(ctr >> 24);
        kl_hash(m, 40, ks);
        for (uint32_t j = 0; j < 32 && off + j < len; j++)
            pt[off + j] = (uint8_t)(g_data3[off + j] ^ ks[j]);
    }
    if (pt[0] != 'K' || pt[1] != 'L' || pt[2] != 'R' || pt[3] != 'T')
        return;
    uint32_t crc = kl_crc32(pt, len - 4);
    uint32_t got = (uint32_t)pt[len - 4] | ((uint32_t)pt[len - 3] << 8)
                 | ((uint32_t)pt[len - 2] << 16)
                 | ((uint32_t)pt[len - 1] << 24);
    if (crc != got) return;
    memcpy(g_serial, pt + 5, 8);
}

/* ------------------------------------------------------------- pack helper */

static uint32_t ld32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static uint32_t lz_decompress(const uint8_t *src, uint32_t slen,
                              uint8_t *dst, uint32_t dlen) {
    uint32_t si = 0, di = 0;
    while (si < slen && di < dlen) {
        uint8_t ctl = src[si++];
        for (int bit = 0; bit < 8 && di < dlen; bit++) {
            if (ctl & (1u << bit)) {
                if (si >= slen) return di;
                dst[di++] = src[si++];
            } else {
                if (si + 1 >= slen) return di;
                uint32_t dist = src[si++];
                uint32_t l = (uint32_t)src[si++] + 3u;
                if (dist == 0 || dist > di) return di;
                for (uint32_t j = 0; j < l && di < dlen; j++) {
                    dst[di] = dst[di - dist];
                    di++;
                }
            }
        }
    }
    return di;
}

static void kl_run_stage(int idx, const uint8_t *blob, uintptr_t sec_start,
                         uintptr_t sec_stop, uint8_t *data_buf,
                         uint32_t *data_len, const uint8_t key[32],
                         void (*fn)(void)) {
    uint32_t plain_len = ld32(blob);
    uint32_t comp_len = ld32(blob + 4);
    uint8_t comp = blob[8];
    const uint8_t *payload = blob + 12;
    uintptr_t ps = sec_start & ~(uintptr_t)4095;
    uintptr_t pe = (sec_stop + 4095) & ~(uintptr_t)4095;
    size_t span = (size_t)(pe - ps);
    (void)idx;
    kl_guard_check();
    if (plain_len > sizeof(g_plain) || comp_len > sizeof(g_scratch))
        kexit(3);
    memcpy(g_scratch, payload, comp_len);
    kl_xors(key, g_scratch, comp_len);
    uint32_t out_len;
    if (comp == 1) {
        out_len = lz_decompress(g_scratch, comp_len, g_plain, plain_len);
    } else {
        memcpy(g_plain, g_scratch, comp_len);
        out_len = comp_len;
    }
    if (out_len != plain_len) kexit(4);
    uint32_t sec_len = ld32(g_plain);
    uint32_t dlen = ld32(g_plain + 4 + sec_len);
    DBG_HEX("plen:", (const uint8_t *)&plain_len, 4);
    DBG_HEX("clen:", (const uint8_t *)&comp_len, 4);
    DBG_HEX("slen:", (const uint8_t *)&sec_len, 4);
    DBG_HEX("dlen:", (const uint8_t *)&dlen, 4);
    DBG_HEX("code:", g_plain + 4, 8);
    if (sec_len > span || dlen > 128) kexit(5);
    kl_mprotect((void *)ps, span, 3);          /* RW */
    memcpy((void *)sec_start, g_plain + 4, sec_len);
    memcpy(data_buf, g_plain + 8 + sec_len, dlen);
    *data_len = dlen;
    kl_mprotect((void *)ps, span, 5);          /* RX */
    fn();
    kl_guard_check();
    kl_mprotect((void *)ps, span, 3);          /* RW: post-stage snapshot window */
    uint8_t rk[32], rm[35];
    rm[0] = 'K'; rm[1] = 'L'; rm[2] = 'R'; rm[3] = 'O'; rm[4] = 'T';
    memcpy(rm + 5, key, 30);
    kl_hash(rm, 35, rk);
    kl_xors(rk, (uint8_t *)sec_start, (uint32_t)span);
    memset(g_plain, 0, sizeof(g_plain));
    memset(g_scratch, 0, sizeof(g_scratch));
    memset(data_buf, 0, 128);
    *data_len = 0;
    kl_mprotect((void *)ps, span, 5);          /* RX (ciphertext resident) */
}

/* -------------------------------------------------------------------- init */

static void kl_init(void) {
    g_text_crc_ref = kl_crc32((const uint8_t *)__executable_start,
                              (uint32_t)(__klstage1_start - __executable_start));
    g_runtime_seed = g_text_crc_ref;
    uint32_t x = 0x9E3779B9u;
    for (uint32_t i = 0; i < sizeof(g_protected_state); i++) {
        x = x * 1664525u + 1013904223u;
        g_protected_state[i] = (uint8_t)(x >> 24);
    }
    g_state_crc_ref = kl_crc32(g_protected_state, sizeof(g_protected_state));
    g_last_ns = 0;
    DBG_HEX("seed:", (const uint8_t *)&g_runtime_seed, 4);
}

static void kl_derive_k0(uint8_t k0[32]) {
    uint8_t m[12];
    m[0] = 'K'; m[1] = 'L'; m[2] = 'R'; m[3] = 'S'; m[4] = '0';
    m[5] = (uint8_t)g_runtime_seed;
    m[6] = (uint8_t)(g_runtime_seed >> 8);
    m[7] = (uint8_t)(g_runtime_seed >> 16);
    m[8] = (uint8_t)(g_runtime_seed >> 24);
    m[9] = 0; m[10] = 0; m[11] = 0;
    kl_hash(m, 12, k0);
}
static void kl_derive_k1(uint8_t k1[32], const uint8_t k0[32]) {
    uint8_t m[49];
    m[0] = 'K'; m[1] = 'L'; m[2] = 'R'; m[3] = 'S'; m[4] = '1';
    memcpy(m + 5, g_material, 12);
    memcpy(m + 17, k0, 32);
    kl_hash(m, 49, k1);
}
static void kl_derive_k2(uint8_t k2[32], const uint8_t k1[32]) {
    uint8_t m[69];
    m[0] = 'K'; m[1] = 'L'; m[2] = 'R'; m[3] = 'S'; m[4] = '2';
    memcpy(m + 5, g_key, 32);
    memcpy(m + 37, k1, 32);
    kl_hash(m, 69, k2);
}

int main(int argc, char **argv) {
    if (argc >= 2 && memcmp(argv[1], "--selfcheck", 12) == 0)
        return kl_selfcheck(argc, argv);
    if (argc >= 2 && memcmp(argv[1], "--legacy", 9) == 0)
        return kl_legacy(argc, argv);
    if (!kl_resolve_init()) { kputs("INIT-FAIL\n"); return 3; }
    kl_init();
    kl_guard_check();
    unsigned long th = 0;
    if (kl_pthread_create((void *)&th, 0, kl_watchdog, 0) != 0) {
        g_tamper_count++;
        g_tamper_kind = 3;
        kl_die((int)((g_tamper_kind + g_tamper_count - 1u) & 3u));
    }
    kl_guard_check();
    uint8_t k0[32], k1[32], k2[32];
    kl_derive_k0(k0);
    DBG_HEX("k0:", k0, 32);
    kl_run_stage(1, g_chunk1, (uintptr_t)__klstage1_start,
                 (uintptr_t)__klstage1_stop, g_data1, &g_data1_len, k0,
                 kl_stage1_impl);
    kl_guard_check();
    DBG_HEX("mat:", g_material, 12);
    kl_derive_k1(k1, k0);
    DBG_HEX("k1:", k1, 32);
    kl_run_stage(2, g_chunk2, (uintptr_t)__klstage2_start,
                 (uintptr_t)__klstage2_stop, g_data2, &g_data2_len, k1,
                 kl_stage2_impl);
    kl_guard_check();
    DBG_HEX("key:", g_key, 32);
    memset(g_material, 0, sizeof(g_material));
    kl_derive_k2(k2, k1);
    DBG_HEX("k2:", k2, 32);
    kl_run_stage(3, g_chunk3, (uintptr_t)__klstage3_start,
                 (uintptr_t)__klstage3_stop, g_data3, &g_data3_len, k2,
                 kl_stage3_impl);
    kl_guard_check();
    DBG_HEX("ser:", g_serial, 8);
    if (argc >= 2 && strlen(argv[1]) == 8 && g_serial[0] != 0
            && memcmp(argv[1], g_serial, 8) == 0) {
        char out[16];
        out[0] = 'O'; out[1] = 'K'; out[2] = ' ';
        memcpy(out + 3, g_serial, 8);
        out[11] = '\n'; out[12] = 0;
        kputs(out);
    } else {
        kputs("REJECT\n");
    }
    memset(g_key, 0, sizeof(g_key));
    memset(k0, 0, sizeof(k0));
    memset(k1, 0, sizeof(k1));
    memset(k2, 0, sizeof(k2));
    return 0;
}
