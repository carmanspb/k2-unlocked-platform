// A single-purpose ARM initramfs. Capture from the only attached camera.
#include <fcntl.h>
#include <linux/videodev2.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <unistd.h>

#define REQUIRE(expr) do { if (!(expr)) { perror(#expr); for (;;) pause(); } } while (0)

static void configure(int fd, int hd720)
{
    struct v4l2_format fmt = { .type = V4L2_BUF_TYPE_VIDEO_CAPTURE };
    struct v4l2_streamparm param = { .type = fmt.type };
    struct v4l2_pix_format *pix = &fmt.fmt.pix;
    struct v4l2_fract *rate = &param.parm.capture.timeperframe;

    pix->width = hd720 ? 1280 : 1920;
    pix->height = hd720 ? 720 : 1080;
    pix->pixelformat = V4L2_PIX_FMT_H264;
    REQUIRE(ioctl(fd, VIDIOC_S_FMT, &fmt) == 0);
    REQUIRE(pix->pixelformat == V4L2_PIX_FMT_H264);
    *rate = (struct v4l2_fract){1, 15};
    REQUIRE(ioctl(fd, VIDIOC_S_PARM, &param) == 0);
    printf("H264 %ux%u %u/%u\n", pix->width, pix->height, rate->numerator, rate->denominator);
}

static void stream(int fd)
{
    int type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
    struct v4l2_requestbuffers req = { .type = type, .count = 4, .memory = V4L2_MEMORY_MMAP };
    int errors = 0;

    REQUIRE(ioctl(fd, VIDIOC_REQBUFS, &req) == 0);
    for (unsigned i = 0; i < req.count; ++i) {
        struct v4l2_buffer buf = { .type = type, .memory = req.memory, .index = i };
        REQUIRE(ioctl(fd, VIDIOC_QUERYBUF, &buf) == 0);
        REQUIRE(mmap(NULL, buf.length, PROT_READ | PROT_WRITE,
                     MAP_SHARED, fd, buf.m.offset) != MAP_FAILED);
        REQUIRE(ioctl(fd, VIDIOC_QBUF, &buf) == 0);
    }
    REQUIRE(ioctl(fd, VIDIOC_STREAMON, &type) == 0);
    for (int i = 0; i < 60; ++i) {
        struct v4l2_buffer buf = { .type = type, .memory = req.memory };
        REQUIRE(ioctl(fd, VIDIOC_DQBUF, &buf) == 0);
        if (!buf.bytesused || (buf.flags & V4L2_BUF_FLAG_ERROR)) {
            printf("flag frame=%d bytes=%u flags=%x\n", i, buf.bytesused, buf.flags);
            ++errors;
        }
        REQUIRE(ioctl(fd, VIDIOC_QBUF, &buf) == 0);
    }
    REQUIRE(ioctl(fd, VIDIOC_STREAMOFF, &type) == 0);
    close(fd);
    printf("PROBE frames=60 errors=%d\n", errors);
}

int main(void)
{
    int fd = -1;
    REQUIRE(mount("devtmpfs", "/dev", "devtmpfs", 0, NULL) == 0);
    int console = open("/dev/console", O_RDWR);
    REQUIRE(console >= 0);
    for (int i = 0; i < 3; ++i)
        REQUIRE(dup2(console, i) == i);
    setbuf(stdout, NULL);
    for (int i = 0; i < 100 && fd < 0; ++i) {
        usleep(100000);
        fd = open("/dev/video0", O_RDWR);
    }
    REQUIRE(fd >= 0);
    configure(fd, getenv("K2_CAPTURE_720P") != NULL);
    stream(fd);
    for (;;) pause();
}
