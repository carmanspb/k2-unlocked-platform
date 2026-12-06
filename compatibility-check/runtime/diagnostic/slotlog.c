// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Single bounded snapshot in an explicitly marked inactive kernel B tail.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define SLOT_SIZE (16U * 1024 * 1024)
#define LOG_OFFSET (14U * 1024 * 1024)
#define WINDOW (SLOT_SIZE - LOG_OFFSET)
#define PAGE 4096U
#define CAPACITY (WINDOW - 2 * PAGE)
#define HALF (WINDOW / 2)
static int phase = 0;
static int journal = 0;
static off_t record_start = LOG_OFFSET + PAGE;
static off_t record_end = SLOT_SIZE;
static const unsigned char guard_magic[16] = "K2SLOTLOGv1";
static const unsigned char journal_magic[16] = "K2SLOTLOGv2";
static const unsigned char record_magic[16] = "K2LOGRECORDv1";
static const unsigned char writing_magic[16] = "K2LOGWRITINGv1";

static void fail(const char *message) { perror(message); exit(1); }
static void require(int condition, const char *message) {
    if (!condition) { errno = EPERM; fail(message); }
}
static uint32_t le32(const unsigned char *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static uint32_t be32(const unsigned char *p) {
    return (uint32_t)p[3] | (uint32_t)p[2] << 8 | (uint32_t)p[1] << 16 | (uint32_t)p[0] << 24;
}
static void put32(unsigned char *p, uint32_t value) {
    for (unsigned i = 0; i < 4; i++) p[i] = value >> (8 * i);
}
static uint32_t crc32_update(uint32_t crc, const unsigned char *p, size_t length) {
    for (size_t i = 0; i < length; i++) {
        crc ^= p[i];
        for (unsigned bit = 0; bit < 8; bit++) crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1)));
    }
    return crc;
}
static uint32_t crc32(const unsigned char *p, size_t length) {
    return ~crc32_update(~0U, p, length);
}
static int zero(const unsigned char *p, size_t length) {
    for (size_t i = 0; i < length; i++) if (p[i]) return 0;
    return 1;
}
static void read_at(int fd, void *data, size_t size, off_t offset) {
    size_t done = 0;
    while (done < size) {
        ssize_t count = pread(fd, (char *)data + done, size - done, offset + done);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) fail("read log image");
        done += (size_t)count;
    }
}
static void write_log(int fd, const void *data, size_t size, off_t offset) {
    require(offset >= record_start && offset <= record_end && size <= (uint64_t)(record_end - offset),
            "log write outside reserved record window");
    size_t done = 0;
    while (done < size) {
        ssize_t count = pwrite(fd, (const char *)data + done, size - done, offset + done);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) fail("write bounded log record");
        done += (size_t)count;
    }
}
static void text(const char *path, char *data, size_t capacity) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) fail("read device metadata");
    ssize_t count = read(fd, data, capacity - 1);
    if (count < 0) fail("device metadata");
    require((size_t)count < capacity - 1, "truncated device metadata");
    data[count] = 0;
    close(fd);
}
static void partition_text(const char *partition, const char *field, char *data, size_t capacity) {
    char path[256];
    require(snprintf(path, sizeof(path), "/sys/class/block/%s/%s", partition, field) < (int)sizeof(path),
            "partition metadata path");
    text(path, data, capacity);
}
static int production(void) {
    char data[8192];
    text("/proc/cmdline", data, sizeof(data));
    int armed = 0;
    for (char *p = strtok(data, " \t\r\n"); p; p = strtok(NULL, " \t\r\n"))
        if (!strcmp(p, "k2_slot_log=1")) armed = 1;
    require(armed, "explicit B-tail boot flag required");
    text("/proc/device-tree/compatible", data, sizeof(data));
    int vm = !strcmp(data, "linux,dummy-virt");
    const char *partition = vm ? "vda5" : "mmcblk0p5";
    if (!vm) {
        text("/sys/class/block/mmcblk0/device/type", data, sizeof(data));
        require(!strcmp(data, "MMC\n"), "B-tail target must be internal MMC");
    }
    partition_text(partition, "partition", data, sizeof(data));
    require(!strcmp(data, "5\n"), "B-tail partition number");
    partition_text(partition, "size", data, sizeof(data));
    require(!strcmp(data, "32768\n"), "B-tail partition geometry");
    partition_text(partition, "uevent", data, sizeof(data));
    require(strstr(data, "\nPARTNAME=bootB\n") != NULL, "B-tail partition label");
    partition_text(partition, "dev", data, sizeof(data));
    unsigned major_number, minor_number;
    require(sscanf(data, "%u:%u", &major_number, &minor_number) == 2, "B-tail device numbers");
    const char *device = vm ? "/dev/vda5" : "/dev/mmcblk0p5";
    int fd = open(device, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_DSYNC);
    if (fd < 0) fail("open inactive B");
    struct stat info;
    int ro = 1;
    uint64_t bytes = 0;
    require(!fstat(fd, &info) && S_ISBLK(info.st_mode) && info.st_rdev == makedev(major_number, minor_number),
            "B-tail block node mismatch");
    require(!ioctl(fd, BLKGETSIZE64, &bytes) && bytes == SLOT_SIZE, "B-tail device size");
    require(!ioctl(fd, BLKROGET, &ro) && !ro, "B-tail target is protected read-only");
    return fd;
}
static int fixture(const char *path) {
    int fd = open(path, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_DSYNC);
    if (fd < 0) fail("open disposable image");
    struct stat info;
    require(!fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_nlink == 1 &&
            info.st_uid == getuid() && !(info.st_mode & 077) && info.st_size == SLOT_SIZE,
            "fixture must be an owned private 16 MiB regular file");
    return fd;
}
static void validate(int fd, unsigned char guard[PAGE]) {
    unsigned char header[2048], buffer[16384];
    read_at(fd, header, sizeof(header), 0);
    require(!memcmp(header, "ANDROID!", 8) && le32(header + 36) == 2048 &&
            le32(header + 40) == 2 && le32(header + 1644) == 1660,
            "unsupported Android kernel image");
    uint64_t kernel = le32(header + 8), tree = le32(header + 1648);
    uint64_t tree_offset = 2048 + ((kernel + 2047) / 2048) * 2048;
    require(kernel && tree && !le32(header + 16) && !le32(header + 24) &&
            zero(header + 1632, 12) && tree_offset + ((tree + 2047) / 2048) * 2048 <= LOG_OFFSET,
            "boot payload overlaps B-tail window");
    read_at(fd, buffer, 8, (off_t)tree_offset);
    require(be32(buffer) == 0xd00dfeed && be32(buffer + 4) == tree, "bootloader FDT bounds");
    read_at(fd, guard, PAGE, LOG_OFFSET);
    require((!memcmp(guard, guard_magic, 16) || !memcmp(guard, journal_magic, 16)) && le32(guard + 16) == SLOT_SIZE &&
            le32(guard + 20) == LOG_OFFSET && le32(guard + 24) == WINDOW &&
            le32(guard + 32) == crc32(guard, 32) && zero(guard + 36, PAGE - 36), "invalid B-tail marker");
    journal = !memcmp(guard, journal_magic, 16);
    require(journal || !phase, "final records require journal v2");
    if (journal) {
        record_start = phase ? LOG_OFFSET + HALF : LOG_OFFSET + PAGE;
        record_end = phase ? SLOT_SIZE : LOG_OFFSET + HALF;
    }
    uint32_t checksum = ~0U;
    for (off_t offset = 0; offset < LOG_OFFSET; offset += sizeof(buffer)) {
        read_at(fd, buffer, sizeof(buffer), offset);
        checksum = crc32_update(checksum, buffer, sizeof(buffer));
    }
    require(~checksum == le32(guard + 28), "B-tail kernel prefix changed");
    for (off_t offset = record_start; offset < record_end; offset += PAGE) {
        read_at(fd, buffer, PAGE, offset);
        require(zero(buffer, PAGE), "B-tail record already used or interrupted");
    }
}
// Journal mode uses only the marked inactive kernel tail, never shared userdata.
static void protect_other_partitions(void) {
    DIR *dir = opendir("/sys/class/block");
    if (!dir) fail("partition protection inventory");
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        char path[512];
        if (entry->d_name[0] == '.' || !strcmp(entry->d_name, "mmcblk0p5") ||
            !strcmp(entry->d_name, "vda5")) continue;
        require(snprintf(path, sizeof(path), "/sys/class/block/%s/partition", entry->d_name) < (int)sizeof(path), "partition path");
        if (access(path, F_OK)) continue;
        require(snprintf(path, sizeof(path), "/dev/%s", entry->d_name) < (int)sizeof(path), "block path");
        int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC), ro = 1, actual = 0;
        if (fd < 0 || ioctl(fd, BLKROSET, &ro) || ioctl(fd, BLKROGET, &actual) || actual != 1)
            fail("protect non-log partition");
        close(fd);
    }
    closedir(dir);
}
static unsigned char *read_snapshot(size_t capacity,size_t *result_length) {
    unsigned char *payload = malloc(capacity + 1);
    if (!payload) fail("snapshot buffer");
    size_t length = 0;
    while (length <= capacity) {
        ssize_t count = read(STDIN_FILENO, payload + length, capacity + 1 - length);
        if (count < 0 && errno == EINTR) continue;
        if (count < 0) fail("snapshot input");
        if (!count) break;
        length += (size_t)count;
    }
    require(length && length <= capacity, "empty or oversized snapshot");
    *result_length=length;
    return payload;
}

int main(int argc, char **argv) {
    int fd;
    if (argc == 2 && (!strcmp(argv[1], "record") || !strcmp(argv[1], "final"))) {
        phase = !strcmp(argv[1], "final"); fd = production();
    }
    else if ((argc == 3 || argc == 4) && !strcmp(argv[1], "--fixture")) {
        require(argc == 3 || !strcmp(argv[3], "final"), "unknown fixture phase");
        phase = argc == 4; fd = fixture(argv[2]);
    }
    else { fprintf(stderr, "Usage: k2-slotlog record | --fixture PRIVATE_IMAGE\n"); return 2; }
    if (flock(fd, LOCK_EX | LOCK_NB)) fail("exclusive B-tail logger");
    unsigned char guard[PAGE];
    validate(fd, guard);
    int live = argc == 2;
    if (live && journal && !phase) protect_other_partitions();
    size_t capacity = record_end - record_start - PAGE;
    size_t length;
    unsigned char *payload=read_snapshot(capacity,&length);
    // Reserve the one-shot record even if an interrupted payload contains only zeros.
    unsigned char busy[PAGE] = {0};
    memcpy(busy, writing_magic, 16);
    write_log(fd, busy, PAGE, record_start);
    if (fsync(fd)) fail("flush B-tail reservation");
    // Commit metadata only after the entire payload is flushed.
    write_log(fd, payload, length, record_start + PAGE);
    if (fsync(fd)) fail("flush B-tail payload");
#ifdef K2_SLOTLOG_TEST_STOP_AFTER_PAYLOAD
    // Used only by the disposable VM power-cut negative control.
    puts("slotlog-test-payload-flushed"); fflush(stdout);
    for (;;) pause();
#endif
    unsigned char frame[PAGE] = {0};
    memcpy(frame, record_magic, 16);
    put32(frame + 16, (uint32_t)length);
    put32(frame + 20, crc32(payload, length));
    put32(frame + 24, le32(guard + 28));
    put32(frame + 28, crc32(frame, 28));
    write_log(fd, frame, PAGE, record_start);
    if (fsync(fd)) fail("flush B-tail commit");
    if (live && journal && phase) {
        int ro = 1;
        if (ioctl(fd, BLKROSET, &ro)) fail("protect completed log partition");
    }
    close(fd); free(payload);
    puts("B-tail snapshot committed");
    return 0;
}
