// A single-purpose ARM initramfs. Capture from the only attached camera.
#include <fcntl.h>
#include <linux/videodev2.h>
#include <stdio.h>
#include <stdint.h>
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
    unsigned frames = 0, clean = 0, errors = 0, startup_errors = 0, sequence_gaps = 0;
    uint32_t expected_sequence = 0;

    REQUIRE(ioctl(fd, VIDIOC_REQBUFS, &req) == 0);
    for (unsigned i = 0; i < req.count; ++i) {
        struct v4l2_buffer buf = { .type = type, .memory = req.memory, .index = i };
        REQUIRE(ioctl(fd, VIDIOC_QUERYBUF, &buf) == 0);
        REQUIRE(mmap(NULL, buf.length, PROT_READ | PROT_WRITE,
                     MAP_SHARED, fd, buf.m.offset) != MAP_FAILED);
        REQUIRE(ioctl(fd, VIDIOC_QBUF, &buf) == 0);
    }
    REQUIRE(ioctl(fd, VIDIOC_STREAMON, &type) == 0);
    /* A known nonempty, flagged sequence-zero buffer may precede capture.
     * Keep this stream open and require another full 60 clean consecutive
     * buffers; do not retry the stream or discard any later fault. */
    while (frames < 60 + startup_errors) {
        struct v4l2_buffer buf = { .type = type, .memory = req.memory };
        REQUIRE(ioctl(fd, VIDIOC_DQBUF, &buf) == 0);
        if (buf.sequence != expected_sequence) {
            printf("gap frame=%u expected=%u actual=%u\n", frames,
                   expected_sequence, buf.sequence);
            ++sequence_gaps;
        }
        expected_sequence = buf.sequence + 1;
        if (!buf.bytesused || (buf.flags & V4L2_BUF_FLAG_ERROR)) {
            printf("flag frame=%u sequence=%u bytes=%u flags=%x\n", frames,
                   buf.sequence, buf.bytesused, buf.flags);
            if (frames == 0 && buf.sequence == 0 && buf.bytesused &&
                (buf.flags & V4L2_BUF_FLAG_ERROR))
                ++startup_errors;
            else
                ++errors;
        } else {
            ++clean;
        }
        ++frames;
        REQUIRE(ioctl(fd, VIDIOC_QBUF, &buf) == 0);
    }
    REQUIRE(ioctl(fd, VIDIOC_STREAMOFF, &type) == 0);
    close(fd);
    printf("PROBE frames=%u clean=%u errors=%u startup_errors=%u sequence_gaps=%u\n",
           frames, clean, errors, startup_errors, sequence_gaps);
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
