// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/vfs.h>
#include <unistd.h>

/* No mounts, partition selection or persistent writes are performed here. */
static const char *const names[] = {"platform", "private"};

static const char *const backing[] = {"/.k2-unlocked/system/platform",
    "/.k2-unlocked/system/platform/private"};

static int private_object(int fd, uid_t owner, mode_t type, mode_t mode)
{
    struct stat st;
    return !fstat(fd, &st) && (st.st_mode & S_IFMT) == type &&
        st.st_uid == owner && (st.st_mode & 07777) == mode &&
        (type != S_IFREG || st.st_nlink == 1);
}

static int read_private(int parent, const char *name, uid_t owner, char *data, size_t capacity)
{
    int fd = openat(parent, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    int ok = private_object(fd, owner, S_IFREG, 0600);
    ssize_t size = ok ? read(fd, data, capacity) : -1;
    close(fd);
    if (size < 1 || (size_t)size >= capacity) return -1;
    data[size] = 0;
    if (memchr(data, 0, (size_t)size)) return -1;
    return (int)size;
}

static int hash_character(char c)
{
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
        (c >= '0' && c <= '9') || c == '.' || c == '/';
}

static int password_hash(const char *text)
{
    if (strncmp(text, "$6$", 3)) return 0;
    const char *p = text + 3, *salt = p;
    while (hash_character(*p)) p++;
    if (p - salt < 1 || p - salt > 16 || *p++ != '$') return 0;
    const char *hash = p;
    while (hash_character(*p)) p++;
    return p - hash == 86 && p[0] == '\n' && p[1] == 0;
}

static int hostname_text(const char *text)
{
    size_t size = strlen(text);
    if (size < 2 || size > 64 || text[size - 1] != '\n') return 0;
    if (text[0] == '-' || text[size - 2] == '-') return 0;
    for (size_t i = 0; i < size - 1; i++)
        if (!((text[i] >= 'a' && text[i] <= 'z') ||
              (text[i] >= 'A' && text[i] <= 'Z') ||
              (text[i] >= '0' && text[i] <= '9') || text[i] == '-')) return 0;
    return 1;
}

static int check_tree(const char *base, uid_t owner, int require_ext4)
{
    int root = open(base, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (root < 0) return 0;
    int ok = private_object(root, owner, S_IFDIR, 0700);
    for (size_t i = 0; ok && i < sizeof(names) / sizeof(names[0]); i++) {
        int fd = openat(root, names[i], O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) { ok = 0; break; }
        ok = private_object(fd, owner, S_IFDIR, 0700);
        if (ok && require_ext4) {
            struct statfs fs;
            ok = !fstatfs(fd, &fs) && fs.f_type == EXT4_SUPER_MAGIC && !(fs.f_flags & ST_RDONLY);
        }
        char data[256];
        if (ok && i == 0) {
            ok = read_private(fd, "hostname", owner, data, sizeof(data)) > 0 && hostname_text(data) &&
                read_private(fd, "schema", owner, data, sizeof(data)) > 0 && !strcmp(data, "2\n");
        }
        if (ok && i == 1)
            ok = read_private(fd, "root-password.sha512", owner, data, sizeof(data)) > 0 && password_hash(data);
        close(fd);
    }
    close(root);
    return ok;
}

static int option(const char *options, const char *value)
{
    if (!options) return 0;
    while (*options) {
        const char *end = strchr(options, ',');
        size_t size = end ? (size_t)(end - options) : strlen(options);
        if (size == strlen(value) && !strncmp(options, value, size)) return 1;
        if (!end) break;
        options = end + 1;
    }
    return 0;
}

static int writable(const char *options)
{
    return option(options, "rw") && !option(options, "ro");
}

/* Mount IDs and source devices are deliberately not installation targets.
 * Only the distribution can select and activate compatible persistent state. */
static int check_mounts(FILE *source, const char *base)
{
    unsigned found[sizeof(names) / sizeof(names[0])] = {0};
    char *line = NULL;
    size_t capacity = 0;
    int ok = 1;
    while (getline(&line, &capacity, source) >= 0) {
        char *save = NULL, *token = strtok_r(line, " \n", &save);
        unsigned field = 0;
        char *mount_root = NULL, *point = NULL, *options = NULL, *fstype = NULL, *super_options = NULL;
        while (token) {
            field++;
            if (field == 4) mount_root = token;
            if (field == 5) point = token;
            if (field == 6) options = token;
            if (!strcmp(token, "-")) {
                fstype = strtok_r(NULL, " \n", &save);
                if (fstype && strtok_r(NULL, " \n", &save))
                    super_options = strtok_r(NULL, " \n", &save);
                break;
            }
            token = strtok_r(NULL, " \n", &save);
        }
        if (!point) continue;
        for (size_t i = 0; i < sizeof(names) / sizeof(names[0]); i++) {
            char expected[512];
            int size = snprintf(expected, sizeof(expected), "%s/%s", base, names[i]);
            if (size < 0 || (size_t)size >= sizeof(expected)) { ok = 0; break; }
            if (strcmp(expected, point)) continue;
            found[i]++;
            if (!mount_root || strcmp(mount_root, backing[i]) || !fstype || strcmp(fstype, "ext4") || !writable(options) || !writable(super_options)) ok = 0;
        }
    }
    free(line);
    return ok && !ferror(source) && found[0] == 1 && found[1] == 1;
}

#ifndef K2_STATE_LIBRARY
int main(int argc, char **argv)
{
    (void)argv;
    if (argc != 1 || geteuid() != 0) return 64;
    FILE *profile = fopen("/etc/k2-unlocked/image-profile", "re");
    char marker[16] = {0};
    if (!profile) return 1;
    int system = fgets(marker, sizeof(marker), profile) && !strcmp(marker, "system\n") && fgetc(profile) == EOF;
    fclose(profile);
    if (!system) return 1;
    FILE *mounts = fopen("/proc/self/mountinfo", "re");
    if (!mounts) return 1;
    int ok = check_mounts(mounts, "/run/k2-unlocked/storage");
    fclose(mounts);
    if (ok) ok = check_tree("/run/k2-unlocked/storage", 0, 1);
    if (!ok) { fputs("Platform storage handoff rejected.\n", stderr); return 1; }
    puts("platform-storage-checked");
    return 0;
}
#endif
