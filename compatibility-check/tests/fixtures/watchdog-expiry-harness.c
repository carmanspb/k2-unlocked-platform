// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/watchdog.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
static const char *fixture;
static int opened;
static void path(char *out,size_t n,const char *name) { snprintf(out,n,"%s%s",fixture,name); }
static void event(const char *name) {
    char p[1024];path(p,sizeof(p),"/events");FILE *f=fopen(p,"a");if (!f) abort();fputs(name,f);fclose(f);
}
static FILE *fixture_fopen(const char *name,const char *mode) {
    char p[1024];path(p,sizeof(p),name);return fopen(p,mode);
}
static int fixture_stat(const char *name,struct stat *value) {
    char p[1024];path(p,sizeof(p),name);return stat(p,value);
}
static void node(struct stat *value) {
    memset(value,0,sizeof(*value));value->st_mode=S_IFCHR|0600;value->st_ino=42;
    value->st_rdev=makedev(getenv("WRONG_DEVICE")?241:240,0);
}
static int fixture_lstat(const char *name,struct stat *value) {
    if (strcmp(name,"/dev/watchdog0")) abort();node(value);return 0;
}
static int fixture_fstat(int fd,struct stat *value) {
    if (fd!=1000) abort();node(value);return 0;
}
static int fixture_open(const char *name,int flags,...) {
    if (!strcmp(name,"/dev/watchdog0")) {
        if (opened || flags!=(O_WRONLY|O_NOFOLLOW|O_CLOEXEC)) abort();
        opened=1;event("open\n");
        FILE *f=fixture_fopen("/sys/class/watchdog/watchdog0/state","w");if (!f) abort();
        fputs("active\n",f);fclose(f);return 1000;
    }
    char p[1024];path(p,sizeof(p),name);va_list ap;va_start(ap,flags);
    mode_t mode=(flags&O_CREAT)?(mode_t)va_arg(ap,int):0;va_end(ap);return open(p,flags,mode);
}
static int fixture_ioctl(int fd,unsigned long request,void *value) {
    if (fd!=1000) abort();
    if (request==WDIOC_GETSUPPORT) {
        event("get-support\n");struct watchdog_info *info=value;memset(info,0,sizeof(*info));
        strcpy((char*)info->identity,getenv("BAD_SUPPORT")?"other":"sunxi-wdt");return 0;
    }
    if (request==WDIOC_GETTIMEOUT) { event("get-timeout\n");*(int*)value=getenv("BAD_TIMEOUT")?15:16;return 0; }
    abort(); // No setters, keepalive calls, or other hardware operations are allowed.
}
static int fixture_unlink(const char *name) { char p[1024];path(p,sizeof(p),name);return unlink(p); }
static ssize_t fixture_write(int fd,const void *data,size_t length) { if (fd==1000) abort();return write(fd,data,length); }
static int fixture_close(int fd) { if (fd==1000) abort();return close(fd); }
static int fixture_pause(void) { if (!opened) abort();event("held-open\n");_exit(0); }
#define fopen fixture_fopen
#define stat(...) fixture_stat(__VA_ARGS__)
#define lstat fixture_lstat
#define fstat fixture_fstat
#define open fixture_open
#define ioctl fixture_ioctl
#define unlink fixture_unlink
#define write fixture_write
#define close fixture_close
#define pause fixture_pause
#define main expiry_main
#include "../../runtime/diagnostic/watchdog-expiry.c"
#undef main
int main(void) { fixture=getenv("FIXTURE");if (!fixture) return 2;return expiry_main(); }
