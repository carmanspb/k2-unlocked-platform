// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Never mount user data or write to stock. Import only radio inputs into RAM.
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define STOCK "/run/wifi-stock"
#define FIRMWARE "/run/wifi-fw"
#define LIMIT (16U * 1024 * 1024)
static size_t copied;

static int directory(int parent, const char *name) {
    return openat(parent, name, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
}

static int copy_file(int from, int to, const char *source, const char *dest) {
    int fd = openat(from, source, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    struct stat st;
    if (fd < 0) {printf("wifi-firmware-file-unavailable=%s errno=%d\n", source, errno);return 1;}
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
        st.st_size <= 0 || st.st_size > 4 * 1024 * 1024 ||
        (size_t)st.st_size > LIMIT - copied) {
        printf("wifi-firmware-file-invalid=%s\n", source);
        close(fd);
        return 1;
    }
    int out = openat(to, dest, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (out < 0) { close(fd); return 1; }
    char buffer[4096];
    size_t left = st.st_size;
    int error = 0;
    while (left) {
        ssize_t n = read(fd, buffer, left < sizeof(buffer) ? left : sizeof(buffer));
        if (n <= 0 || write(out, buffer, n) != n) { error = 1; break; }
        left -= n;
    }
    if (close(out)) error = 1;
    close(fd);
    if (error) unlinkat(to, dest, 0);
    else copied += (size_t)st.st_size;
    return error;
}

static int broadcom(int source, int destination, bool ap6256) {
    const char *base = ap6256 ? "brcmfmac43456-sdio" : "brcmfmac43430-sdio";
    const char *stock_bin = ap6256 ? "fw_bcm43456c5_ag.bin" : "fw_bcm43438a1.bin";
    const char *stock_txt = ap6256 ? "nvram_ap6256.txt" : "nvram_ap6212a.txt";
    char binary[64], calibration[64], clm[64];
    snprintf(binary, sizeof(binary), "%s.bin", base);
    snprintf(calibration, sizeof(calibration), "%s.txt", base);
    snprintf(clm, sizeof(clm), "%s.clm_blob", base);
    if (mkdirat(destination, "brcm", 0700)) return 1;
    int out = directory(destination, "brcm");
    int standard = directory(source, "brcm");
    if (out < 0) { if (standard >= 0) close(standard); return 1; }
    int error;
    if (standard >= 0 && !faccessat(standard, binary, F_OK, AT_SYMLINK_NOFOLLOW) &&
        !faccessat(standard, calibration, F_OK, AT_SYMLINK_NOFOLLOW)) {
        error = copy_file(standard, out, binary, binary) || copy_file(standard, out, calibration, calibration);
        if (!error && !faccessat(standard, clm, F_OK, AT_SYMLINK_NOFOLLOW))
            error = copy_file(standard, out, clm, clm);
    } else {
        error = copy_file(source, out, stock_bin, binary) || copy_file(source, out, stock_txt, calibration);
    }
    if (standard >= 0) close(standard);
    close(out);
    return error;
}

static bool aic_name(const char *name, const char *chip) {
    size_t length = strlen(name);
    if (length < 8 || length > 96 || !strstr(name, chip) ||
        (strcmp(name + length - 4, ".bin") && strcmp(name + length - 4, ".txt"))) return false;
    if (strncmp(name, "fw_", 3) && strncmp(name, "fmacfw_", 7) &&
        strncmp(name, "lmacfw_", 7) && strncmp(name, "aic_", 4)) return false;
    return strspn(name, "abcdefghijklmnopqrstuvwxyz0123456789_.") == length;
}

static int aic(int source, int destination, bool dc) {
    const char *folder = dc ? "aic8800dc" : "aic8800D80";
    const char *chip = dc ? "8800dc" : "8800d80";
    int input = directory(source, folder);
    if (input < 0) {printf("wifi-firmware-folder-unavailable=%s\n",folder);return 1;}
    DIR *entries = fdopendir(input);
    if (!entries) { close(input); return 1; }
    struct dirent *entry;
    int count = 0, error = 0;
    while ((entry = readdir(entries))) {
        if (!aic_name(entry->d_name, chip)) continue;
        if (++count > 32 || copy_file(input, destination, entry->d_name, entry->d_name)) {
            error = 1;
            break;
        }
    }
    closedir(entries);
    const char *required[] = {"aic_userconfig_%s.txt", "fw_adid_%s_u02.bin",
        "fw_patch_%s_u02.bin", "fw_patch_table_%s_u02.bin",
        dc ? "fmacfw_patch_%s_u02.bin" : "fmacfw_%s_u02.bin",
        dc ? "fmacfw_patch_tbl_%s_u02.bin" : NULL,
        dc ? "fmacfw_calib_%s_u02.bin" : NULL, NULL};
    for (int i = 0; required[i]; ++i) {
        char name[96];
        snprintf(name, sizeof(name), required[i], chip);
        if (faccessat(destination, name, R_OK, AT_SYMLINK_NOFOLLOW)) {printf("wifi-firmware-required-missing=%s\n",name);error = 1;}
    }
    return error;
}

static int stock_device(const char **device) {
    struct stat root, stock;
    struct statfs fs;
    struct statvfs flags;
    // Root identity was validated in init immediately before this helper.
    // Repeat it here, then prove the opposite block device/label explicitly.
    if (stat("/", &root) || statfs("/", &fs) || statvfs("/", &flags) ||
        fs.f_type != SQUASHFS_MAGIC || !(flags.f_flag & ST_RDONLY) ||
        major(root.st_dev) != 179 || (minor(root.st_dev) != 6 && minor(root.st_dev) != 7))
        return 1;
    char args[4096];
    FILE *cmdline = fopen("/proc/cmdline", "r");
    if (!cmdline) return 1;
    int read_ok = fgets(args, sizeof(args), cmdline) && strchr(args, '\n');
    fclose(cmdline);
    if (!read_ok) return 1;
    unsigned trial = 0, matching_root = 0, roots = 0;
    char *cursor = NULL;
    for (char *arg = strtok_r(args, " \t\n", &cursor); arg;
         arg = strtok_r(NULL, " \t\n", &cursor)) {
        if (!strcmp(arg, "k2_compatibility=1")) ++trial;
        if (!strncmp(arg, "root=", 5)) {
            ++roots;
            if (!strcmp(arg, minor(root.st_dev) == 6 ? "root=/dev/mmcblk0p6" : "root=/dev/mmcblk0p7"))
                ++matching_root;
        }
    }
    if (trial != 1 || roots != 1 || matching_root != 1) return 1;
    bool stock_a = minor(root.st_dev) == 7;
    *device = stock_a ? "/dev/mmcblk0p6" : "/dev/mmcblk0p7";
    if (lstat(*device, &stock) || !S_ISBLK(stock.st_mode) ||
        stock.st_rdev != makedev(179, stock_a ? 6 : 7)) return 1;
    FILE *label = fopen(stock_a ? "/sys/class/block/mmcblk0p6/uevent" :
                                 "/sys/class/block/mmcblk0p7/uevent", "r");
    if (!label) return 1;
    char line[128];
    bool found = false;
    while (fgets(line, sizeof(line), label))
        if (!strcmp(line, stock_a ? "PARTNAME=rootfsA\n" : "PARTNAME=rootfsB\n")) found = true;
    fclose(label);
    return !found;
}

int main(int argc, char **argv) {
    // Create a private process group so init can stop all userspace children
    // on timeout without waiting for an uninterruptible kernel probe.
    if (argc == 2 && !strcmp(argv[1], "probe")) {
        if (setsid() < 0) return 1;
        execl("/bin/k2-wifi-check", "k2-wifi-check", (char *)NULL);
        return 1;
    }
    if (argc == 2 && !strcmp(argv[1], "cleanup")) {
        int result = 0;
        if (umount2(STOCK, MNT_DETACH) && errno != EINVAL && errno != ENOENT) result = 1;
        if (umount2(FIRMWARE, MNT_DETACH) && errno != EINVAL && errno != ENOENT) result = 1;
        return result;
    }
    if (argc != 2 || (strcmp(argv[1], "ap6256") && strcmp(argv[1], "ap6212a") &&
        strcmp(argv[1], "aic8800dc") && strcmp(argv[1], "aic8800d80"))) return 2;
    const char *device;
    if (stock_device(&device)) {puts("wifi-firmware-source=stock-slot-unverified");return 1;}
    if (mkdir(STOCK, 0700) || mkdir(FIRMWARE, 0700) ||
        mount("tmpfs", FIRMWARE, "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, "size=18m,mode=0700")) {puts("wifi-firmware-source=ram-workspace-unavailable");return 1;}
    // Qualified Creality stock is SquashFS. No fallback to a journaled FS.
    // Never run firmware from this mount or follow symlinks into other mounts.
    if (mount(device, STOCK, "squashfs", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC, "")) {printf("wifi-firmware-source=stock-mount-failed errno=%d\n",errno);return 1;}
    int root = open(STOCK, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
    int lib = root < 0 ? -1 : directory(root, "lib");
    int source = lib < 0 ? -1 : directory(lib, "firmware");
    int destination = open(FIRMWARE, O_DIRECTORY | O_NOFOLLOW | O_RDONLY | O_CLOEXEC);
    int result = 1;
    if (source >= 0 && destination >= 0)
        result = !strncmp(argv[1], "ap", 2) ?
            broadcom(source, destination, !strcmp(argv[1], "ap6256")) :
            aic(source, destination, !strcmp(argv[1], "aic8800dc"));
    else puts("wifi-firmware-source=stock-firmware-folder-unavailable");
    if (source >= 0) close(source);
    if (lib >= 0) close(lib);
    if (root >= 0) close(root);
    if (destination >= 0) close(destination);
    if (umount(STOCK)) {puts("wifi-firmware-source=stock-unmount-failed");result = 1;}
    if (!result) printf("wifi-firmware-source=stock-files-loaded bytes=%zu\n",copied);
    return result;
}
