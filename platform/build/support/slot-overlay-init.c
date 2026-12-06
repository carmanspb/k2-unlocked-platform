// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
/* PID 1 for an ext4 slot container holding a compressed base and writable layer. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/loop.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

static void fail(const char *step)
{
    perror(step);
    for (;;)
        pause();
}

static void mount_image(const char *image, const char *target, const char *type,
                        unsigned long flags)
{
    int control = open("/dev/loop-control", O_RDWR | O_CLOEXEC);
    if (control < 0)
        fail("open loop control");
    int number = ioctl(control, LOOP_CTL_GET_FREE);
    close(control);
    if (number < 0)
        fail("allocate loop device");

    char device[32];
    snprintf(device, sizeof(device), "/dev/loop%d", number);
    int loop = open(device, O_RDWR | O_CLOEXEC);
    int file = open(image, O_CLOEXEC | O_NOFOLLOW |
                           ((flags & MS_RDONLY) ? O_RDONLY : O_RDWR));
    if (loop < 0 || file < 0)
        fail(image);

    /* The pinned cross toolchain predates the LOOP_CONFIGURE headers. */
    struct loop_info64 info = { .lo_flags = LO_FLAGS_AUTOCLEAR };
    if (ioctl(loop, LOOP_SET_FD, file) < 0)
        fail("attach loop backing file");
    if (ioctl(loop, LOOP_SET_STATUS64, &info) < 0) {
        int error = errno;
        ioctl(loop, LOOP_CLR_FD, 0);
        errno = error;
        fail("configure loop device");
    }
    close(file);
    if (mount(device, target, type, flags, NULL) < 0)
        fail(target);
    close(loop);
}

int main(void)
{
    if (getpid() != 1)
        return EXIT_FAILURE;
    if (mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL) < 0)
        fail("make slot mounts private");
    /* A stock boot can mount the slot read-only before starting PID 1. */
    if (mount(NULL, "/", NULL, MS_REMOUNT, NULL) < 0)
        fail("remount slot read-write");
    mount_image("/base.squashfs", "/lower", "squashfs", MS_RDONLY);
    mount_image("/writable.ext4", "/writable", "ext4", 0);
    if (mount("overlay", "/newroot", "overlay", 0,
              "lowerdir=/lower,upperdir=/writable/upper,workdir=/writable/work") < 0)
        fail("mount composed root");
    if (mkdir("/newroot/.k2-slot", 0700) < 0 && errno != EEXIST)
        fail("create slot mountpoint");
    if (chdir("/newroot") < 0 || syscall(SYS_pivot_root, ".", ".k2-slot") < 0 ||
        chdir("/") < 0)
        fail("switch to composed root");
    if (mount("/.k2-slot/dev", "/dev", NULL, MS_MOVE, NULL) < 0)
        fail("move devtmpfs");
    execl("/sbin/init", "/sbin/init", (char *)NULL);
    fail("launch Alpine init");
}
