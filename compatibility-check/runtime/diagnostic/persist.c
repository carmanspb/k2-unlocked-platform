// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Dedicated, bounded filesystem logging. No raw-device writes or repair tools.
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include <termios.h>
#include <signal.h>

#define BASE "/persist/k2-unlocked-diagnostics"
#define KERNEL_LIMIT (8 * 1024 * 1024)
#define SMALL_LIMIT (128 * 1024)
static int mounted;
static void cleanup(void) { if (mounted) umount("/persist"); }
static void fail(const char *s) { perror(s); exit(1); }
static int readtext(const char *path, char *out, size_t size) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, out, size - 1); close(fd);
    if (n < 0) return -1;
    out[n] = 0; return (int)n;
}
static int directory(int parent, const char *name, int create) {
    if (create && mkdirat(parent, name, 0700) && errno != EEXIST) fail("mkdir");
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || st.st_uid || (st.st_mode & 077)) {
        errno = EPERM; fail("private logging directory");
    }
    return fd;
}
static int virtual_machine(void) {
    char data[256];
    int n = readtext("/proc/device-tree/compatible", data, sizeof(data));
    for (int i = 0; i < n; i += (int)strlen(data + i) + 1)
        if (!strcmp(data + i, "linux,dummy-virt")) return 1;
    return 0;
}
static int shared_state(void) {
    int root = open("/persist", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (root < 0) fail("logging mount");
    int base = directory(root, "k2-unlocked", 0);
    int package = directory(base, "kernel-test", 0);
    struct stat support;
    int bundle = -1;
    if (!fstatat(package, "bundle", &support, AT_SYMLINK_NOFOLLOW)) {
        bundle = directory(package, "bundle", 0);
    } else if (errno != ENOENT) fail("test bundle path");
    int state = directory(bundle >= 0 ? bundle : package, "state", 0);
    if (bundle >= 0) close(bundle);
    close(package); close(base); close(root);
    struct stat request;
    if (fstatat(state, "shared-trial-request.json", &request, AT_SYMLINK_NOFOLLOW) ||
        !S_ISREG(request.st_mode) || request.st_nlink != 1 || request.st_uid ||
        (request.st_mode & 077) || request.st_size <= 0 || request.st_size > 4096) {
        errno = EPERM; fail("unverified shared trial state");
    }
    return state;
}
static void locate_udisk(char *selected, size_t selected_size, char *device, size_t device_size) {
    DIR *dir = opendir("/sys/class/block");
    if (!dir) fail("block inventory");
    struct dirent *e; char path[512], data[2048];
    unsigned want_major = 0, want_minor = 0; int count = 0;
    while ((e = readdir(dir))) {
        if (e->d_name[0] == '.' || strspn(e->d_name, "abcdefghijklmnopqrstuvwxyz0123456789") != strlen(e->d_name)) continue;
        snprintf(path, sizeof(path), "/sys/class/block/%s/partition", e->d_name);
        if (access(path, R_OK)) continue;
        snprintf(path, sizeof(path), "/sys/class/block/%s/uevent", e->d_name);
        if (readtext(path, data, sizeof(data)) < 0 || !strstr(data, "\nPARTNAME=UDISK\n")) continue;
        if (strlen(e->d_name) >= selected_size) fail("device name");
        strcpy(selected, e->d_name); count++;
    }
    closedir(dir);
    if (count != 1) { errno = ENODEV; fail("expected exactly one UDISK partition"); }
    fprintf(stderr, "storage-partition-found: %s\n", selected);
    snprintf(path, sizeof(path), "/sys/class/block/%s", selected);
    char resolved[4096]; if (!realpath(path, resolved)) fail("partition parent");
    char *slash = strrchr(resolved, '/'); if (!slash) fail("partition path"); *slash = 0;
    char type_path[sizeof(resolved) + sizeof("/device/type")];
    snprintf(type_path, sizeof(type_path), "%s/device/type", resolved);
    int mmc = readtext(type_path, data, sizeof(data)) > 0 && !strcmp(data, "MMC\n");
    const char *parent = strrchr(resolved, '/');
    if (!mmc && !(virtual_machine() && parent && !strncmp(parent + 1, "vd", 2))) {
        errno = EPERM; fail("UDISK is not internal MMC");
    }
    snprintf(path, sizeof(path), "/sys/class/block/%s/dev", selected);
    if (readtext(path, data, sizeof(data)) < 0 || sscanf(data, "%u:%u", &want_major, &want_minor) != 2) fail("device numbers");
    snprintf(device, device_size, "/dev/%s", selected);
    struct stat st;
    if (lstat(device, &st) || !S_ISBLK(st.st_mode) || st.st_rdev != makedev(want_major, want_minor)) {
        errno = EPERM; fail("UDISK block node mismatch");
    }
}
static void probe_udisk(const char *device) {
    if (mount(device, "/persist", "ext4", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC,
              "noload")) fail("read-only UDISK mount");
    mounted = 1;
    unsigned char sb[1024];
    int fd = open(device, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0 || pread(fd, sb, sizeof(sb), 1024) != sizeof(sb)) fail("ext4 superblock");
    close(fd);
    if (umount("/persist")) fail("unmount inspected UDISK");
    mounted = 0;
    puts(sb[58] == 1 && sb[59] == 0 && !(sb[96] & 4)
         ? "udisk=mounted-read-only" : "udisk=mounted-read-only-journal-recovery-required");
}
static void protect_non_log_partitions(const char *selected) {
    struct dirent *e; char path[512];
    // Protect every other partition in this boot. Whole-disk RO would also block UDISK.
    DIR *dir = opendir("/sys/class/block"); if (!dir) fail("block inventory");
    while ((e = readdir(dir))) {
        if (!strcmp(e->d_name, selected) || e->d_name[0] == '.') continue;
        snprintf(path, sizeof(path), "/sys/class/block/%s/partition", e->d_name);
        if (access(path, R_OK)) continue;
        snprintf(path, sizeof(path), "/dev/%s", e->d_name);
        int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC), ro = 1;
        if (fd < 0 || ioctl(fd, BLKROSET, &ro)) fail("protect non-log partition");
        int observed = 0;
        if (ioctl(fd, BLKROGET, &observed) || observed != 1) fail("verify partition protection");
        close(fd);
    }
    closedir(dir);
    fprintf(stderr, "non-log-partitions-protected\n");
}
static void mount_log_storage(const char *device, int shared) {
    // Enforce block-level read-only during inspection, including orphan handling.
    int inspect_fd = open(device, O_RDONLY | O_NOFOLLOW | O_CLOEXEC), ro = 1;
    if (inspect_fd < 0 || ioctl(inspect_fd, BLKROSET, &ro)) fail("protect UDISK inspection");
    // Inspect without journal replay; refuse an unclean filesystem rather than repair it.
    if (mount(device, "/persist", "ext4", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC,
              "noload")) fail("read-only UDISK mount");
    mounted = 1;
    fprintf(stderr, "storage-inspection-mounted-read-only\n");
    int fd = open(device, O_RDONLY | O_CLOEXEC); unsigned char sb[1024];
    if (fd < 0 || pread(fd, sb, sizeof(sb), 1024) != sizeof(sb)) fail("ext4 superblock");
    close(fd);
    fprintf(stderr, "storage-ext4-state: 0x%02x%02x recover=%u\n", sb[59], sb[58], !!(sb[96] & 4));
    // ext4 magic, clean state, and no journal recovery needed (incompat RECOVER).
    if (sb[56] != 0x53 || sb[57] != 0xef || (sb[58] != 1 || sb[59] != 0) || (sb[96] & 4)) {
        umount("/persist"); errno = EUCLEAN; fail("UDISK needs stock filesystem recovery");
    }
    struct statvfs fs;
    if (statvfs("/persist", &fs) || (unsigned long long)fs.f_bavail * fs.f_frsize < 128ULL * 1024 * 1024) {
        umount("/persist"); errno = ENOSPC; fail("UDISK free space");
    }
    // Validate an existing base before allowing any writable mount.
    struct stat existing;
    if (shared) {
        close(shared_state());
    } else if (!lstat(BASE, &existing)) {
        int check = directory(AT_FDCWD, BASE, 0); close(check);
    } else if (errno != ENOENT) fail("existing logging path");
    if (umount("/persist")) fail("unmount inspected UDISK");
    mounted = 0;
    ro = 0;
    if (ioctl(inspect_fd, BLKROSET, &ro)) fail("enable UDISK log writes");
    close(inspect_fd);
    if (mount(device, "/persist", "ext4", MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOATIME,
              "data=ordered,commit=1")) fail("logging UDISK mount");
    mounted = 1;
    fprintf(stderr, "storage-logging-mounted\n");
}
static void create_log_run(void) {
    int root = open("/persist", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (root < 0) fail("logging mount");
    int base = directory(root, "k2-unlocked-diagnostics", 1);
    if (fsync(root)) fail("flush base directory");
    close(root);
    for (unsigned i = 1; i <= 16; i++) {
        char name[32]; snprintf(name, sizeof(name), "boot-%02u", i);
        if (!mkdirat(base, name, 0700)) {
            if (fsync(base)) fail("flush logging directory");
            close(base); mounted = 0; fprintf(stderr, "storage-run-created\n"); printf(BASE "/%s\n", name); return;
        }
        if (errno != EEXIST) fail("new boot directory");
    }
    errno = ENOSPC; fail("sixteen log runs retained; archive before another test");
}
static void prepare(int shared, int probe) {
    fprintf(stderr, "storage-probe-begin\n");
    char selected[128] = "", device[160];
    locate_udisk(selected, sizeof(selected), device, sizeof(device));
    if (probe) {
        probe_udisk(device);
        return;
    }
    protect_non_log_partitions(selected);
    mount_log_storage(device, shared);
    if (!shared) create_log_run();
}
static int logfile(const char *run, const char *name, size_t limit) {
    if (strlen(run) != strlen(BASE "/boot-01") || strncmp(run, BASE "/boot-", strlen(BASE "/boot-")) ||
        run[strlen(run)-2] < '0' || run[strlen(run)-2] > '1' ||
        run[strlen(run)-1] < '0' || run[strlen(run)-1] > '9') { errno = EINVAL; fail("run path"); }
    int base = directory(AT_FDCWD, BASE, 0);
    int dir = directory(base, run + strlen(BASE) + 1, 0); close(base);
    int fd = openat(dir, name, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_DSYNC | O_CLOEXEC, 0600);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 || st.st_uid ||
        (st.st_mode & 077) || st.st_size < 0 || (size_t)st.st_size >= limit) { errno = EPERM; fail("bounded private log"); }
    if (fsync(dir)) fail("flush log directory");
    close(dir); return fd;
}
static void append(int fd, const char *data, size_t len, size_t limit) {
    struct stat st; if (fstat(fd, &st)) fail("log size");
    if ((size_t)st.st_size + len > limit) { errno = EFBIG; fail("log size limit"); }
    while (len) {
        ssize_t n = write(fd, data, len);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) fail("log write");
        data += n; len -= n;
    }
}
static void shared_log(const char *name) {
    prepare(1, 0);
    int state = shared_state();
    char pending[64];
    snprintf(pending, sizeof(pending), ".%s.tmp", name);
    int fd = openat(state, pending,
                    O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) fail("create private trial log");
    char data[4096];
    ssize_t count;
    while ((count = read(STDIN_FILENO, data, sizeof(data))) > 0)
        append(fd, data, (size_t)count, 132 * 1024);
    if (count < 0 || fsync(fd) || close(fd)) fail("flush private trial log");
    if (linkat(state, pending, state, name, 0) ||
        unlinkat(state, pending, 0) || fsync(state))
        fail("publish shared trial log");
    close(state);
    if (umount("/persist")) fail("unmount trial evidence");
    mounted = 0;
}
#ifndef USB_TTY
#define USB_TTY "/dev/ttyGS0"
#endif
#ifndef USB_KMSG
#define USB_KMSG "/dev/kmsg"
#endif
static int usb_write(int fd, const char *data, size_t len) {
    while (len) {
        ssize_t n = write(fd, data, len);
        if (n > 0) { data += n; len -= (size_t)n; continue; }
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            struct pollfd p = { fd, POLLOUT, 0 };
            if (poll(&p, 1, 500) > 0 && !(p.revents & (POLLERR | POLLHUP))) continue;
        }
        return -1;
    }
    return 0;
}
static int usb_file(int output, const char *path, size_t limit) {
    int input = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (input < 0) return usb_write(output, "source-unavailable\n", 19);
    size_t total = 0; int result = 0;
    while (total < limit) {
        char buf[16384]; ssize_t n = read(input, buf, sizeof(buf));
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EPIPE) continue;
        if (n <= 0) break;
        size_t count = (size_t)n < limit - total ? (size_t)n : limit - total;
        if (usb_write(output, buf, count)) { result = -1; break; }
        total += count;
    }
    close(input); return result;
}
static void usb_stream(const char *startup) {
    signal(SIGPIPE, SIG_IGN);
    for (;;) {
        int fd = open(USB_TTY, O_WRONLY | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
        if (fd >= 0) {
            struct termios settings;
            if (!tcgetattr(fd, &settings)) { cfmakeraw(&settings); tcsetattr(fd, TCSANOW, &settings); }
            const char *begin = "\nK2-USB-DIAGNOSTIC-BEGIN\nSTARTUP\n";
            const char *kernel = "\nKERNEL\n";
            const char *end = "\nK2-USB-DIAGNOSTIC-END\n";
            if (!usb_write(fd, begin, strlen(begin)) &&
                !usb_file(fd, startup, SMALL_LIMIT) &&
                !usb_write(fd, kernel, strlen(kernel)) &&
                !usb_file(fd, USB_KMSG, 1024 * 1024))
                usb_write(fd, end, strlen(end));
            close(fd);
        }
        sleep(2);
    }
}
int main(int argc, char **argv) {
    umask(077);
    atexit(cleanup);
    if ((argc == 2 || argc == 3) && !strcmp(argv[1], "usb")) {
        usb_stream(argc == 3 ? argv[2] : "/startup.log"); return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "probe-udisk")) { prepare(0, 1); return 0; }
    if (argc == 2 && !strcmp(argv[1], "prepare")) { prepare(0, 0); return 0; }
    if (argc == 2 && !strcmp(argv[1], "shared-trial")) { shared_log("shared-trial.log"); return 0; }
    if (argc == 2 && !strcmp(argv[1], "shared-checkpoint")) { shared_log("shared-checkpoint.log"); return 0; }
    if (argc == 2 && !strcmp(argv[1], "shared-device-tree")) { shared_log("shared-device-tree.log"); return 0; }
    if (argc != 3) return 2;
    if (!strcmp(argv[1], "note") || !strcmp(argv[1], "startup")) {
        int snapshot = !strcmp(argv[1], "startup");
        int fd = logfile(argv[2], snapshot ? "startup.log" : "progress.log", SMALL_LIMIT);
        struct stat st;
        if (fstat(fd, &st)) fail("startup log size");
        // RAM startup output is append-only. Persist only its newly appended bytes.
        size_t skip = snapshot ? (size_t)st.st_size : 0;
        char buf[4096]; ssize_t n;
        while ((n = read(STDIN_FILENO, buf, sizeof(buf))) > 0) {
            size_t discard = skip < (size_t)n ? skip : (size_t)n;
            skip -= discard;
            if ((size_t)n > discard) append(fd, buf + discard, (size_t)n - discard, SMALL_LIMIT);
        }
        if (n < 0 || skip) fail("startup/progress input");
        close(fd); return 0;
    }
    if (strcmp(argv[1], "follow")) return 2;
    int fd = logfile(argv[2], "kernel.log", KERNEL_LIMIT);
    int input = open("/dev/kmsg", O_RDONLY | O_NONBLOCK | O_CLOEXEC); if (input < 0) fail("kernel ring buffer");
    int progress = logfile(argv[2], "progress.log", SMALL_LIMIT);
    const char *ready = "kernel-reader-ready\n";
    append(progress, ready, strlen(ready), SMALL_LIMIT); close(progress);
    // New /dev/kmsg readers start at the oldest retained record, including early boot.
    for (;;) {
        char buf[16384]; ssize_t n = read(input, buf, sizeof(buf));
        if (n > 0) append(fd, buf, n, KERNEL_LIMIT);
        else if (n < 0 && errno == EPIPE) append(fd, "kernel-ring-overrun\n", 20, KERNEL_LIMIT);
        else if (n < 0 && errno != EAGAIN && errno != EINTR) fail("kernel read");
        else { struct pollfd p = { input, POLLIN, 0 }; if (poll(&p, 1, 1000) < 0 && errno != EINTR) fail("kernel poll"); }
    }
}
