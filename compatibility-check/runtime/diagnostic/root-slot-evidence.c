// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Only write within the reserved evidence window of the mounted test root.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define ROOT_SIZE (300ULL * 1024 * 1024)
#define WINDOW_START (ROOT_SIZE - 512 * 1024)
#define PAGE 4096
#define RECORD_SIZE (136 * 1024)
#define LIMIT (132 * 1024)

static uint32_t checksum(const unsigned char *data, size_t length) {
    uint32_t crc = UINT32_MAX;
    while (length--) {
        crc ^= *data++;
        for (unsigned bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1)));
    }
    return ~crc;
}

static void put32(unsigned char *p, uint32_t value) {
    for (unsigned i = 0; i < 4; i++) p[i] = value >> (8 * i);
}

static int verify_boot_arguments(const char *path) {
    char args[4096];
    FILE *cmdline = fopen("/proc/cmdline", "r");
    if (!cmdline || !fgets(args, sizeof(args), cmdline) || !strchr(args, '\n')) {
        fputs("Could not verify test boot arguments\n", stderr);
        return 1;
    }
    fclose(cmdline);
    unsigned trial = 0, matching_root = 0, roots = 0;
    char *cursor = NULL;
    for (char *arg = strtok_r(args, " \t\n", &cursor); arg;
         arg = strtok_r(NULL, " \t\n", &cursor)) {
        if (!strcmp(arg, "k2_compatibility=1")) trial++;
        if (!strncmp(arg, "root=", 5)) {
            roots++;
            if (!strcmp(arg + 5, path)) matching_root++;
        }
    }
    if (trial != 1 || roots != 1 || matching_root != 1) {
        fputs("Could not verify test boot arguments\n", stderr);
        return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 2 || strlen(argv[1]) != 1 || argv[1][0] < '0' || argv[1][0] > '2')
        return 2;

    struct stat root, device;
    struct statfs fs;
    struct statvfs mount;
    if (stat("/", &root) || statfs("/", &fs) || statvfs("/", &mount) ||
        fs.f_type != SQUASHFS_MAGIC || !(mount.f_flag & ST_RDONLY) ||
        major(root.st_dev) != 179 || (minor(root.st_dev) != 6 && minor(root.st_dev) != 7)) {
        fputs("Evidence requires a read-only test root on internal eMMC\n", stderr);
        return 1;
    }

    const char *path = minor(root.st_dev) == 6 ? "/dev/mmcblk0p6" : "/dev/mmcblk0p7";
    if (verify_boot_arguments(path)) return 1;
    int fd = open(path, O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_DSYNC);
    uint64_t size = 0;
    unsigned char guard[PAGE];
    if (fd < 0 || fstat(fd, &device) || !S_ISBLK(device.st_mode) || device.st_rdev != root.st_dev ||
        ioctl(fd, BLKGETSIZE64, &size) || size != ROOT_SIZE ||
        pread(fd, guard, sizeof(guard), WINDOW_START) != (ssize_t)sizeof(guard) ||
        memcmp(guard, "K2ROOTLOGv1", 12) || guard[12] != minor(root.st_dev)) {
        fputs("Test slot evidence reservation is unavailable\n", stderr);
        return 1;
    }

    // Commit the header after flushing the payload. A torn record fails CRC validation.
    static unsigned char payload[LIMIT + 1];
    size_t length = fread(payload, 1, sizeof(payload), stdin);
    if (ferror(stdin) || !length || length > LIMIT) {
        fputs("Test evidence exceeds its record capacity\n", stderr);
        return 1;
    }
    off_t offset = WINDOW_START + PAGE + (argv[1][0] - '0') * RECORD_SIZE;
    unsigned char header[PAGE] = "K2ROOTRECv1";
    memcpy(header + 16, guard + 16, 16);
    put32(header + 32, length);
    put32(header + 36, checksum(payload, length));
    if (pwrite(fd, payload, length, offset + PAGE) != (ssize_t)length || fsync(fd) ||
        pwrite(fd, header, sizeof(header), offset) != (ssize_t)sizeof(header) || fsync(fd) || close(fd)) {
        perror("Write test slot evidence");
        return 1;
    }
    return 0;
}
