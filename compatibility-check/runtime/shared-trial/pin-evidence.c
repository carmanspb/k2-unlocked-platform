// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
#define _GNU_SOURCE
#define _XOPEN_SOURCE 700
#include <arpa/inet.h>
#include <dirent.h>
#include <ftw.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <linux/fb.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/statfs.h>
#include <sys/statvfs.h>
#include <linux/magic.h>
#include <sched.h>
#include <unistd.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <sys/stat.h>

// Only known hardware properties, never raw device-tree or debugfs dumps.
enum { MAX_PATH = 512, MAX_NODES = 1024 };
static const char *root = "/sys/firmware/devicetree/base";
static const char *debug_root = "/sys/kernel/debug";
static struct { uint32_t id; char path[MAX_PATH]; } refs[MAX_NODES];
static unsigned ref_count, visited, emitted, phase, budget=5700;
static bool pins[26][32], truncated;

static void emit(const char *format, ...) {
    char line[1024];
    va_list args;
    va_start(args, format);
    int n = vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    if (n < 0 || (unsigned)n >= sizeof(line) || emitted + (unsigned)n > budget) {
        truncated = true; return;
    }
    if (truncated) return;
    fputs(line, stdout); emitted += (unsigned)n;
}

static bool safe(const char *s) {
    for (; *s; ++s)
        if (!isalnum((unsigned char)*s) && !strchr("/@,._+-", *s)) return false;
    return true;
}

static size_t attribute(const char *node, const char *name, void *data, size_t cap) {
    char path[MAX_PATH + 64];
    int n = snprintf(path, sizeof(path), "%s/%s", node, name);
    if (n < 0 || (size_t)n >= sizeof(path)) return 0;
    struct stat st;
    if (lstat(path, &st) || !S_ISREG(st.st_mode)) return 0;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    size_t size = fread(data, 1, cap, f);
    bool valid = !ferror(f) && size < cap;
    fclose(f);
    return valid ? size : 0;
}

static uint32_t number(const char *path, const char *name) {
    uint32_t words[2];
    return attribute(path, name, words, sizeof(words)) == 4 ? ntohl(words[0]) : 0;
}

static const char *lookup(uint32_t id) {
    for (unsigned i = 0; i < ref_count; ++i)
        if (id && refs[i].id == id) return refs[i].path;
    return NULL;
}

static bool starts(const char *s, const char *pre) {
    return !strncmp(s, pre, strlen(pre));
}

static bool ends(const char *s, const char *suffix) {
    size_t n = strlen(s), len = strlen(suffix);
    return n >= len && !strcmp(s + n - len, suffix);
}

static bool display_or_touch(const char *node) {
    return starts(node, "panel") || starts(node, "lcd") || starts(node, "backlight") ||
           starts(node, "dsi@") || starts(node, "tcon") || strstr(node, "touchscreen") ||
           strstr(node, "goodix") || starts(node, "ctp") || starts(node, "gt9") ||
           starts(node, "rgb");
}

static bool other_hardware(const char *node) {
    return starts(node, "mmc@") || starts(node, "sdmmc") || starts(node, "sdc") ||
           starts(node, "wlan") || starts(node, "wifi") || starts(node, "wireless") ||
           starts(node, "usb") || starts(node, "ehci") || starts(node, "ohci") ||
           starts(node, "uart") || starts(node, "serial@") || starts(node, "i2c@") ||
           starts(node, "twi") || starts(node, "ethernet@") || starts(node, "pwm@") ||
           starts(node, "regulator") || starts(node, "spi@");
}

static bool gpio_property(const char *key) {
    return !strcmp(key, "gpio") || !strcmp(key, "gpios") || ends(key, "-gpio") ||
           ends(key, "-gpios") || starts(key, "lcd_gpio_") || !strcmp(key, "lcd_bl_en") ||
           !strcmp(key, "ctp_int_port") || !strcmp(key, "ctp_wakeup") ||
           !strcmp(key, "wlan_regon") || !strcmp(key, "wlan_hostwake");
}

static void gpio_cells(const char *node, const char *key, const uint32_t *cells, size_t count) {
    char parent[MAX_PATH], hog[MAX_PATH+16];
    snprintf(hog,sizeof(hog),"%s/gpio-hog",node);
    struct stat st;
    bool implicit=!strcmp(key,"gpios") && !lstat(hog,&st) && S_ISREG(st.st_mode);
    if (implicit) {
        strcpy(parent,node); char *slash=strrchr(parent,'/');
        if (!slash) return;
        *slash=0;
    }
    size_t width=implicit?3:4, offset=implicit?0:1;
    for (size_t i = 0; i < count;) {
        const char *controller = implicit?parent:lookup(ntohl(cells[i]));
        if (!controller || number(controller, "#gpio-cells") != 3 || i + width > count) {
            emit("dt-pin-unresolved %s %s\n", node + strlen(root), key); return;
        }
        uint32_t bank = ntohl(cells[i+offset]), pin = ntohl(cells[i+offset+1]), flags = ntohl(cells[i+offset+2]);
        if (bank >= 26 || pin >= 32) {
            emit("dt-pin-unresolved %s %s\n", node + strlen(root), key); return;
        }
        pins[bank][pin] = true;
        emit("dt-gpio %s %s=P%c%u flags=0x%x controller=%s\n",
             node + strlen(root), key, 'A'+(int)bank, pin, flags, strrchr(controller,'/')+1);
        i += width;
    }
}

static void remember_pin(const char *s) {
    unsigned pin;
    char extra;
    if (s[0]=='P' && s[1]>='A' && s[1]<='Z' &&
        sscanf(s+2, "%u%c", &pin, &extra)==1 && pin<32)
        pins[s[1]-'A'][pin]=true;
}

static void group(const char *node, const char *key, const char *target) {
    char values[256], function[64];
    size_t n = attribute(target, "pins", values, sizeof(values));
    if (!n) n = attribute(target, "allwinner,pins", values, sizeof(values));
    size_t f = attribute(target, "function", function, sizeof(function));
    if (!f) f = attribute(target, "allwinner,function", function, sizeof(function));
    if (!n || values[n-1] || !f || function[f-1] || !safe(function)) return;
    char list[256]={0};
    size_t used=0;
    for (size_t i=0; i<n; i+=strlen(values+i)+1) {
        const char *pin=values+i;
        if (!safe(pin) || !*pin) continue;
        size_t len=strlen(pin);
        if (used+len+1>=sizeof(list)) break;
        remember_pin(pin);
        if (used) list[used++]=',';
        memcpy(list+used,pin,len);used+=len;
    }
    if (used) emit("dt-mux %s %s=%s function=%s\n",node+strlen(root),key,list,function);
}

static void irq_cells(const char *node, const char *key, const uint32_t *words, size_t count) {
    char values[128]={0};
    size_t used=0;
    for (size_t i=0;i<count && used+12<sizeof(values);++i) {
        int n=snprintf(values+used,sizeof(values)-used," 0x%x",ntohl(words[i]));
        if (n<0 || (size_t)n>=sizeof(values)-used) break;
        used+=(size_t)n;
    }
    emit("dt-irq %s %s parent=0x%x%s\n",node+strlen(root),key,number(node,"interrupt-parent"),values);
}

static void dt_timing(const char *node) {
    const char *const keys[]={
        "lcd_if","lcd_hv_if","lcd_cpu_if","lcd_x","lcd_y","lcd_dclk_freq",
        "lcd_hbp","lcd_ht","lcd_hspw","lcd_vbp","lcd_vt","lcd_vspw",
        "lcd_frm","lcd_io_phase","lcd_hv_clk_phase","lcd_hv_sync_polarity",
        "lcd_pwm_used","lcd_pwm_ch","lcd_pwm_freq","lcd_pwm_pol",
        "lcd_dsi_if","lcd_dsi_lane","lcd_dsi_format","lcd_dsi_te",
        "lcd_rb_swap","lcd_rgb_order","lcd_lvds_if","data-mapping","bus-width",
        "clock-frequency","hactive","vactive","hfront-porch","hback-porch","hsync-len",
        "vfront-porch","vback-porch","vsync-len","hsync-active","vsync-active",
        "de-active","pixelclk-active","syncclk-active",NULL
    };
    char values[768]={0};
    size_t used=0;
    for (unsigned i=0;keys[i];++i) {
        uint32_t words[4];
        size_t n=attribute(node,keys[i],words,sizeof(words));
        if (n!=4 && n!=12) continue;
        int written=n==4?snprintf(values+used,sizeof(values)-used," %s=%u",keys[i],ntohl(words[0])):
            snprintf(values+used,sizeof(values)-used," %s=%u,%u,%u",keys[i],ntohl(words[0]),ntohl(words[1]),ntohl(words[2]));
        if (written<0 || (size_t)written>=sizeof(values)-used) break;
        used+=(size_t)written;
    }
    if (used) emit("dt-timing %s%s\n",node+strlen(root),values);
    char name[96];
    size_t n=attribute(node,"lcd_driver_name",name,sizeof(name));
    if (n && !name[n-1] && safe(name)) emit("dt-panel-default %s %s\n",node+strlen(root),name);
    n=attribute(node,"data-mapping",name,sizeof(name));
    if (n && !name[n-1] && safe(name)) emit("dt-data-mapping %s %s\n",node+strlen(root),name);
}

static void framebuffer_timing(void) {
#ifndef K2_PIN_TEST
    int fd=open("/dev/fb0",O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    struct fb_var_screeninfo v={0};
    if (fd<0 || ioctl(fd,FBIOGET_VSCREENINFO,&v)) puts("fb-timing=unavailable");
    else emit("fb-timing width=%u height=%u pixclock_ps=%u hfront=%u hback=%u hsync=%u vfront=%u vback=%u vsync=%u sync_flags=0x%x vmode=0x%x\n",
              v.xres,v.yres,v.pixclock,v.right_margin,v.left_margin,v.hsync_len,
              v.lower_margin,v.upper_margin,v.vsync_len,v.sync,v.vmode);
    if (fd>=0) close(fd);
#endif
}

static void inspect_node(const char *node) {
    DIR *dir = opendir(node);
    if (!dir) return;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        const char *name=entry->d_name;
        bool mux=starts(name,"pinctrl-") && isdigit((unsigned char)name[8]);
        bool irq=!strcmp(name,"interrupts") || !strcmp(name,"interrupts-extended");
        bool gpio=gpio_property(name);
        if ((!mux && !irq && !gpio) || !safe(name)) continue;
        uint32_t cells[65];
        size_t bytes=attribute(node,name,cells,sizeof(cells));
        if (!bytes || bytes%4) continue;
        size_t count=bytes/4;
        if (gpio) gpio_cells(node,name,cells,count);
        else if (irq) irq_cells(node,name,cells,count);
        else for (size_t i=0;i<count;++i) {
            const char *target=lookup(ntohl(cells[i]));
            if (target) group(node,name,target);
            else emit("dt-pin-unresolved %s %s\n",node+strlen(root),name);
        }
    }
    closedir(dir);
}

static int visit(const char *path, const struct stat *st, int type, struct FTW *info) {
    (void)st;
    if (++visited>12000) return 1;
    if (type!=FTW_D || strlen(path)>=MAX_PATH || info->level>12 || !safe(path)) return 0;
    if (phase==0) {
        uint32_t id=number(path,"phandle");
        if (!id) id=number(path,"linux,phandle");
        if (id && ref_count<MAX_NODES) {
            refs[ref_count].id=id; strcpy(refs[ref_count++].path,path);
        }
    } else {
        const char *name=path+info->base;
        if (phase==1 && (display_or_touch(name) || strstr(path,"/display-timings/") ||
                         !strcmp(name,"panel-timing"))) {
            dt_timing(path); inspect_node(path);
        } else if (phase==2 && !display_or_touch(name) && other_hardware(name)) inspect_node(path);
    }
    return 0;
}

static bool pin_in_line(const char *line) {
    for (const char *p=line; (p=strchr(p,'P')); ++p) {
        if (p[1]<'A'||p[1]>'Z'||!isdigit((unsigned char)p[2])) continue;
        char *end;
        unsigned long pin=strtoul(p+2,&end,10);
        if (pin<32 && !isalnum((unsigned char)*end) && pins[p[1]-'A'][pin]) return true;
    }
    return false;
}

static unsigned inspect_live(const char *path) {
    FILE *f=fopen(path,"r");
    if (!f) return 0;
    char line[512];
    while (fgets(line,sizeof(line),f)) {
        if (!strchr(line,'\n') || !pin_in_line(line)) continue;
        bool valid=true;
        for (char *p=line; *p; ++p) if (*p!='\n' && !isprint((unsigned char)*p)) valid=false;
        if (valid) emit("live-pin %s",line);
    }
    fclose(f);
    return 1;
}

static unsigned live_gpio(void) {
    unsigned matched=0;
    for (unsigned i=0;i<8;++i) {
        char path[32];
        snprintf(path,sizeof(path),"/dev/gpiochip%u",i);
        int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
        if (fd<0) continue;
        struct gpiochip_info chip={0};
        if (!ioctl(fd,GPIO_GET_CHIPINFO_IOCTL,&chip) && chip.lines<=512) {
            for (unsigned line=0;line<chip.lines;++line) {
                struct gpioline_info info={.line_offset=line};
                if (ioctl(fd,GPIO_GET_LINEINFO_IOCTL,&info)) continue;
                info.name[sizeof(info.name)-1]=0;
                info.consumer[sizeof(info.consumer)-1]=0;
                if (!pin_in_line(info.name)) continue;
                ++matched;
                emit("live-gpio pin=%s flags=0x%x owner=%s\n",
                     safe(info.name)?info.name:"unknown",info.flags,
                     safe(info.consumer)&&*info.consumer?info.consumer:"unavailable");
            }
        }
        close(fd);
    }
    return matched;
}

static void drm_modes(void) {
    char path[MAX_PATH+64];
    snprintf(path,sizeof(path),"%s/dri",debug_root);
    DIR *dir=opendir(path);
    if (!dir) {puts("drm-mode=unavailable");return;}
    struct dirent *entry;
    unsigned found=0;
    while ((entry=readdir(dir))) {
        if (!*entry->d_name || strspn(entry->d_name,"0123456789")!=strlen(entry->d_name)) continue;
        snprintf(path,sizeof(path),"%s/dri/%s/state",debug_root,entry->d_name);
        FILE *f=fopen(path,"r");
        if (!f) continue;
        char line[256];
        while (fgets(line,sizeof(line),f)) {
            const char *mode=line+strspn(line," \t");
            if (!starts(mode,"mode: \"") || !strchr(mode,'\n')) continue;
            if (strspn(mode,"mode: \"x0123456789abcdefABCDEF., \t\n")==strlen(mode)) {
                emit("drm-%s",mode);++found;
            }
        }
        fclose(f);
    }
    closedir(dir);
    if (!found) puts("drm-mode=unavailable");
}

static void live(bool other) {
    char path[MAX_PATH+64];
    snprintf(path,sizeof(path),"%s/pinctrl",debug_root);
    DIR *dir=opendir(path);
    unsigned files=0;
    if (dir) {
        struct dirent *entry;
        while ((entry=readdir(dir))) {
            if (entry->d_name[0]=='.' || !safe(entry->d_name)) continue;
            snprintf(path,sizeof(path),"%s/pinctrl/%s/pinmux-pins",debug_root,entry->d_name);
            files+=inspect_live(path);
        }
        closedir(dir);
    }
    snprintf(path,sizeof(path),"%s/gpio",debug_root);
    files+=inspect_live(path);
    printf("live-pinctrl%s=%s\n",other?"-other":"",files?"available":"unavailable");
#ifndef K2_PIN_TEST
    printf("live-gpio-lines%s=%u\n",other?"-other":"",live_gpio());
#else
    (void)live_gpio;
    printf("live-gpio-lines%s=fixture-not-probed\n",other?"-other":"");
#endif
}

static bool private_debugfs(void) {
    struct statfs fs;
    struct statvfs vfs;
    if (!statfs(debug_root,&fs) && fs.f_type==DEBUGFS_MAGIC) {
        puts("live-pinctrl-source=existing");return false;
    }
    // The trial helper alone owns a new mount namespace. Even a timeout or
    // SIGKILL cannot leave a new debugfs mount in the diagnostic environment.
    if (unshare(CLONE_NEWNS) || mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL)) {
        puts("live-pinctrl-source=private-namespace-unavailable");return false;
    }
    if (mount("debugfs",debug_root,"debugfs",MS_RDONLY|MS_NOSUID|MS_NODEV|MS_NOEXEC,NULL)) {
        puts("live-pinctrl-source=read-only-mount-unavailable");return false;
    }
    if (statfs(debug_root,&fs) || fs.f_type!=DEBUGFS_MAGIC ||
        statvfs(debug_root,&vfs) || !(vfs.f_flag&ST_RDONLY)) {
        umount2(debug_root,MNT_DETACH);
        puts("live-pinctrl-source=read-only-mount-unverified");return false;
    }
    puts("live-pinctrl-source=private-read-only-debugfs");return true;
}

int main(int argc,char **argv) {
#ifdef K2_PIN_TEST
    if (argc==3) {root=argv[1];debug_root=argv[2];}
    bool mounted=false; (void)private_debugfs;
#else
    bool trial=argc==2 && !strcmp(argv[1],"--trial");
    if (trial) budget=11000;
    bool mounted=trial && private_debugfs();
#endif
    puts("pin-evidence=begin");
    framebuffer_timing();
    for (phase=0;phase<3;++phase) {
        visited=0;
        if (nftw(root,visit,8,FTW_PHYS)) {puts("dt-pin-collection=unavailable-or-incomplete");break;}
        if (phase==1) {drm_modes();live(false);}
        if (phase==1) memset(pins,0,sizeof(pins));
        if (phase==2 && !truncated) {puts("other-live-pins=begin");live(true);puts("other-live-pins=end");}
    }
    if (phase<2) puts("live-pinctrl=unavailable");
    if (mounted) {
        if (umount(debug_root)) {umount2(debug_root,MNT_DETACH);puts("live-pinctrl-unmount=detached");}
        else puts("live-pinctrl-unmount=completed");
    }
    printf("pin-evidence=%s\n",truncated?"truncated":"complete");
    return 0;
}
