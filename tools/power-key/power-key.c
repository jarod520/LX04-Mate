#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <dirent.h>
#include <linux/input.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

#define MATECTL "/data/adb/lx04-mate/matectl"
#define PRESS_LIMIT_US 300000
#define GAP_LIMIT_US 350000

struct gesture {
    int64_t pressed_at;
    int64_t first_release;
    bool dropping;
};

static bool detect(struct gesture *state, const struct input_event *event) {
    if (event->type == EV_SYN && event->code == SYN_DROPPED) {
        *state = (struct gesture){.dropping = true};
        return false;
    }
    if (state->dropping) {
        if (event->type == EV_SYN && event->code == SYN_REPORT) state->dropping = false;
        return false;
    }
    if (event->type != EV_KEY || event->code != KEY_POWER) return false;
    int64_t now = (int64_t)event->time.tv_sec * 1000000 + event->time.tv_usec;
    if (event->value == 1) {
        int64_t gap = now - state->first_release;
        if (state->pressed_at || gap <= 0 || gap > GAP_LIMIT_US) state->first_release = 0;
        state->pressed_at = now;
    } else if (event->value == 0) {
        int64_t held = now - state->pressed_at;
        bool short_press = state->pressed_at && held > 0 && held <= PRESS_LIMIT_US;
        bool match = short_press && state->first_release;
        *state = (struct gesture){.first_release = short_press && !match ? now : 0};
        return match;
    }
    return false;
}

static bool press(struct gesture *state, long down, long up) {
    struct input_event event = {.type = EV_KEY, .code = KEY_POWER, .value = 1};
    event.time.tv_sec = 1;
    event.time.tv_usec = down;
    if (detect(state, &event)) abort();
    event.value = 0;
    event.time.tv_usec = up;
    return detect(state, &event);
}

static int self_test(void) {
    struct gesture state = {0};
    if (press(&state, 154537, 287401) || !press(&state, 402514, 511623)) return 1;
    if (press(&state, 600000, 700000)) return 1;
    state = (struct gesture){0};
    if (press(&state, 1000, 50000) || press(&state, 500000, 600000)) return 1;
    state = (struct gesture){0};
    if (press(&state, 1000, 50000) || press(&state, 120000, 600000) || press(&state, 650000, 700000)) return 1;
    struct input_event event = {.type = EV_SYN, .code = SYN_DROPPED};
    if (detect(&state, &event) || press(&state, 750000, 800000)) return 1;
    puts("power-key self-test passed");
    return 0;
}

static int open_power_key(void) {
    DIR *dir = opendir("/dev/input");
    if (!dir) return -1;
    int power = -1;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (strncmp(entry->d_name, "event", 5)) continue;
        int fd = openat(dirfd(dir), entry->d_name, O_RDONLY | O_CLOEXEC);
        if (fd < 0) continue;
        char name[64] = {0};
        if (ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name) >= 0 && !strcmp(name, "mtk-pmic-keys")) {
            power = fd;
            break;
        }
        close(fd);
    }
    closedir(dir);
    return power;
}

static int toggle(void) {
    FILE *status = popen(MATECTL " status", "r");
    if (!status) return -1;
    char line[128];
    const char *command = NULL;
    bool pinned = false;
    while (fgets(line, sizeof(line), status)) {
        if (!strcmp(line, "stopped\n")) command = MATECTL " start";
        if (!strncmp(line, "running=", 8)) command = MATECTL " stop";
        if (!strcmp(line, "mode=xiaoai-pinned\n")) pinned = true;
    }
    if (pclose(status) != 0 || !command) return -1;
    return system(pinned ? MATECTL " resume" : command);
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--self-test")) return self_test();
    bool observe = argc == 2 && !strcmp(argv[1], "--observe");
    if (!observe && argc != 1) return 2;
    if (!observe) {
        if (access(MATECTL, X_OK) < 0) { perror(MATECTL); return 1; }
        int lock = open("/data/adb/lx04-mate/power-key.lock", O_CREAT | O_RDWR | O_CLOEXEC, 0600);
        if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) < 0) { perror("power-key lock"); return 1; }
    }
    int fd = open_power_key();
    if (fd < 0) { fputs("mtk-pmic-keys unavailable\n", stderr); return 1; }
    fprintf(stderr, "power-key ready (%s)\n", observe ? "observe" : "toggle");
    struct gesture state = {0};
    for (;;) {
        struct input_event event;
        ssize_t n = read(fd, &event, sizeof(event));
        if (n < 0 && errno == EINTR) continue;
        if (n != sizeof(event)) break;
        if (detect(&state, &event)) {
            fputs("power-key double press\n", stderr);
            if (!observe && toggle() != 0) fputs("Mate toggle failed\n", stderr);
        }
    }
    close(fd);
    return 1;
}
