// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Development-only: open the verified inactive watchdog, read its state, never ping or close it.
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/watchdog.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

static int equals(const char *path, const char *expected) {
    char data[128];
    FILE *file=fopen(path,"r");
    if (!file) return 0;
    size_t n=fread(data,1,sizeof(data)-1,file);fclose(file);data[n]=0;
    return !strcmp(data,expected);
}
_Noreturn static void hold(void) {
    for (;;) pause();
}
int main(void) {
    unsigned major_number,minor_number;char extra;
    struct stat before,after,device,expected;struct watchdog_info info={0};int timeout=0;
    if (!equals("/run/private/watchdog-expiry-preflight","checked\n") ||
        !equals("/sys/class/watchdog/watchdog0/identity","sunxi-wdt\n") ||
        !equals("/sys/class/watchdog/watchdog0/state","inactive\n") ||
        !equals("/sys/class/watchdog/watchdog0/nowayout","0\n") ||
        !equals("/sys/class/watchdog/watchdog0/timeout","16\n") ||
        stat("/sys/class/watchdog/watchdog0/device",&device) ||
        stat("/sys/bus/platform/devices/20500a0.watchdog",&expected) ||
        device.st_dev!=expected.st_dev || device.st_ino!=expected.st_ino) return 1;
    FILE *file=fopen("/sys/class/watchdog/watchdog0/dev","r");
    if (!file) return 1;
    int fields=fscanf(file,"%u:%u %c",&major_number,&minor_number,&extra);fclose(file);
    if (fields!=2 || lstat("/dev/watchdog0",&before) || !S_ISCHR(before.st_mode) ||
        before.st_rdev!=makedev(major_number,minor_number)) return 1;
    int evidence=open("/run/private/watchdog-expiry-ready",O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (evidence<0) return 1;
    // Ignore termination that could otherwise close the descriptor and change watchdog behavior.
    signal(SIGTERM,SIG_IGN);signal(SIGINT,SIG_IGN);signal(SIGHUP,SIG_IGN);
    if (unlink("/run/private/watchdog-expiry-preflight")) return 1;
    int fd=open("/dev/watchdog0",O_WRONLY|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) {
        dprintf(evidence,"watchdog-expiry-open-failed\n");close(evidence);return 1;
    }
    int verified=!fstat(fd,&after) && after.st_ino==before.st_ino && after.st_dev==before.st_dev &&
        after.st_rdev==before.st_rdev && !ioctl(fd,WDIOC_GETSUPPORT,&info) &&
        !memcmp(info.identity,"sunxi-wdt\0",10) && !ioctl(fd,WDIOC_GETTIMEOUT,&timeout) && timeout==16 &&
        equals("/sys/class/watchdog/watchdog0/state","active\n");
    const char *message=verified ?
        "watchdog-expiry-armed-timeout-16\nwatchdog-expiry-state-active\nwatchdog-expiry-no-user-keepalive\n" :
        "watchdog-expiry-opened-but-verification-failed\n";
    // Only this RAM receipt is written. The watchdog descriptor is never written or closed.
    size_t length=strlen(message),done=0;
    while (done<length) {
        ssize_t n=write(evidence,message+done,length-done);
        if (n<=0) hold();
        done+=(size_t)n;
    }
    fsync(evidence);close(evidence);
    hold();
}
