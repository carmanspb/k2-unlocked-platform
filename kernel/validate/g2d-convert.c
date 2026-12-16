/* Exercise the dedicated converter with synthetic pixels, without a camera. */
#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

struct plane {
    enum v4l2_buf_type type;
    struct v4l2_format format;
    struct v4l2_buffer buffer;
    unsigned char *memory;
};

static int control(int fd, unsigned long op, void *arg)
{
    int rc;
    do { rc = ioctl(fd, op, arg); } while (rc < 0 && errno == EINTR);
    if (rc < 0) perror("V4L2 operation");
    return rc;
}

static int prepare(int fd, struct plane *p, uint32_t fourcc, int bt601)
{
    struct v4l2_requestbuffers request = {.type=p->type, .memory=V4L2_MEMORY_MMAP, .count=1};
    p->format.type = p->type;
    p->format.fmt.pix.width = getenv("K2_G2D_SCALE") && p->type == V4L2_BUF_TYPE_VIDEO_CAPTURE ? 160 :
        (getenv("K2_G2D_WIDTH") ? strtoul(getenv("K2_G2D_WIDTH"),NULL,10) : 80);
    p->format.fmt.pix.height = getenv("K2_G2D_HEIGHT") ? strtoul(getenv("K2_G2D_HEIGHT"),NULL,10) : 32;
    p->format.fmt.pix.pixelformat = fourcc;
    p->format.fmt.pix.field = V4L2_FIELD_NONE;
    p->format.fmt.pix.priv = V4L2_PIX_FMT_PRIV_MAGIC;
    p->format.fmt.pix.colorspace = bt601 ? V4L2_COLORSPACE_SMPTE170M : V4L2_COLORSPACE_REC709;
    p->format.fmt.pix.ycbcr_enc = bt601 ? V4L2_YCBCR_ENC_601 : V4L2_YCBCR_ENC_709;
    p->format.fmt.pix.quantization = getenv("K2_G2D_FULL") ? V4L2_QUANTIZATION_FULL_RANGE : V4L2_QUANTIZATION_LIM_RANGE;
    if (control(fd, VIDIOC_S_FMT, &p->format) < 0 ||
        p->format.fmt.pix.pixelformat != fourcc ||
        control(fd, VIDIOC_REQBUFS, &request) < 0 || request.count < 1) return -1;
    p->buffer.type = p->type;
    p->buffer.memory = V4L2_MEMORY_MMAP;
    if (control(fd, VIDIOC_QUERYBUF, &p->buffer) < 0) return -1;
    p->memory = mmap(NULL, p->buffer.length, PROT_READ|PROT_WRITE, MAP_SHARED,
                     fd, p->buffer.m.offset);
    return p->memory == MAP_FAILED ? -1 : 0;
}

static int fill_special(struct plane *p)
{
    unsigned stride = p->format.fmt.pix.bytesperline;
    unsigned height = p->format.fmt.pix.height;
    if (p->format.fmt.pix.pixelformat == V4L2_PIX_FMT_RGB24) {
        const unsigned char colors_rgb[5][3] = {{0,0,0},{255,255,255},{255,0,0},
                                                {0,255,0},{0,0,255}};
        for (unsigned y=0; y<height; y++)
            for (unsigned x=0; x<p->format.fmt.pix.width; x++)
                memcpy(p->memory+y*stride+x*3,colors_rgb[x*5/p->format.fmt.pix.width],3);
        return 1;
    }
    if (getenv("K2_G2D_GRAY")) {
        for (unsigned y=0; y<height; y++)
            for (unsigned x=0; x<p->format.fmt.pix.width; x++)
                p->memory[y*stride+x] = getenv("K2_G2D_FULL") ?
                    (getenv("K2_G2D_DARK") ? (unsigned char[]){0,1,8,15,16}[x*5/p->format.fmt.pix.width] : (unsigned char[]){0,64,128,192,255}[x*5/p->format.fmt.pix.width]) :
                    (unsigned char[]){16,71,126,181,235}[x*5/p->format.fmt.pix.width];
        memset(p->memory+stride*height,128,stride*height/2);
        return 1;
    }
    return 0;
}

static void fill_input(struct plane *p, int bt601)
{
    const unsigned char yuv709[5][3] = {{16,128,128},{235,128,128},{63,102,240},
                                       {173,42,26},{32,240,118}};
    const unsigned char yuv601[5][3] = {{16,128,128},{235,128,128},{81,90,240},
                                       {145,54,34},{41,240,110}};
    const unsigned char full709[5][3] = {{0,128,128},{255,128,128},{54,99,255},
                                       {182,30,12},{18,255,116}};
    const unsigned char full601[5][3] = {{0,128,128},{255,128,128},{76,85,255},
                                       {150,44,21},{29,255,107}};
    const unsigned char (*colors)[3] = getenv("K2_G2D_FULL") ?
        (bt601 ? full601 : full709) : (bt601 ? yuv601 : yuv709);
    unsigned stride = p->format.fmt.pix.bytesperline;
    unsigned height = p->format.fmt.pix.height;
    if (fill_special(p)) return;
    memset(p->memory, 0, p->buffer.length);
    for (unsigned y=0; y<height; y++)
        for (unsigned x=0; x<p->format.fmt.pix.width; x++) p->memory[y*stride+x] = colors[x*5/p->format.fmt.pix.width][0];
    for (unsigned y=0; y<height/2; y++) {
        for (unsigned x=0; x<p->format.fmt.pix.width; x+=2) {
            p->memory[stride*height+y*stride+x] = colors[x*5/p->format.fmt.pix.width][1];
            p->memory[stride*height+y*stride+x+1] = colors[x*5/p->format.fmt.pix.width][2];
        }
    }
}

static int validate_rgb(const struct plane *p)
{
    const unsigned char expected[5][3] = {{0,0,0},{255,255,255},{255,0,0},
                                         {0,255,0},{0,0,255}};
    unsigned stride = p->format.fmt.pix.bytesperline;
    int errors = 0;
    if (p->buffer.flags & V4L2_BUF_FLAG_ERROR) return -1;
    for (unsigned tile=0; tile<5; tile++) {
        const unsigned char *pixel = p->memory + (p->format.fmt.pix.height/2)*stride + (p->format.fmt.pix.width*(tile*2+1)/10)*3;
        printf("tile %u: RGB %u %u %u\n",tile,pixel[0],pixel[1],pixel[2]);
        for (unsigned c=0; c<3; c++)
            if (abs((int)pixel[c]-(getenv("K2_G2D_GRAY") ?
                (getenv("K2_G2D_DARK") ? (unsigned char[]){0,1,8,15,16}[tile] : (unsigned char[]){0,64,128,192,255}[tile]) : expected[tile][c])) > 4) errors++;
    }
    return errors ? -1 : 0;
}

static int run_frame(int fd, struct plane *in, struct plane *out)
{
    struct pollfd wait = {.fd=fd, .events=POLLIN};
    int result = -1;
    in->buffer.bytesused = in->format.fmt.pix.sizeimage;
    memset(out->memory, 0xa5, out->buffer.length);
    if (control(fd, VIDIOC_QBUF, &in->buffer) < 0 ||
        control(fd, VIDIOC_QBUF, &out->buffer) < 0 ||
        control(fd, VIDIOC_STREAMON, &in->type) < 0 ||
        control(fd, VIDIOC_STREAMON, &out->type) < 0) goto cleanup;
    if (poll(&wait, 1, 3000) <= 0) {
        fprintf(stderr,"Conversion did not complete within three seconds\n");
        goto cleanup;
    }
    if (control(fd, VIDIOC_DQBUF, &out->buffer) < 0 ||
        control(fd, VIDIOC_DQBUF, &in->buffer) < 0) goto cleanup;
    result = validate_rgb(out);
cleanup:
    ioctl(fd, VIDIOC_STREAMOFF, &in->type);
    ioctl(fd, VIDIOC_STREAMOFF, &out->type);
    return result;
}

int main(int argc, char **argv)
{
    struct v4l2_capability caps = {0};
    struct plane in = {.type=V4L2_BUF_TYPE_VIDEO_OUTPUT};
    struct plane out = {.type=V4L2_BUF_TYPE_VIDEO_CAPTURE};
    int fd, rc = 1, bt601 = argc > 2 && !strcmp(argv[2], "601");
    int rgb = argc > 2 && !strcmp(argv[2], "rgb");
    if (argc < 2 || argc > 3) {
        fprintf(stderr,"Usage: %s /dev/videoN [601|709|rgb]\n",argv[0]);
        return 2;
    }
    fd = open(argv[1], O_RDWR|O_NONBLOCK);
    if (fd < 0) { perror("Open converter"); return 1; }
    if (control(fd, VIDIOC_QUERYCAP, &caps) < 0 || strcmp((char *)caps.driver,"k2-g2d")) {
        fprintf(stderr,"Refusing a device other than k2-g2d\n"); goto cleanup;
    }
    if (prepare(fd,&in,rgb ? V4L2_PIX_FMT_RGB24 : V4L2_PIX_FMT_NV12,bt601) < 0 ||
        prepare(fd,&out,V4L2_PIX_FMT_RGB24,bt601) < 0) goto cleanup;
    printf("Input quantization: %u\n",in.format.fmt.pix.quantization);
    fill_input(&in,bt601);
    rc = run_frame(fd,&in,&out) ? 1 : 0;
    printf("%s to RGB24: %s\n",rgb ? "RGB" : (bt601 ? "BT.601 NV12" : "BT.709 NV12"),rc ? "FAILED" : "PASSED");
cleanup:
    if (in.memory && in.memory != MAP_FAILED) munmap(in.memory,in.buffer.length);
    if (out.memory && out.memory != MAP_FAILED) munmap(out.memory,out.buffer.length);
    close(fd);
    return rc;
}
