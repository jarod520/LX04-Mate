/* pcmtee.h — GATEWAY_PCM_TEE: read-only, non-blocking PCM tee for the LX04
 * field KWS gate (R25, 2026-12-22).
 *
 * Purpose
 * -------
 * The living-room LX04 is owned by the field `gateway` + `gate-r23b` pair:
 * AAudio capture (3 ch) is downmixed/VPM-processed by the Rust gateway and
 * the resulting 16 kHz mono S16LE PCM is piped into `gate-r23b`'s stdin.
 * `gate5.c`'s audio_pump() reads that PCM and forwards it unchanged to the
 * real `hm-kws.real`. Everything else on the device that opens AAudio beside
 * this pipeline only sees all-zero silence. This header adds an opt-in copy
 * of the exact mono PCM stream that the gate reads (and feeds to hm-kws)
 * so the real TV audio can be recorded for Shadow B double-runs without
 * touching the wake path.
 *
 * Design constraints (see docs/R25-pcm-tee.md)
 * --------------------------------------------
 *  - Default OFF (GATEWAY_PCM_TEE unset/0): pcmtee_push() returns on the
 *    first load of `enabled`; no thread, no fd, no allocation, no syscall.
 *  - The producer is the audio pump thread (the wake path). pcmtee_push()
 *    is strictly non-blocking: it copies <= 4096 bytes into a single-
 *    producer/single-consumer ring (atomics only) and returns. If the ring
 *    is full the chunk is dropped and counted. It never changes or delays
 *    the bytes written to hm-kws.
 *  - A dedicated writer thread drains the ring into the destination
 *    (regular file, FIFO, Unix domain stream socket, or rolling directory
 *    of 16 kHz mono S16LE segment files). FIFO/socket fds are O_NONBLOCK;
 *    EAGAIN waits at most TEE_WRITE_TIMEOUT_MS (default 100 ms, 0 = drop
 *    immediately) and then drops the remainder; EPIPE/ECONNRESET/etc.
 *    close the fd and count, and a later chunk reconnects after
 *    TEE_RETRY_MS. Open/connect failures are counted in tee_open_err and
 *    retried at most once per TEE_RETRY_MS while audio is flowing. No
 *    failure ever crashes or blocks the audio pump.
 *  - SIGPIPE is ignored in pcmtee_start(); sockets also use MSG_NOSIGNAL.
 *  - Stats: periodic and final `[pcm-tee] <tag> {...}` lines on stderr
 *    (which the gateway inherits into gateway.log) and optionally appended
 *    to TEE_DROP_LOG. Keys include tee_written_bytes, tee_dropped_chunks,
 *    tee_open_err, tee_dropped_bytes, tee_write_err, tee_segments,
 *    tee_reconnects, tee_queue_highwater.
 *
 * Environment (parsed by pcmtee_config_from_env):
 *   GATEWAY_PCM_TEE=1          master switch (0/unset = off, zero overhead)
 *   TEE_PATH=...               destination (file / FIFO / .sock / dir)
 *   TEE_MODE=auto|file|fifo|unix|dir   (default auto: trailing '/' or
 *                              existing dir -> dir; existing FIFO -> fifo;
 *                              existing socket or name ending .sock -> unix;
 *                              otherwise regular file)
 *   TEE_SEGMENT_SECS=60        rolling dir segment length (seconds; 0 = one
 *                              file for the whole run)
 *   TEE_SEGMENT_BYTES=...      exact byte override for TEE_SEGMENT_SECS
 *   TEE_KEEP_SEGMENTS=0        rolling dir: keep newest N pcm-*.s16 files
 *                              (0 = keep all; oldest deleted when exceeded)
 *   TEE_LOG_SECS=60            periodic stats line interval (0 = only
 *                              start/summary lines)
 *   TEE_DROP_LOG=...           optional path to append stats lines to
 *   TEE_RETRY_MS=1000          reopen/connect cooldown after a failure
 *   TEE_WRITE_TIMEOUT_MS=100   max wait on a blocked FIFO/socket per chunk
 *   TEE_QUEUE_SLOTS=32         queue depth in 4096-byte chunks (1..32)
 */
#ifndef LX04_PCMTEE_H
#define LX04_PCMTEE_H

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#ifndef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0
#endif

#define PTEE_SLOTS 32
#define PTEE_SLOT_BYTES 4096
#define PTEE_PATH_MAX 512

enum {
    PTEE_MODE_AUTO = 0,
    PTEE_MODE_FILE = 1,
    PTEE_MODE_FIFO = 2,
    PTEE_MODE_UNIX = 3,
    PTEE_MODE_DIR = 4,
};

typedef struct {
    int enabled;
    int mode;
    char path[PTEE_PATH_MAX];
    uint64_t segment_bytes;
    int keep_segments;
    int log_interval_ms;
    int retry_ms;
    int write_timeout_ms;
    char drop_log[PTEE_PATH_MAX];
    int queue_slots;
} PcmTeeConfig;

typedef struct {
    int enabled;                 /* atomic master flag read by pcmtee_push */

    /* immutable config after pcmtee_start */
    int mode;
    char path[PTEE_PATH_MAX];
    char dir[PTEE_PATH_MAX];
    char drop_log[PTEE_PATH_MAX];
    uint64_t segment_bytes;
    int keep_segments;
    int log_interval_ms;
    int retry_ms;
    int write_timeout_ms;
    int queue_slots;

    /* SPSC ring: producer owns head, writer owns tail. */
    uint8_t slots[PTEE_SLOTS][PTEE_SLOT_BYTES];
    uint16_t lengths[PTEE_SLOTS];
    unsigned head;
    unsigned tail;

    /* Producer-owned counters (folded by the writer into the totals). */
    unsigned push_dropped_chunks;
    unsigned push_dropped_bytes;
    unsigned queue_highwater;

    /* Writer-owned state and counters. */
    int fd;
    int opened_once;
    unsigned seg_seq;
    uint64_t seg_bytes_written;
    uint64_t written_bytes;
    uint64_t dropped_chunks;
    uint64_t dropped_bytes;
    uint64_t open_err;
    uint64_t write_err;
    uint64_t segments;
    uint64_t reconnects;
    uint64_t next_open_ms;
    uint64_t next_log_ms;
    char cur_segment[PTEE_PATH_MAX];

    /* Worker control. */
    pthread_t thread;
    int thread_started;
    pthread_mutex_t wake_mu;
    pthread_cond_t wake_cv;
    int stop;
    int busy;
} PcmTee;

/* ---- small helpers ------------------------------------------------------ */

static uint64_t ptee_mono_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

static uint64_t ptee_wall_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (uint64_t)tv.tv_sec * 1000u + (uint64_t)tv.tv_usec / 1000u;
}

static void ptee_sleep_us(unsigned us) {
    struct timespec ts;
    ts.tv_sec = (time_t)(us / 1000000u);
    ts.tv_nsec = (long)(us % 1000000u) * 1000L;
    nanosleep(&ts, NULL);
}

static const char *pcmtee_mode_name(int mode) {
    switch (mode) {
        case PTEE_MODE_FILE: return "file";
        case PTEE_MODE_FIFO: return "fifo";
        case PTEE_MODE_UNIX: return "unix";
        case PTEE_MODE_DIR: return "dir";
        default: return "auto";
    }
}

static int pcmtee_resolve_mode(const char *path, int mode) {
    if (mode != PTEE_MODE_AUTO) return mode;
    size_t n = path ? strlen(path) : 0;
    if (n == 0) return PTEE_MODE_FILE;
    if (path[n - 1] == '/') return PTEE_MODE_DIR;
    struct stat st;
    if (stat(path, &st) == 0) {
        if (S_ISDIR(st.st_mode)) return PTEE_MODE_DIR;
        if (S_ISFIFO(st.st_mode)) return PTEE_MODE_FIFO;
        if (S_ISSOCK(st.st_mode)) return PTEE_MODE_UNIX;
        return PTEE_MODE_FILE;
    }
    if (n >= 5 && strcmp(path + n - 5, ".sock") == 0) return PTEE_MODE_UNIX;
    return PTEE_MODE_FILE;
}

static int pcmtee_config_from_env(PcmTeeConfig *c) {
    if (!c) return 0;
    memset(c, 0, sizeof *c);
    c->mode = PTEE_MODE_AUTO;
    c->segment_bytes = 60ull * 32000ull;
    c->keep_segments = 0;
    c->log_interval_ms = 60000;
    c->retry_ms = 1000;
    c->write_timeout_ms = 100;
    c->queue_slots = PTEE_SLOTS; /* 32 */

    const char *e = getenv("GATEWAY_PCM_TEE");
    int on = e && *e && strcmp(e, "0") != 0;
    if (!on) return 0;
    e = getenv("TEE_PATH");
    if (!e || !*e) return 0;
    if (snprintf(c->path, sizeof c->path, "%s", e) >= (int)sizeof c->path) return 0;
    e = getenv("TEE_MODE");
    if (e && *e) {
        if (strcmp(e, "file") == 0) c->mode = PTEE_MODE_FILE;
        else if (strcmp(e, "fifo") == 0) c->mode = PTEE_MODE_FIFO;
        else if (strcmp(e, "unix") == 0 || strcmp(e, "socket") == 0) c->mode = PTEE_MODE_UNIX;
        else if (strcmp(e, "dir") == 0) c->mode = PTEE_MODE_DIR;
        else c->mode = PTEE_MODE_AUTO;
    }
    e = getenv("TEE_SEGMENT_SECS");
    if (e && *e) {
        double s = atof(e);
        c->segment_bytes = s <= 0.0 ? 0 : (uint64_t)(s * 32000.0 + 0.5);
    }
    e = getenv("TEE_SEGMENT_BYTES");
    if (e && *e) {
        long long b = strtoll(e, NULL, 10);
        c->segment_bytes = b <= 0 ? 0 : (uint64_t)b;
    }
    e = getenv("TEE_KEEP_SEGMENTS");
    if (e && *e) {
        int k = atoi(e);
        c->keep_segments = k > 0 ? k : 0;
    }
    e = getenv("TEE_LOG_SECS");
    if (e && *e) {
        double s = atof(e);
        c->log_interval_ms = s <= 0.0 ? 0 : (int)(s * 1000.0 + 0.5);
    }
    e = getenv("TEE_RETRY_MS");
    if (e && *e) {
        int v = atoi(e);
        if (v >= 0) c->retry_ms = v;
    }
    e = getenv("TEE_WRITE_TIMEOUT_MS");
    if (e && *e) {
        int v = atoi(e);
        if (v >= 0) c->write_timeout_ms = v;
    }
    e = getenv("TEE_DROP_LOG");
    if (e && *e && strcmp(e, "0") != 0 && strcmp(e, "1") != 0) {
        snprintf(c->drop_log, sizeof c->drop_log, "%s", e);
    }
    e = getenv("TEE_QUEUE_SLOTS");
    if (e && *e) {
        int v = atoi(e);
        if (v >= 1 && v <= PTEE_SLOTS) c->queue_slots = v;
    }
    /* keep_segments is only meaningful with >= 1 (never prune the live file) */
    if (c->keep_segments < 0) c->keep_segments = 0;
    c->enabled = 1;
    return 1;
}

/* ---- stats -------------------------------------------------------------- */

static void pcmtee_fold_producer(PcmTee *t) {
    unsigned pc = __atomic_exchange_n(&t->push_dropped_chunks, 0, __ATOMIC_RELAXED);
    unsigned pb = __atomic_exchange_n(&t->push_dropped_bytes, 0, __ATOMIC_RELAXED);
    t->dropped_chunks += pc;
    t->dropped_bytes += pb;
}

static void pcmtee_log_stats(PcmTee *t, const char *tag) {
    char line[1024];
    int n = snprintf(
        line, sizeof line,
        "[pcm-tee] %s {\"mode\":\"%s\",\"path\":\"%s\","
        "\"tee_written_bytes\":%llu,\"tee_dropped_chunks\":%llu,"
        "\"tee_open_err\":%llu,\"tee_dropped_bytes\":%llu,"
        "\"tee_write_err\":%llu,\"tee_segments\":%llu,"
        "\"tee_reconnects\":%llu,\"tee_queue_highwater\":%u}\n",
        tag, pcmtee_mode_name(t->mode), t->path,
        (unsigned long long)t->written_bytes,
        (unsigned long long)t->dropped_chunks,
        (unsigned long long)t->open_err,
        (unsigned long long)t->dropped_bytes,
        (unsigned long long)t->write_err,
        (unsigned long long)t->segments,
        (unsigned long long)t->reconnects,
        __atomic_load_n(&t->queue_highwater, __ATOMIC_RELAXED));
    if (n <= 0) return;
    if ((size_t)n > sizeof line) n = (int)sizeof line;
    fwrite(line, 1, (size_t)n, stderr);
    fflush(stderr);
    if (t->drop_log[0]) {
        int fd = open(t->drop_log, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
        if (fd >= 0) {
            size_t off = 0, total = (size_t)n;
            while (off < total) {
                ssize_t w = write(fd, line + off, total - off);
                if (w > 0) off += (size_t)w;
                else if (w < 0 && errno == EINTR) continue;
                else break;
            }
            close(fd);
        }
    }
}

/* ---- destination handling (writer thread only) -------------------------- */

static int ptee_name_cmp(const void *a, const void *b) {
    return strcmp((const char *)a, (const char *)b);
}

/* Rolling directory: keep at most `keep` newest pcm-*.s16 files. Names embed
 * the wall clock in fixed width (pcm-<13 digits>-<6 digits>.s16), so plain
 * lexical order is chronological. */
static void pcmtee_prune_dir(const char *dir, int keep) {
    if (keep < 1) return;
    DIR *d = opendir(dir);
    if (!d) return;
    char (*names)[96] = NULL;
    size_t n = 0, cap = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        const char *nm = de->d_name;
        size_t l = strlen(nm);
        if (l < 9 || strncmp(nm, "pcm-", 4) != 0 || strcmp(nm + l - 4, ".s16") != 0) continue;
        if (l >= 96) continue;
        if (n == cap) {
            size_t nc = cap ? cap * 2 : 16;
            void *p = realloc(names, nc * sizeof *names);
            if (!p) break;
            names = p;
            cap = nc;
        }
        memcpy(names[n], nm, l + 1);
        n++;
    }
    closedir(d);
    if (n > (size_t)keep) {
        qsort(names, n, sizeof *names, ptee_name_cmp);
        for (size_t i = 0; i + (size_t)keep < n; i++) {
            char full[PTEE_PATH_MAX + 128];
            if (snprintf(full, sizeof full, "%s/%s", dir, names[i]) < (int)sizeof full) {
                unlink(full);
            }
        }
    }
    free(names);
}

static int ptee_open_segment(PcmTee *t) {
    char path[PTEE_PATH_MAX];
    uint64_t wall = ptee_wall_ms();
    for (int attempt = 0; attempt < 100; attempt++) {
        t->seg_seq++;
        int n = snprintf(path, sizeof path, "%s/pcm-%013llu-%06u.s16",
                         t->dir, (unsigned long long)wall, t->seg_seq);
        if (n <= 0 || (size_t)n >= sizeof path) {
            errno = ENAMETOOLONG;
            return -1;
        }
        int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        if (fd >= 0) {
            t->seg_bytes_written = 0;
            snprintf(t->cur_segment, sizeof t->cur_segment, "%s", path);
            t->segments++;
            if (t->keep_segments > 0) pcmtee_prune_dir(t->dir, t->keep_segments);
            return fd;
        }
        if (errno != EEXIST) return -1;
    }
    errno = EEXIST;
    return -1;
}

static int ptee_try_open(PcmTee *t, uint64_t now) {
    int fd = -1;
    switch (t->mode) {
        case PTEE_MODE_FILE: {
            int flags = O_WRONLY | O_CREAT | O_CLOEXEC | (t->opened_once ? O_APPEND : O_TRUNC);
            fd = open(t->path, flags, 0600);
            break;
        }
        case PTEE_MODE_FIFO:
            fd = open(t->path, O_WRONLY | O_NONBLOCK | O_CLOEXEC);
            break;
        case PTEE_MODE_UNIX: {
            int s = socket(AF_UNIX, SOCK_STREAM, 0);
            if (s >= 0) {
                fcntl(s, F_SETFD, FD_CLOEXEC);
                int fl = fcntl(s, F_GETFL, 0);
                if (fl >= 0) fcntl(s, F_SETFL, fl | O_NONBLOCK);
                struct sockaddr_un sa;
                memset(&sa, 0, sizeof sa);
                sa.sun_family = AF_UNIX;
                if (strlen(t->path) >= sizeof sa.sun_path) {
                    close(s);
                    errno = ENAMETOOLONG;
                    break;
                }
                strcpy(sa.sun_path, t->path);
                if (connect(s, (struct sockaddr *)&sa, (socklen_t)sizeof sa) != 0) {
                    int e = errno;
                    close(s);
                    errno = e;
                    break;
                }
                fd = s;
            }
            break;
        }
        case PTEE_MODE_DIR:
            fd = ptee_open_segment(t);
            break;
        default:
            errno = EINVAL;
            break;
    }
    if (fd < 0) {
        t->open_err++;
        t->next_open_ms = now + (uint64_t)t->retry_ms;
        return -1;
    }
    t->fd = fd;
    /* A successful open after a prior success or any open failure is a
     * recovery/reconnect worth surfacing to Muse. */
    if (t->opened_once || t->open_err > 0) t->reconnects++;
    t->opened_once = 1;
    return 0;
}

static void ptee_drop_chunk(PcmTee *t, size_t len) {
    t->dropped_chunks++;
    t->dropped_bytes += len;
}

static void ptee_write_chunk(PcmTee *t, const uint8_t *buf, size_t len, uint64_t now) {
    if (t->fd < 0) {
        if (now < t->next_open_ms) {
            ptee_drop_chunk(t, len);
            return;
        }
        if (ptee_try_open(t, now) != 0) {
            ptee_drop_chunk(t, len);
            return;
        }
    }
    if (t->mode == PTEE_MODE_DIR && t->segment_bytes > 0 &&
        t->seg_bytes_written > 0 && t->seg_bytes_written + len > t->segment_bytes) {
        close(t->fd);
        t->fd = -1;
        if (now < t->next_open_ms) {
            ptee_drop_chunk(t, len);
            return;
        }
        if (ptee_try_open(t, now) != 0) {
            ptee_drop_chunk(t, len);
            return;
        }
    }
    int peer_mode = (t->mode == PTEE_MODE_FIFO || t->mode == PTEE_MODE_UNIX);
    size_t off = 0;
    while (off < len) {
        ssize_t w = (t->mode == PTEE_MODE_UNIX)
                        ? send(t->fd, buf + off, len - off, MSG_NOSIGNAL)
                        : write(t->fd, buf + off, len - off);
        if (w > 0) {
            off += (size_t)w;
            continue;
        }
        if (w < 0 && errno == EINTR) continue;
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) && peer_mode) {
            int ready = 0;
            if (t->write_timeout_ms > 0) {
                uint64_t deadline = ptee_mono_ms() + (uint64_t)t->write_timeout_ms;
                for (;;) {
                    uint64_t n = ptee_mono_ms();
                    if (n >= deadline) break;
                    uint64_t left = deadline - n;
                    struct pollfd p;
                    p.fd = t->fd;
                    p.events = POLLOUT;
                    p.revents = 0;
                    int pr = poll(&p, 1, (int)left);
                    if (pr > 0) {
                        ready = 1;
                        break;
                    }
                    if (pr < 0 && errno == EINTR) continue;
                    break;
                }
            }
            if (ready) continue;
            t->written_bytes += off;
            t->dropped_chunks++;
            t->dropped_bytes += len - off;
            return;
        }
        /* Hard error (EPIPE/ECONNRESET/ENOSPC/...): close, count, retry later. */
        t->write_err++;
        t->written_bytes += off;
        t->dropped_chunks++;
        t->dropped_bytes += len - off;
        if (t->fd >= 0) {
            close(t->fd);
            t->fd = -1;
        }
        t->next_open_ms = now + (uint64_t)t->retry_ms;
        return;
    }
    t->written_bytes += len;
    if (t->mode == PTEE_MODE_DIR) t->seg_bytes_written += len;
}

/* ---- SPSC ring ---------------------------------------------------------- */

static int ptee_pop(PcmTee *t, uint8_t *out, size_t *len) {
    unsigned tail = __atomic_load_n(&t->tail, __ATOMIC_RELAXED);
    unsigned head = __atomic_load_n(&t->head, __ATOMIC_ACQUIRE);
    if (head == tail) return 0;
    /* Mark busy before the tail advance so pcmtee_flush never observes an
     * empty queue with an unprocessed chunk in hand. */
    __atomic_store_n(&t->busy, 1, __ATOMIC_RELEASE);
    unsigned idx = tail % (unsigned)t->queue_slots;
    size_t n = t->lengths[idx];
    memcpy(out, t->slots[idx], n);
    *len = n;
    __atomic_store_n(&t->tail, tail + 1, __ATOMIC_RELEASE);
    return 1;
}

/* ---- writer thread ------------------------------------------------------ */

static void *ptee_writer_main(void *arg) {
    PcmTee *t = (PcmTee *)arg;
    uint8_t buf[PTEE_SLOT_BYTES];
    uint64_t now = ptee_mono_ms();
    t->next_log_ms = t->log_interval_ms > 0 ? now + (uint64_t)t->log_interval_ms : 0;
    pcmtee_log_stats(t, "start");

    int stopping = 0;
    uint64_t drain_deadline = 0;
    for (;;) {
        size_t len = 0;
        if (ptee_pop(t, buf, &len)) {
            uint64_t n2 = ptee_mono_ms();
            int stop_now = __atomic_load_n(&t->stop, __ATOMIC_ACQUIRE) != 0;
            if (stop_now && !stopping) {
                stopping = 1;
                drain_deadline = n2 + 250;
            }
            if (stop_now && n2 >= drain_deadline) {
                /* Bounded shutdown: count the rest as dropped, never hang. */
                ptee_drop_chunk(t, len);
                __atomic_store_n(&t->busy, 0, __ATOMIC_RELEASE);
                continue;
            }
            ptee_write_chunk(t, buf, len, n2);
            __atomic_store_n(&t->busy, 0, __ATOMIC_RELEASE);
            now = ptee_mono_ms();
            if (t->log_interval_ms > 0 && now >= t->next_log_ms) {
                pcmtee_fold_producer(t);
                pcmtee_log_stats(t, "stats");
                t->next_log_ms = now + (uint64_t)t->log_interval_ms;
            }
            continue;
        }
        if (__atomic_load_n(&t->stop, __ATOMIC_ACQUIRE)) break;
        int wait_ms = 50;
        if (t->log_interval_ms > 0 && t->next_log_ms > now) {
            uint64_t d = t->next_log_ms - now;
            if (d < (uint64_t)wait_ms) wait_ms = (int)d;
            if (wait_ms < 1) wait_ms = 1;
        }
        struct timespec ts;
        if (clock_gettime(CLOCK_REALTIME, &ts) == 0) {
            ts.tv_nsec += (long)wait_ms * 1000000L;
            ts.tv_sec += ts.tv_nsec / 1000000000L;
            ts.tv_nsec %= 1000000000L;
            pthread_mutex_lock(&t->wake_mu);
            pthread_cond_timedwait(&t->wake_cv, &t->wake_mu, &ts);
            pthread_mutex_unlock(&t->wake_mu);
        } else {
            ptee_sleep_us((unsigned)wait_ms * 1000u);
        }
        now = ptee_mono_ms();
        if (t->log_interval_ms > 0 && now >= t->next_log_ms) {
            pcmtee_fold_producer(t);
            pcmtee_log_stats(t, "stats");
            t->next_log_ms = now + (uint64_t)t->log_interval_ms;
        }
    }
    if (t->fd >= 0) {
        close(t->fd);
        t->fd = -1;
    }
    pcmtee_fold_producer(t);
    pcmtee_log_stats(t, "summary");
    return NULL;
}

/* ---- public API --------------------------------------------------------- */

static int pcmtee_start(PcmTee *t, const PcmTeeConfig *c) {
    if (!t) return -1;
    memset(t, 0, sizeof *t);
    t->fd = -1;
    if (!c || !c->enabled || !c->path[0]) {
        t->enabled = 0;
        return 0;
    }
    t->mode = pcmtee_resolve_mode(c->path, c->mode);
    snprintf(t->path, sizeof t->path, "%s", c->path);
    snprintf(t->drop_log, sizeof t->drop_log, "%s", c->drop_log);
    snprintf(t->dir, sizeof t->dir, "%s", c->path);
    size_t dl = strlen(t->dir);
    while (dl > 1 && t->dir[dl - 1] == '/') t->dir[--dl] = '\0';
    t->segment_bytes = c->segment_bytes;
    t->keep_segments = c->keep_segments > 0 ? c->keep_segments : 0;
    t->log_interval_ms = c->log_interval_ms > 0 ? c->log_interval_ms : 0;
    t->retry_ms = c->retry_ms >= 0 ? c->retry_ms : 0;
    t->write_timeout_ms = c->write_timeout_ms >= 0 ? c->write_timeout_ms : 0;
    t->queue_slots = (c->queue_slots >= 1 && c->queue_slots <= PTEE_SLOTS)
                         ? c->queue_slots : PTEE_SLOTS;

    /* Writes to a FIFO whose reader vanished raise SIGPIPE; ignore it process-
     * wide (gate5.c already does this in main) and keep EPIPE as an error. */
    signal(SIGPIPE, SIG_IGN);

    if (pthread_mutex_init(&t->wake_mu, NULL) != 0) return -1;
    if (pthread_cond_init(&t->wake_cv, NULL) != 0) {
        pthread_mutex_destroy(&t->wake_mu);
        return -1;
    }
    __atomic_store_n(&t->enabled, 1, __ATOMIC_RELEASE);
    if (pthread_create(&t->thread, NULL, ptee_writer_main, t) != 0) {
        __atomic_store_n(&t->enabled, 0, __ATOMIC_RELEASE);
        pthread_cond_destroy(&t->wake_cv);
        pthread_mutex_destroy(&t->wake_mu);
        return -1;
    }
    t->thread_started = 1;
    return 0;
}

/* Strictly non-blocking producer call from the audio pump thread.
 * Returns the number of bytes queued (0 when the tee is off or the chunk was
 * dropped because the ring is full). Never sleeps, never allocates, never
 * touches the source buffer. */
static int pcmtee_push(PcmTee *t, const void *data, size_t len) {
    if (!t || !__atomic_load_n(&t->enabled, __ATOMIC_ACQUIRE)) return 0;
    if (!data || len == 0) return 0;
    const uint8_t *src = (const uint8_t *)data;
    size_t queued = 0;
    while (len > 0) {
        size_t n = len > PTEE_SLOT_BYTES ? PTEE_SLOT_BYTES : len;
        unsigned head = __atomic_load_n(&t->head, __ATOMIC_RELAXED);
        unsigned tail = __atomic_load_n(&t->tail, __ATOMIC_ACQUIRE);
        if (head - tail >= (unsigned)t->queue_slots) {
            __atomic_fetch_add(&t->push_dropped_chunks, 1u, __ATOMIC_RELAXED);
            __atomic_fetch_add(&t->push_dropped_bytes, (unsigned)n, __ATOMIC_RELAXED);
        } else {
            unsigned idx = head % (unsigned)t->queue_slots;
            memcpy(t->slots[idx], src, n);
            t->lengths[idx] = (uint16_t)n;
            unsigned depth = head - tail + 1;
            unsigned hw = __atomic_load_n(&t->queue_highwater, __ATOMIC_RELAXED);
            if (depth > hw) __atomic_store_n(&t->queue_highwater, depth, __ATOMIC_RELAXED);
            __atomic_store_n(&t->head, head + 1, __ATOMIC_RELEASE);
            if (pthread_mutex_trylock(&t->wake_mu) == 0) {
                pthread_cond_signal(&t->wake_cv);
                pthread_mutex_unlock(&t->wake_mu);
            }
            queued += n;
        }
        src += n;
        len -= n;
    }
    return (int)queued;
}

/* Wait until the queue is empty and the writer is idle (tests / shutdown). */
#if defined(__GNUC__)
__attribute__((unused))
#endif
static int pcmtee_flush(PcmTee *t, int timeout_ms) {
    if (!t || !t->thread_started) return 1;
    uint64_t deadline = ptee_mono_ms() + (uint64_t)(timeout_ms < 0 ? 0 : timeout_ms);
    for (;;) {
        unsigned tail = __atomic_load_n(&t->tail, __ATOMIC_ACQUIRE);
        unsigned head = __atomic_load_n(&t->head, __ATOMIC_ACQUIRE);
        int busy = __atomic_load_n(&t->busy, __ATOMIC_ACQUIRE);
        if (head == tail && !busy) return 1;
        if (ptee_mono_ms() >= deadline) return 0;
        ptee_sleep_us(1000);
    }
}

/* Stop the writer thread. Disables pushes first, drains with a bounded
 * deadline, then joins and emits the final `[pcm-tee] summary` line. */
static void pcmtee_stop(PcmTee *t) {
    if (!t) return;
    __atomic_store_n(&t->enabled, 0, __ATOMIC_RELEASE);
    if (!t->thread_started) return;
    __atomic_store_n(&t->stop, 1, __ATOMIC_RELEASE);
    pthread_mutex_lock(&t->wake_mu);
    pthread_cond_broadcast(&t->wake_cv);
    pthread_mutex_unlock(&t->wake_mu);
    pthread_join(t->thread, NULL);
    t->thread_started = 0;
    /* The audio pump thread is not joined by gate5.c and could still race a
     * load of `enabled`; leaving the wake sync objects in place avoids any
     * use-after-destroy on shutdown (process exits right after). A later
     * pcmtee_start() re-initialises them after memset. */
}

#endif /* LX04_PCMTEE_H */
