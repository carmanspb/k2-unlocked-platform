// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
// Isolated display/input/UVC checks: no printer applications or controller ports.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/uinput.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>
#include "screen-ui.h"

static int save_camera_frames;
static int chamber_index = -1;
static int screen_interactive;
static int screen_clockwise=1;

static int screen_lock_at(const char *path,int wait) {
    int fd=open(path,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=geteuid() ||
       flock(fd,LOCK_EX|(wait?0:LOCK_NB))) {close(fd);return -1;}
    /* Held until process exit so asynchronous status updates cannot repaint targets. */
    return fd;
}

static int save_frame_at(const char *directory_path, unsigned video, const void *data, size_t length) {
    struct stat directory;
    if (video>=16 || !length || length>8*1024*1024 ||
        lstat(directory_path,&directory) || !S_ISDIR(directory.st_mode) ||
        directory.st_uid!=geteuid() || (directory.st_mode&0777)!=0700) return -1;
    int dir=open(directory_path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (dir<0) return -1;
    struct stat opened;
    if (fstat(dir,&opened) || opened.st_dev!=directory.st_dev || opened.st_ino!=directory.st_ino) {
        close(dir); return -1;
    }
    char name[64]; snprintf(name,sizeof(name),"camera-video%u.frame",video);
    int fd=openat(dir,name,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (fd<0) { close(dir); return -1; }
    size_t offset=0;
    while (offset<length) {
        ssize_t count=write(fd,(const char*)data+offset,length-offset);
        if (count<0 && errno==EINTR) continue;
        if (count<=0) break;
        offset+=(size_t)count;
    }
    int okay=offset==length;
    if (close(fd)) okay=0;
    if (!okay) unlinkat(dir,name,0);
    close(dir); return okay?0:-1;
}

static int save_valid_frame_at(const char *directory, unsigned video, const void *data,
                               size_t length, unsigned flags, int *saved) {
    if(*saved || (flags&V4L2_BUF_FLAG_ERROR))return 0;
    if(save_frame_at(directory,video,data,length))return -1;
    *saved=1;return 1;
}

static int device(const char *path, int flags) {
    struct stat before, after;
    unsigned number; char extra;
    dev_t expected;
    if (!strcmp(path, "/dev/fb0")) expected=makedev(29,0);
    else if (!strcmp(path, "/dev/uinput")) expected=makedev(10,223);
    else if (sscanf(path,"/dev/input/event%u%c",&number,&extra)==1 && number<64)
        expected=makedev(13,64+number);
    else if (sscanf(path,"/dev/video%u%c",&number,&extra)==1 && number<16)
        expected=makedev(81,number);
    else return -1;
    if (lstat(path,&before) || !S_ISCHR(before.st_mode) || before.st_rdev!=expected) return -1;
    int fd = open(path, flags | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd >= 0 && (fstat(fd,&after) || !S_ISCHR(after.st_mode) || after.st_rdev!=expected)) {
        close(fd); return -1;
    }
    return fd;
}
static int query(int fd, unsigned long command, void *data) {
    int result;
    do { result = ioctl(fd, command, data); } while (result < 0 && errno == EINTR);
    return result;
}
static void touch(void) {
    int found = 0;
    for (unsigned n = 0; n < 32; n++) {
        char path[64], name[128] = {0};
        snprintf(path, sizeof(path), "/dev/input/event%u", n);
        int fd = device(path, O_RDONLY);
        if (fd < 0) continue;
        if (query(fd, EVIOCGNAME(sizeof(name)-1), name) >= 0 &&
            (strstr(name, "Goodix") || strstr(name, "gt9"))) {
            struct input_absinfo x, y;
            if (!query(fd, EVIOCGABS(ABS_MT_POSITION_X), &x) &&
                !query(fd, EVIOCGABS(ABS_MT_POSITION_Y), &y) &&
                x.minimum == 0 && y.minimum == 0 && x.maximum > 0 && y.maximum > 0) {
                printf("physical-touch-capabilities-read %d %d\n", x.maximum, y.maximum);
                found = 1;
            }
        }
        close(fd);
    }
    if (!found) puts("physical-touch-capabilities-unavailable");
    puts("physical-touch-stimulation-not-tested");
}
static int axis(int fd, unsigned short code, int maximum) {
    struct uinput_abs_setup setup = {.code = code, .absinfo = {.maximum = maximum}};
    return query(fd, UI_ABS_SETUP, &setup);
}
static int virtual_event(void) {
    for (unsigned n = 0; n < 64; n++) {
        char path[64], name[128] = {0};
        snprintf(path, sizeof(path), "/dev/input/event%u", n);
        int fd = device(path, O_RDONLY);
        if (fd < 0) continue;
        if (query(fd, EVIOCGNAME(sizeof(name)-1), name) >= 0 &&
            !strcmp(name, "K2 diagnostic virtual touch")) return fd;
        close(fd);
    }
    return -1;
}
static int event(int fd, unsigned short type, unsigned short code, int value) {
    struct input_event e = {.type=type, .code=code, .value=value};
    return write(fd, &e, sizeof(e)) == sizeof(e) ? 0 : -1;
}
/* Native beepers are model-specific platform devices, not generic sound
 * capable input devices. Never drive an unqualified GPIO or PWM directly. */
static const char *beeper_driver(const char *model) {
    if (!model) return NULL;
    if (!strcmp(model,"k2-plus")) return "pwm-beeper";
    if (!strcmp(model,"k2-pro") || !strcmp(model,"k2")) return "gpio-beeper";
    return NULL;
}
static int beeper_identity(const char *driver, const char *name) {
    return (!strcmp(driver,"pwm-beeper") && !strcmp(name,"pwm-beeper")) ||
           (!strcmp(driver,"gpio-beeper") &&
            (!strcmp(name,"beeper") || !strcmp(name,"gpio-beeper")));
}
static int beeper_device(const char *model,int flags) {
    const char *driver=beeper_driver(model);
    if (!driver) return -1;
    int selected=-1;
    for (unsigned n=0;n<64;n++) {
        char path[128],target[256],name[128]={0};
        snprintf(path,sizeof(path),"/sys/class/input/event%u/device/device/driver",n);
        ssize_t length=readlink(path,target,sizeof(target)-1);
        if (length<=0 || (size_t)length>=sizeof(target)-1) continue;
        target[length]='\0';
        const char *base=strrchr(target,'/');
        if (!base || strcmp(base+1,driver)) continue;
        snprintf(path,sizeof(path),"/dev/input/event%u",n);
        int fd=device(path,flags);
        if (fd<0) continue;
        unsigned long types=0,sounds=0;
        if (query(fd,EVIOCGNAME(sizeof(name)-1),name)<0 || !beeper_identity(driver,name) ||
            query(fd,EVIOCGBIT(0,sizeof(types)),&types)<0 || !(types&(1UL<<EV_SND)) ||
            query(fd,EVIOCGBIT(EV_SND,sizeof(sounds)),&sounds)<0 || !(sounds&(1UL<<SND_BELL))) {
            close(fd);continue;
        }
        if (selected>=0) { close(selected);close(fd);return -1; }
        selected=fd;
    }
    return selected;
}
static void beeper_info(const char *model) {
    int fd=beeper_device(model,O_RDONLY);
    if (fd<0) { puts("physical-beeper-capability=unavailable");return; }
    close(fd);
    printf("physical-beeper-capability=%s\n",beeper_driver(model));
}
/* Close the native device after every short pulse. Both Linux beeper
 * drivers stop output on their final close, including a timeout kill. */
static int beeper_pulse_fd(int fd) {
    int started=event(fd,EV_SND,SND_BELL,1);
    if (!started) {
        struct timespec duration={.tv_nsec=75000000L};
        nanosleep(&duration,NULL);
    }
    int stopped=event(fd,EV_SND,SND_BELL,0);
    return started || stopped ? -1 : 0;
}
static int beeper_pulse(const char *model) {
    int fd=beeper_device(model,O_WRONLY);
    if (fd<0) return -1;
    int result=beeper_pulse_fd(fd);
    int closed=close(fd);
    return result || closed ? -1 : 0;
}
static int inject(void) {
    int fd = device("/dev/uinput", O_WRONLY), receiver = -1, created = 0, result = -1;
    if (fd < 0) return -1;
    if (ioctl(fd, UI_SET_EVBIT, EV_ABS) || ioctl(fd, UI_SET_EVBIT, EV_KEY) ||
        ioctl(fd, UI_SET_KEYBIT, BTN_TOUCH) || ioctl(fd, UI_SET_ABSBIT, ABS_X) ||
        ioctl(fd, UI_SET_ABSBIT, ABS_Y) || axis(fd, ABS_X, 479) || axis(fd, ABS_Y, 799)) goto done;
    struct uinput_setup setup = {.id = {.bustype=BUS_VIRTUAL}};
    strcpy(setup.name, "K2 diagnostic virtual touch");
    if (query(fd, UI_DEV_SETUP, &setup) || ioctl(fd, UI_DEV_CREATE)) goto done;
    created = 1;
    for (unsigned attempt=0; attempt<20; attempt++) {
        receiver=virtual_event();
        if (receiver>=0) break;
        usleep(50000);
    }
    if (receiver<0) goto done;
    const int points[3][2]={{40,40},{240,400},{439,759}};
    for (unsigned n=0; n<3; n++) {
        if (event(fd,EV_ABS,ABS_X,points[n][0]) || event(fd,EV_ABS,ABS_Y,points[n][1]) ||
            event(fd,EV_KEY,BTN_TOUCH,1) || event(fd,EV_SYN,SYN_REPORT,0) ||
            event(fd,EV_KEY,BTN_TOUCH,0) || event(fd,EV_SYN,SYN_REPORT,0)) goto done;
    }
    int x=-1,y=-1,down=0; unsigned seen=0;
    for (unsigned attempts=0; attempts<20 && seen<3; attempts++) {
        struct pollfd poller={.fd=receiver,.events=POLLIN};
        if (poll(&poller,1,100)<=0) continue;
        struct input_event events[32];
        ssize_t bytes=read(receiver,events,sizeof(events));
        if (bytes<=0 || bytes%(ssize_t)sizeof(events[0])) goto done;
        for (unsigned i=0;i<(unsigned)bytes/sizeof(events[0]);i++) {
            struct input_event *e=&events[i];
            if (e->type==EV_ABS && e->code==ABS_X) x=e->value;
            if (e->type==EV_ABS && e->code==ABS_Y) y=e->value;
            if (e->type==EV_KEY && e->code==BTN_TOUCH) down=e->value;
            if (e->type==EV_SYN && e->code==SYN_REPORT && down) {
                if (seen>=3 || x!=points[seen][0] || y!=points[seen][1]) goto done;
                seen++;
            }
        }
    }
    if (seen==3) { puts("virtual-touch-evdev-delivery-passed 3"); result=0; }
 done:
    if (receiver>=0) close(receiver);
    if (created) ioctl(fd,UI_DEV_DESTROY);
    close(fd); return result;
}
static int framebuffer_layout(const struct fb_var_screeninfo *v, const struct fb_fix_screeninfo *f) {
    return v->xres==480 && v->yres==800 && v->bits_per_pixel==32 && v->xoffset==0 &&
        f->line_length>=480*4 && f->line_length<=8192 && v->yoffset<=1600 &&
        (uint64_t)f->line_length*(v->yoffset+v->yres)<=f->smem_len && f->smem_len<=16*1024*1024 &&
        v->red.length==8 && v->green.length==8 && v->blue.length==8 &&
        v->red.offset<=24 && v->green.offset<=24 && v->blue.offset<=24 &&
        abs((int)v->red.offset-(int)v->green.offset)>=8 &&
        abs((int)v->red.offset-(int)v->blue.offset)>=8 &&
        abs((int)v->green.offset-(int)v->blue.offset)>=8;
}
static int stop_cursor_blink(const char *path) {
    int fd=open(path,O_RDWR|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if(fd<0)return -1;
    struct stat st;
    int result=-1;
    if(!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
       write(fd,"0\n",2)==2 && lseek(fd,0,SEEK_SET)==0) {
        char value[4]={0};
        if(read(fd,value,sizeof(value)-1)>0 && !strcmp(value,"0\n"))result=0;
    }
    close(fd);return result;
}
static unsigned char *load_splash_asset(void) {
    const char *path="/usr/share/k2-unlocked/kernel-test/splash.rgb";
    int asset=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    struct stat st;
    if(asset<0)return NULL;
    if(fstat(asset,&st) || !S_ISREG(st.st_mode) || st.st_size!=K2_SPLASH_BYTES || st.st_uid!=0) {
        close(asset);return NULL;
    }
    unsigned char *rgb=malloc(K2_SPLASH_BYTES);
    if(!rgb){close(asset);return NULL;}
    size_t read_bytes=0;
    while(read_bytes<K2_SPLASH_BYTES) {
        ssize_t n=read(asset,rgb+read_bytes,K2_SPLASH_BYTES-read_bytes);
        if(n<0 && errno==EINTR)continue;
        if(n<=0)break;
        read_bytes+=(size_t)n;
    }
    close(asset);
    if(read_bytes!=K2_SPLASH_BYTES){free(rgb);return NULL;}
    return rgb;
}
static int splash(void) {
    unsigned char *rgb=load_splash_asset();
    if(!rgb){puts("splash-error=asset-unavailable");return 1;}
    int fd=-1;
    for(unsigned attempt=0;attempt<6;attempt++) {
        fd=device("/dev/fb0",O_RDWR);if(fd>=0)break;sleep(1);
    }
    if(fd<0){puts("splash-error=framebuffer-open");free(rgb);return 1;}
    struct fb_var_screeninfo v;struct fb_fix_screeninfo f;
    if(query(fd,FBIOGET_VSCREENINFO,&v) || query(fd,FBIOGET_FSCREENINFO,&f)) {
        puts("splash-error=framebuffer-query");close(fd);free(rgb);return 1;
    }
    printf("splash-framebuffer=%ux%u virtual=%ux%u bpp=%u stride=%u offset=%u,%u rgb=%u:%u,%u:%u,%u:%u\n",
           v.xres,v.yres,v.xres_virtual,v.yres_virtual,v.bits_per_pixel,f.line_length,v.xoffset,v.yoffset,
           v.red.offset,v.red.length,v.green.offset,v.green.length,v.blue.offset,v.blue.length);
    if(!framebuffer_layout(&v,&f)) {
        puts("splash-error=framebuffer-layout");close(fd);free(rgb);return 1;
    }
    size_t span=(size_t)f.line_length*v.yres;
    unsigned char *expected=calloc(1,span);
    unsigned char *map=mmap(NULL,f.smem_len,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    if(!expected || map==MAP_FAILED) {
        puts("splash-error=framebuffer-map");
        if(map!=MAP_FAILED)munmap(map,f.smem_len);
        free(expected);free(rgb);close(fd);return 1;
    }
    /* Cancel fbcon's periodic redraw before painting over any existing cursor. */
    puts(stop_cursor_blink("/sys/class/graphics/fbcon/cursor_blink")?
         "framebuffer-console-cursor-control-unavailable":"framebuffer-console-cursor-blink-disabled");
    char stage[40]={0};
    int status=open("/run/private/screen-stage",O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if(status>=0) {
        struct stat info;
        if(!fstat(status,&info) && S_ISREG(info.st_mode) && info.st_uid==0) {
            ssize_t count=read(status,stage,sizeof(stage)-1);
            if(count>0 && stage[count-1]=='\n')stage[count-1]=0;
            else stage[0]=0;
        }
        close(status);
    }
    char *detail=strchr(stage,' ');
    if(detail)*detail++=0;
    ui_splash(expected,&v,&f,rgb,screen_clockwise,stage,detail);
    unsigned char *active=map+(size_t)f.line_length*v.yoffset;
    memcpy(active,expected,span);__sync_synchronize();
    int result=memcmp(active,expected,span)!=0;
    puts(result?"splash-readback-failed":"splash-readback-passed");
    puts("splash-optical-output-requires-operator-confirmation");
    munmap(map,f.smem_len);free(expected);free(rgb);close(fd);return result;
}
static uint32_t pattern_pixel(const struct fb_var_screeninfo *v,unsigned x,unsigned y) {
    unsigned position=screen_interactive?(screen_clockwise?y:799-y):x;
    unsigned split=screen_interactive?267:160;
    return (position<split?255U:0U)<<v->red.offset |
           (position>=split && position<2*split?255U:0U)<<v->green.offset |
           (position>=2*split?255U:0U)<<v->blue.offset;
}
static void framebuffer(void) {
    int fd=device("/dev/fb0",O_RDWR);
    if (fd<0) { puts("framebuffer-unavailable"); return; }
    struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
    if (query(fd,FBIOGET_VSCREENINFO,&v) || query(fd,FBIOGET_FSCREENINFO,&f) || !framebuffer_layout(&v,&f)) {
        puts("framebuffer-mode-unqualified"); close(fd); return;
    }
    unsigned char *map=mmap(NULL,f.smem_len,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    if (map==MAP_FAILED) { puts("framebuffer-map-unavailable"); close(fd); return; }
    size_t span=(size_t)f.line_length*v.yres;
    unsigned char *active=map+(size_t)f.line_length*v.yoffset, *saved=malloc(span);
    if (!saved) { munmap(map,f.smem_len); close(fd); return; }
    memcpy(saved,active,span);
    int okay=1;
    for (unsigned y=0;y<800;y++) for (unsigned x=0;x<480;x++) {
        uint32_t pixel=pattern_pixel(&v,x,y);
        memcpy(active+(size_t)y*f.line_length+x*4,&pixel,4);
    }
    __sync_synchronize();
    for (unsigned y=0;y<800;y++) for (unsigned x=0;x<480;x++) {
        uint32_t pixel, expected=pattern_pixel(&v,x,y);
        memcpy(&pixel,active+(size_t)y*f.line_length+x*4,4);
        if (pixel!=expected) okay=0;
    }
    puts(okay?"framebuffer-pattern-readback-passed":"framebuffer-pattern-readback-failed");
    if(screen_interactive)sleep(4);else usleep(250000);
    memcpy(active,saved,span); __sync_synchronize();
    free(saved); munmap(map,f.smem_len); close(fd);
    puts("LCD-optical-output-not-tested");
}
static double seconds(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);
    return t.tv_sec+t.tv_nsec/1000000000.0;
}
static unsigned capture_width=1920, capture_height=1080;
static unsigned modes(int fd, uint32_t *selected, struct v4l2_fract *interval) {
    unsigned count=0;
    for (unsigned f=0;f<32;f++) {
        struct v4l2_fmtdesc desc={.index=f,.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
        if (query(fd,VIDIOC_ENUM_FMT,&desc)) break;
        printf("uvc-format %08x flags-%08x\n",desc.pixelformat,desc.flags);
        for (unsigned z=0;z<64;z++) {
            struct v4l2_frmsizeenum size={.index=z,.pixel_format=desc.pixelformat};
            if (query(fd,VIDIOC_ENUM_FRAMESIZES,&size)) break;
            if (++count>64) { puts("uvc-mode-enumeration-truncated"); return count; }
            if (size.type!=V4L2_FRMSIZE_TYPE_DISCRETE) {
                printf("uvc-size-range %08x %u %u %u %u step-%u-%u\n",desc.pixelformat,
                    size.stepwise.min_width,size.stepwise.max_width,size.stepwise.min_height,
                    size.stepwise.max_height,size.stepwise.step_width,size.stepwise.step_height);
                continue;
            }
            printf("uvc-size %08x %u %u\n",desc.pixelformat,size.discrete.width,size.discrete.height);
            for (unsigned i=0;i<32;i++) {
                struct v4l2_frmivalenum iv={.index=i,.pixel_format=desc.pixelformat,
                    .width=size.discrete.width,.height=size.discrete.height};
                if (query(fd,VIDIOC_ENUM_FRAMEINTERVALS,&iv)) break;
                if (iv.type!=V4L2_FRMIVAL_TYPE_DISCRETE) {
                    printf("uvc-interval-range %08x %u %u %u/%u %u/%u\n",desc.pixelformat,
                        iv.width,iv.height,iv.stepwise.min.numerator,iv.stepwise.min.denominator,
                        iv.stepwise.max.numerator,iv.stepwise.max.denominator); break;
                }
                printf("uvc-interval %08x %u %u %u/%u\n",desc.pixelformat,
                    iv.width,iv.height,iv.discrete.numerator,iv.discrete.denominator);
                if (iv.width==capture_width && iv.height==capture_height && iv.discrete.numerator && iv.discrete.denominator &&
                    (desc.pixelformat==V4L2_PIX_FMT_MJPEG || desc.pixelformat==V4L2_PIX_FMT_YUYV) &&
                    (!*selected || (desc.pixelformat==V4L2_PIX_FMT_MJPEG && *selected!=V4L2_PIX_FMT_MJPEG))) {
                    *selected=desc.pixelformat; *interval=iv.discrete;
                }
            }
        }
    }
    puts("uvc-mode-enumeration-complete"); return count;
}
static void capture_camera(int fd,int operator,unsigned n,const struct v4l2_format *format) {
    printf("uvc-active-mode %08x %u %u\n",format->fmt.pix.pixelformat,format->fmt.pix.width,format->fmt.pix.height);
    struct v4l2_streamparm actual={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
    if (!query(fd,VIDIOC_G_PARM,&actual)) printf("uvc-active-interval %u/%u\n",
        actual.parm.capture.timeperframe.numerator,actual.parm.capture.timeperframe.denominator);
    struct v4l2_requestbuffers request={.count=2,.type=V4L2_BUF_TYPE_VIDEO_CAPTURE,.memory=V4L2_MEMORY_MMAP};
    void *maps[2]={MAP_FAILED,MAP_FAILED}; size_t sizes[2]={0,0}; int streaming=0;
    unsigned frames=0, errors=0; int frame_saved=0,metadata_reported=0; double begin=seconds();
    if (query(fd,VIDIOC_REQBUFS,&request) || request.count<2) goto finish;
    for (unsigned i=0;i<2;i++) {
        struct v4l2_buffer b={.type=request.type,.memory=request.memory,.index=i};
        if (query(fd,VIDIOC_QUERYBUF,&b) || !b.length || b.length>8*1024*1024) goto finish;
        sizes[i]=b.length; maps[i]=mmap(NULL,b.length,PROT_READ|PROT_WRITE,MAP_SHARED,fd,b.m.offset);
        if (maps[i]==MAP_FAILED || query(fd,VIDIOC_QBUF,&b)) goto finish;
    }
    enum v4l2_buf_type type=V4L2_BUF_TYPE_VIDEO_CAPTURE;
    if (query(fd,VIDIOC_STREAMON,&type)) goto finish;
    streaming=1; begin=seconds();
    while (frames<(operator?30U:1U) && seconds()-begin<(operator?8.0:3.0)) {
        struct pollfd poller={.fd=fd,.events=POLLIN};
        if (poll(&poller,1,500)<=0) continue;
        struct v4l2_buffer b={.type=type,.memory=V4L2_MEMORY_MMAP};
        if (query(fd,VIDIOC_DQBUF,&b)) continue;
        if (b.index>=2 || !b.bytesused || b.bytesused>sizes[b.index]) { errors++; break; }
        if (b.flags&V4L2_BUF_FLAG_ERROR) errors++;
        uint32_t hash=2166136261U; unsigned char *data=maps[b.index];
        for (unsigned i=0;i<b.bytesused;i++) hash=(hash^data[i])*16777619U;
        frames++;
        int saved=save_camera_frames?save_valid_frame_at("/run/private",n,data,b.bytesused,b.flags,&frame_saved):0;
        if (saved==1 || (!save_camera_frames && !metadata_reported && !(b.flags&V4L2_BUF_FLAG_ERROR))) {
            printf("uvc-frame-captured-metadata-only %u %u %u %08x\n",
                format->fmt.pix.width,format->fmt.pix.height,b.bytesused,hash);
            metadata_reported=1;
        }
        if(saved<0)puts("uvc-private-frame-save-failed");
        if(saved==1)printf("uvc-private-frame-saved-video%u\n",n);
        if (query(fd,VIDIOC_QBUF,&b)) { errors++; break; }
    }
    printf("uvc-capture-summary %u frames %u errors %u ms\n",frames,errors,(unsigned)((seconds()-begin)*1000));
    if (operator && frames==30 && !errors && format->fmt.pix.width==1920 && format->fmt.pix.height==1080)
        puts("uvc-1080p-repeated-capture-passed");
    else if (chamber_index>=0 && frames==30 && !errors &&
             format->fmt.pix.width==1280 && format->fmt.pix.height==720)
        puts("uvc-720p-repeated-capture-passed");
    else if (operator) puts("uvc-1080p-repeated-capture-unverified");
 finish:
    if (streaming) { enum v4l2_buf_type type=V4L2_BUF_TYPE_VIDEO_CAPTURE; query(fd,VIDIOC_STREAMOFF,&type); }
    for (unsigned i=0;i<2;i++) if (maps[i]!=MAP_FAILED) munmap(maps[i],sizes[i]);
    request.count=0; query(fd,VIDIOC_REQBUFS,&request);
}
#ifdef K2_SPLASH_ONLY
/* Query only already-enumerated UVC nodes; do not power or stream them. */
static void camera_info(void) {
    unsigned found=0;
    for(unsigned n=0;n<16;n++) {
        char path[64];snprintf(path,sizeof(path),"/dev/video%u",n);
        int fd=device(path,O_RDONLY);
        if(fd<0)continue;
        struct v4l2_capability cap={0};
        if(query(fd,VIDIOC_QUERYCAP,&cap) || strcmp((char*)cap.driver,"uvcvideo")) {close(fd);continue;}
        uint32_t caps=(cap.capabilities&V4L2_CAP_DEVICE_CAPS)?cap.device_caps:cap.capabilities;
        if(!(caps&V4L2_CAP_VIDEO_CAPTURE) || !(caps&V4L2_CAP_STREAMING)) {close(fd);continue;}
        found++;
        struct v4l2_format fmt={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
        if(!query(fd,VIDIOC_G_FMT,&fmt))
            printf("uvc-capability video%u format=%08x width=%u height=%u\n",n,fmt.fmt.pix.pixelformat,
                   fmt.fmt.pix.width,fmt.fmt.pix.height);
        else printf("uvc-capability video%u format-unavailable\n",n);
        close(fd);
    }
    if(!found)puts("uvc-capability no-capture-node");
}

#endif
static void camera(int operator) {
    unsigned found=0;
    for (unsigned n=0;n<16;n++) {
        if (chamber_index >= 0 && n != (unsigned)chamber_index) continue;
        char path[64]; snprintf(path,sizeof(path),"/dev/video%u",n);
        int fd=device(path,O_RDWR);
        if (fd<0) continue;
        struct v4l2_capability cap={0};
        if (query(fd,VIDIOC_QUERYCAP,&cap)) { close(fd); continue; }
        uint32_t caps=(cap.capabilities&V4L2_CAP_DEVICE_CAPS)?cap.device_caps:cap.capabilities;
        if (!(caps&V4L2_CAP_VIDEO_CAPTURE) || !(caps&V4L2_CAP_STREAMING) || strcmp((char*)cap.driver,"uvcvideo")) { close(fd); continue; }
        found++;
        printf("uvc-capture-device-video%u\n",n);
        struct v4l2_format original={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE},format;
        if (query(fd,VIDIOC_G_FMT,&original)) { close(fd); continue; }
        format=original;
        uint32_t selected=0; struct v4l2_fract interval={0};
        if (chamber_index>=0) {
            selected=V4L2_PIX_FMT_H264;
            interval=(struct v4l2_fract){1,15};
        } else modes(fd,&selected,&interval);
        int changed=0;
        if (operator && selected) {
            format.fmt.pix.width=capture_width; format.fmt.pix.height=capture_height; format.fmt.pix.pixelformat=selected;
            format.fmt.pix.field=chamber_index>=0?V4L2_FIELD_NONE:V4L2_FIELD_ANY;
            changed=1;
            if (query(fd,VIDIOC_S_FMT,&format) || format.fmt.pix.width!=capture_width || format.fmt.pix.height!=capture_height ||
                format.fmt.pix.pixelformat!=selected) { puts("uvc-1080p-negotiation-failed"); goto restore; }
            struct v4l2_streamparm parm={.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
            parm.parm.capture.timeperframe=interval;
            if (query(fd,VIDIOC_S_PARM,&parm) ||
                (chamber_index>=0 && (!parm.parm.capture.timeperframe.numerator ||
                 parm.parm.capture.timeperframe.denominator !=
                 15ULL*parm.parm.capture.timeperframe.numerator))) {
                puts("uvc-frame-interval-selection-unavailable");
                if (chamber_index>=0) goto restore;
            }
        } else if (operator) puts("uvc-1080p-discrete-mode-not-advertised");
        capture_camera(fd,operator,n,&format);
 restore:
        if (changed && query(fd,VIDIOC_S_FMT,&original)) puts("uvc-original-format-restore-failed");
        close(fd);
    }
    if (!found) puts("uvc-camera-not-enumerated");
}
static uint32_t color(const struct fb_var_screeninfo *v,unsigned r,unsigned g,unsigned b) {
    return (r<<v->red.offset)|(g<<v->green.offset)|(b<<v->blue.offset);
}
static void target(unsigned char *active, const struct fb_var_screeninfo *v, const struct fb_fix_screeninfo *f,
                   unsigned x, unsigned y,unsigned number) {
    static const unsigned char digits[5][5]={{2,6,2,2,7},{7,1,7,4,7},{7,1,7,1,7},{5,5,7,1,1},{7,4,7,1,7}};
    for (unsigned row=0;row<800;row++) for (unsigned col=0;col<480;col++) {
        int dx=(int)col-(int)x,dy=(int)row-(int)y;
        unsigned radius=dx*dx+dy*dy;
        uint32_t pixel=color(v,8,16,24);
        if ((radius>=700 && radius<=1000) || (abs(dx)<2 && abs(dy)<20) || (abs(dy)<2 && abs(dx)<20))
            pixel=color(v,255,220,0);
        if (row>=20 && row<50 && col>=220 && col<238 &&
            (digits[number-1][(row-20)/6]&(4>>((col-220)/6)))) pixel=color(v,255,255,255);
        memcpy(active+(size_t)row*f->line_length+col*4,&pixel,4);
    }
    __sync_synchronize();
}
struct touch_state {
    int x,y,down,slot,released,dropped;
};
static int wait_touch_target(int input,struct touch_state *state,const int point[2],
                             unsigned n,int trial_seconds,double deadline) {
    int hit=0;
    while(seconds()<deadline) {
        struct pollfd p={.fd=input,.events=POLLIN}; if(poll(&p,1,100)<=0)continue;
        struct input_event events[64];ssize_t bytes=read(input,events,sizeof(events));
        if(bytes<=0 || bytes%(ssize_t)sizeof(events[0]))continue;
        for(unsigned i=0;i<(unsigned)bytes/sizeof(events[0]);i++) {
            struct input_event *e=&events[i];
            if(e->type==EV_SYN && e->code==SYN_DROPPED) {state->dropped=1;continue;}
            if(state->dropped)continue; /* Overflow cannot be turned into a successful tap. */
            if(e->type==EV_ABS && e->code==ABS_MT_SLOT)state->slot=e->value;
            if(e->type==EV_ABS && e->code==ABS_MT_TRACKING_ID && state->slot==0)state->down=e->value>=0;
            if(e->type==EV_ABS && e->code==ABS_MT_POSITION_X && state->slot==0)state->x=e->value;
            if(e->type==EV_ABS && e->code==ABS_MT_POSITION_Y && state->slot==0)state->y=e->value;
            if(e->type==EV_SYN && e->code==SYN_REPORT) {
                if(!state->down) {state->released=1;if(hit)return 1;}
                if(state->down && state->released && state->x>=0 && state->y>=0 && state->x<=479 && state->y<=799) {
                    state->released=0;int dx=state->x-point[0],dy=state->y-point[1];
                    if(!trial_seconds)printf("physical-touch-sample %u %d %d\n",n+1,state->x,state->y);
                    if(abs(dx)<=35 && abs(dy)<=35 && !hit)hit=1;
                }
            }
        }
    }
    return 0;
}
static void physical_targets(int trial_seconds,const char *model) {
    int input=-1,fb=-1; struct input_absinfo ax,ay;
    for (unsigned n=0;n<32;n++) {
        char path[64],name[128]={0}; snprintf(path,sizeof(path),"/dev/input/event%u",n);
        int candidate=device(path,O_RDONLY); if (candidate<0) continue;
        if (query(candidate,EVIOCGNAME(sizeof(name)-1),name)>=0 && (strstr(name,"Goodix")||strstr(name,"gt9")) &&
            !query(candidate,EVIOCGABS(ABS_MT_POSITION_X),&ax) && !query(candidate,EVIOCGABS(ABS_MT_POSITION_Y),&ay) &&
            ax.minimum==0 && ay.minimum==0 && ax.maximum==479 && ay.maximum==799) { input=candidate; break; }
        close(candidate);
    }
    if (input<0) { puts("touch-target-device-unavailable"); return; }
    fb=device("/dev/fb0",O_RDWR); struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
    if (fb<0 || query(fb,FBIOGET_VSCREENINFO,&v) || query(fb,FBIOGET_FSCREENINFO,&f) || !framebuffer_layout(&v,&f)) {
        puts("touch-target-display-unavailable"); if(fb>=0)close(fb); close(input); return;
    }
    unsigned char *map=mmap(NULL,f.smem_len,PROT_READ|PROT_WRITE,MAP_SHARED,fb,0);
    if (map==MAP_FAILED) {close(fb);close(input);return;}
    size_t span=(size_t)f.line_length*v.yres; unsigned char *active=map+(size_t)f.line_length*v.yoffset,*saved=malloc(span);
    if(!saved){munmap(map,f.smem_len);close(fb);close(input);return;}
    memcpy(saved,active,span);
    int points[5][2]={{60,60},{419,60},{240,400},{60,739},{419,739}};
    const unsigned landscape[5][2]={{60,60},{739,60},{400,240},{60,419},{739,419}};
    if(screen_interactive)for(unsigned n=0;n<5;n++) {
        unsigned x=0,y=0;ui_map((int)landscape[n][0],(int)landscape[n][1],screen_clockwise,&x,&y);
        points[n][0]=(int)x;points[n][1]=(int)y;
    }
    unsigned passed=0, cues=0;
    int beeper_available=0;
    if (model) {
        int bell=beeper_device(model,O_RDONLY);
        if (bell>=0) { close(bell);beeper_available=1; }
    }
    struct touch_state state={.x=-1,.y=-1,.released=1};
    double trial_deadline=seconds()+trial_seconds;
    for(unsigned n=0;n<5;n++) {
        if(screen_interactive) {
            ui_target(active,&v,&f,screen_clockwise,landscape[n][0],landscape[n][1],n+1);
            __sync_synchronize();
        } else target(active,&v,&f,points[n][0],points[n][1],n+1);
        printf("touch-target-ready %u %d %d\n",n+1,points[n][0],points[n][1]);
        double deadline=trial_seconds?trial_deadline:seconds()+(screen_interactive?8:35);
        if(wait_touch_target(input,&state,points[n],n,trial_seconds,deadline)) {
            passed++;
            if (beeper_available && !state.dropped && seconds()+0.1<trial_deadline) {
                if (!beeper_pulse(model)) cues++;
                else beeper_available=0;
            }
            continue;
        }
        printf("touch-target-timeout %u\n",n+1);
        if(trial_seconds)break;
    }
    memcpy(active,saved,span);__sync_synchronize();free(saved);munmap(map,f.smem_len);close(fb);close(input);
    printf("physical-touch-targets-result %u/5\n",passed);
    if (model) printf("physical-beeper-cues-result %u/%u\n",cues,passed);
    if(passed==5 && !state.dropped)puts("physical-touch-targets-passed");
    puts("LCD-optical-output-requires-operator-confirmation");
}
int main(int argc,char **argv) {
    if(argc==2 && (!strcmp(argv[1],"--splash") || !strcmp(argv[1],"--splash-ccw"))) {
        setvbuf(stdout,NULL,_IOLBF,0);
        if(screen_lock_at("/run/private/screen-draw.lock",0)<0){puts("splash-error=draw-lock");return 1;}
        screen_clockwise=!strcmp(argv[1],"--splash");return splash();
    }
    if((argc==2 || (argc==3 && beeper_driver(argv[2]))) && !strcmp(argv[1],"--touch-targets")) {
        if(screen_lock_at("/run/private/screen-draw.lock",0)<0)return 1;
        setvbuf(stdout,NULL,_IOLBF,0);screen_interactive=1;
        physical_targets(298,argc==3?argv[2]:NULL);return 0;
    }
    if(argc==3 && !strcmp(argv[1],"--beeper-info") && beeper_driver(argv[2])) {beeper_info(argv[2]);return 0;}
#ifdef K2_SPLASH_ONLY
    if(argc==2 && !strcmp(argv[1],"--camera-info")) {setvbuf(stdout,NULL,_IOLBF,0);camera_info();return 0;}
    if(argc==2 && !strcmp(argv[1],"--touch-info")) {setvbuf(stdout,NULL,_IOLBF,0);touch();return 0;}
    if (argc==4 && !strcmp(argv[1],"--chamber-check")) {
        if (!strcmp(argv[3],"k2-pro") || !strcmp(argv[3],"k2")) {
            capture_width=1280; capture_height=720;
        } else if (strcmp(argv[3],"k2-plus")) return 64;
        char extra;
        if (sscanf(argv[2],"video%d%c",&chamber_index,&extra)!=1 ||
            chamber_index<0 || chamber_index>=16) return 64;
        setvbuf(stdout,NULL,_IOLBF,0);
        camera(1);
        return 0;
    }
    return 64;
#else
    if(argc==2 && (!strcmp(argv[1],"--screen-test") || !strcmp(argv[1],"--screen-test-ccw"))) {
        if(screen_lock_at("/run/private/screen-draw.lock",1)<0)return 1;
        setvbuf(stdout,NULL,_IOLBF,0);screen_interactive=1;
        screen_clockwise=!strcmp(argv[1],"--screen-test");
        if(splash())return 1;
        sleep(3);framebuffer();physical_targets(0,NULL);return 0;
    }
    if (argc==2 && !strcmp(argv[1],"--camera")) {
        setvbuf(stdout,NULL,_IOLBF,0);save_camera_frames=1;camera(1);return 0;
    }
    if (argc==2 && !strcmp(argv[1],"--touch-info")) { touch();return 0; }
    if (argc==2 && !strcmp(argv[1],"--display")) { framebuffer();return 0; }
    int operator=argc==2 && !strcmp(argv[1],"--operator");
    if(argc!=1 && !operator)return 2;
    setvbuf(stdout,NULL,_IOLBF,0);
    puts("peripheral-checks-started");
    touch();
    if (inject()) puts("virtual-touch-evdev-delivery-unavailable");
    framebuffer(); camera(operator);
    if(operator)physical_targets(0,NULL);
    puts("peripheral-checks-complete");
    return 0;
#endif
}
