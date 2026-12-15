// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
// Source: https://github.com/carmanspb/k2-unlocked-platform
/* Animate the build-selected boot frame before the main splash service starts.
 * Pixel layout and rotation match Platform Services k2-bootsplash/framebuffer.go.
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define WIDTH 800U
#define HEIGHT 480U
#define FRAME_BYTES (WIDTH * HEIGHT * 3U)
#define BAR_X 97U
#define BAR_Y 384U
#define BAR_WIDTH 605U
#define BAR_HEIGHT 9U
#define BAR_FRAMES 80U
#define BAR_FRAME_BYTES (BAR_WIDTH * BAR_HEIGHT * 3U)

static volatile sig_atomic_t running = 1;

static void stop_animation(int signal_number) {
    (void)signal_number;
    running = 0;
}

static const uint8_t *map_asset(const char *path, size_t size) {
    int file = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (file < 0) return MAP_FAILED;
    struct stat st;
    if (fstat(file, &st) || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
        st.st_size != (off_t)size) {
        close(file);
        errno = EINVAL;
        return MAP_FAILED;
    }
    const uint8_t *data = mmap(NULL, size, PROT_READ, MAP_PRIVATE, file, 0);
    close(file);
    return data;
}

static int display_format(const struct fb_var_screeninfo *var, const struct fb_fix_screeninfo *fix) {
    int landscape = var->xres == WIDTH && var->yres == HEIGHT;
    int portrait = var->xres == HEIGHT && var->yres == WIDTH;
    int bgr = var->red.offset == 16 && var->green.offset == 8 && var->blue.offset == 0;
    int rgb_order = var->red.offset == 0 && var->green.offset == 8 && var->blue.offset == 16;
    return (landscape || portrait) && var->bits_per_pixel == 32 &&
           var->red.length == 8 && var->green.length == 8 && var->blue.length == 8 &&
           var->transp.length == 0 && (bgr || rgb_order) &&
           var->xoffset <= 4096 && var->yoffset <= 1600 &&
           var->xoffset + var->xres <= var->xres_virtual &&
           var->yoffset + var->yres <= var->yres_virtual &&
           fix->line_length >= (var->xoffset + var->xres) * 4U && fix->line_length <= 16384;
}

static void draw_frame(uint8_t *screen, const uint8_t *rgb,
                       const struct fb_var_screeninfo *var, const struct fb_fix_screeninfo *fix) {
    int landscape = var->xres == WIDTH;
    int bgr = var->red.offset == 16;
    for (unsigned y = 0; y < var->yres; ++y) {
        for (unsigned x = 0; x < var->xres; ++x) {
            unsigned sx = landscape ? x : y;
            unsigned sy = landscape ? y : HEIGHT - 1U - x;
            const uint8_t *source = rgb + (sy * WIDTH + sx) * 3U;
            uint8_t *target = screen + (size_t)(var->yoffset + y) * fix->line_length +
                              (size_t)(var->xoffset + x) * 4U;
            target[0] = bgr ? source[2] : source[0];
            target[1] = source[1];
            target[2] = bgr ? source[0] : source[2];
            target[3] = 0;
        }
    }
}

static void draw_bar(uint8_t *screen, const uint8_t *frames, unsigned index,
                     const struct fb_var_screeninfo *var, const struct fb_fix_screeninfo *fix) {
    int landscape = var->xres == WIDTH;
    int bgr = var->red.offset == 16;
    const uint8_t *bar = frames + index * BAR_FRAME_BYTES;
    for (unsigned row = 0; row < BAR_HEIGHT; ++row) {
        for (unsigned column = 0; column < BAR_WIDTH; ++column) {
            unsigned sx = BAR_X + column, sy = BAR_Y + row;
            unsigned x = landscape ? sx : HEIGHT - 1U - sy;
            unsigned y = landscape ? sy : sx;
            const uint8_t *source = bar + (row * BAR_WIDTH + column) * 3U;
            uint8_t *target = screen + (size_t)(var->yoffset + y) * fix->line_length +
                              (size_t)(var->xoffset + x) * 4U;
            target[0] = bgr ? source[2] : source[0];
            target[1] = source[1];
            target[2] = bgr ? source[0] : source[2];
            target[3] = 0;
        }
    }
}

static int paint(void) {
    const uint8_t *rgb = map_asset("/usr/share/k2-unlocked/early-splash.rgb", FRAME_BYTES);
    if (rgb == MAP_FAILED) return -1;
    const uint8_t *bars = map_asset("/usr/share/k2-unlocked/early-splash-bar.rgb",
                                    BAR_FRAMES * BAR_FRAME_BYTES);
    if (bars == MAP_FAILED) {
        munmap((void *)rgb, FRAME_BYTES);
        return -1;
    }

    int fb = -1;
    uint8_t *screen = MAP_FAILED;
    size_t span = 0;
    int result = -1;
    for (int attempt = 0; attempt < 20; ++attempt) {
        fb = open("/dev/fb0", O_RDWR | O_CLOEXEC | O_NOFOLLOW);
        if (fb >= 0 || errno != ENOENT) break;
        struct timespec delay = {.tv_sec = 0, .tv_nsec = 50000000};
        nanosleep(&delay, NULL);
    }
    if (fb < 0) goto failure;
    if (flock(fb, LOCK_EX | LOCK_NB)) goto failure;

    struct fb_var_screeninfo var;
    struct fb_fix_screeninfo fix;
    if (ioctl(fb, FBIOGET_VSCREENINFO, &var) || ioctl(fb, FBIOGET_FSCREENINFO, &fix)) goto failure;
    if (!display_format(&var, &fix)) {
        errno = EINVAL;
        goto failure;
    }
    span = (size_t)(var.yoffset + var.yres - 1) * fix.line_length +
           (size_t)(var.xoffset + var.xres) * 4U;
    if (span > fix.smem_len) {
        errno = EINVAL;
        goto failure;
    }
    screen = mmap(NULL, span, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (screen == MAP_FAILED) goto failure;
    draw_frame(screen, rgb, &var, &fix);
    struct sigaction action = {.sa_handler = stop_animation};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) || sigaction(SIGINT, &action, NULL)) goto failure;
    unsigned index = 1;
    while (running) {
        struct timespec delay = {.tv_sec = 0, .tv_nsec = 50000000};
        nanosleep(&delay, NULL);
        if (!running) break;
        draw_bar(screen, bars, index, &var, &fix);
        index = (index + 1U) % BAR_FRAMES;
    }
    result = 0;

failure:
    int saved_errno = errno;
    if (screen != MAP_FAILED) munmap(screen, span);
    if (fb >= 0) close(fb);
    munmap((void *)bars, BAR_FRAMES * BAR_FRAME_BYTES);
    munmap((void *)rgb, FRAME_BYTES);
    errno = saved_errno;
    return result;
}

int main(void) {
    if (paint() == 0) return 0;
    fprintf(stderr, "k2-early-splash: %s\n", strerror(errno));
    return 1;
}
