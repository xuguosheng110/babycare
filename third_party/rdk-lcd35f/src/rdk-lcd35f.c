// RDK X5 40-pin header, Waveshare 3.5inch RPi LCD (F), ST7796S.
// Mirror the local X server. No window, network connection or disk capture.
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/damagewire.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <gpiod.h>
#include <linux/spi/spidev.h>
#include <pixman.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

// The X5 image ships the XDamage / XFixes runtime libraries only.
extern Bool XDamageQueryExtension(Display *, int *, int *);
extern XID XDamageCreate(Display *, Drawable, int);
extern void XDamageSubtract(Display *, XID, XID, XID);
extern Bool XFixesQueryExtension(Display *, int *, int *);
typedef struct {
    short x, y;
    unsigned short width, height, xhot, yhot;
    unsigned long cursor_serial, *pixels;
    Atom atom;
    const char *name;
} CursorImage;
extern CursorImage *XFixesGetCursorImage(Display *);

enum { W=480, H=320, CHUNK=3840 };
static int fd, use_words;
static struct gpiod_line *dc, *rst, *bl;
static volatile sig_atomic_t stopped, redraw, dump_stats;
static uint16_t pixels[H][W], previous[H][W];
static uint32_t canvas[H][W];
static unsigned long written_frames, payload_bytes;

static void die(const char *where) { perror(where); exit(1); }
static void on_signal(int sig) {
    if (sig == SIGUSR1) redraw = 1;
    else if (sig == SIGUSR2) dump_stats = 1;
    else stopped = 1;
}
static long ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec*1000L + t.tv_nsec/1000000;
}
static struct gpiod_line *pin(const char *label, int offset, int initial) {
    struct gpiod_chip *chip = gpiod_chip_open_by_label(label);
    if (!chip) die(label);
    struct gpiod_line *line = gpiod_chip_get_line(chip, offset);
    if (!line || gpiod_line_request_output(line, "rdk-lcd35f", initial)) die("GPIO request");
    return line;
}
static void level(struct gpiod_line *line, int value) {
    if (gpiod_line_set_value(line, value)) die("GPIO write");
}
static void send_bytes(const void *data, size_t n) {
    const uint8_t *p = data;
    while (n) {
        size_t len = n > CHUNK ? CHUNK : n;
        ssize_t sent = write(fd, p, len);
        if (sent < 0 && errno == EINTR) continue;
        if (sent != (ssize_t)len) { if (sent >= 0) errno = EIO; die("SPI write"); }
        p += len;
        n -= len;
    }
}
// ST7796S expects the high byte first. For an MSB-first 16-bit SPI transfer
// use native words; commands and unsupported controllers stay in 8-bit mode.
static void send_pixels(const void *data, size_t n) {
    const uint8_t *p = data;
    uint16_t words[CHUNK / 2];
    uint8_t bits = 16;
    if (use_words && ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0) {
        use_words = 0;
        fprintf(stderr, "16-bit pixels not supported, using 8-bit SPI\n");
    }
    if (!use_words) {
        send_bytes(data, n);
        return;
    }
    while (n) {
        size_t len = n > CHUNK ? CHUNK : n;
        for (size_t i = 0; i < len / 2; i++)
            words[i] = (uint16_t)(((uint16_t)p[i * 2] << 8) | p[i * 2 + 1]);
        send_bytes(words, len);
        p += len;
        n -= len;
    }
    bits = 8;
    if (ioctl(fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0) die("SPI command mode");
}
static void command(uint8_t op, const uint8_t *args, int n) {
    level(dc, 0);
    send_bytes(&op, 1);
    level(dc, 1);
    send_bytes(args, n);
}
#define CMD(op, ...) do { const uint8_t a[] = {__VA_ARGS__}; command(op, a, sizeof a); } while(0)
static void speed(uint32_t hz) {
    if (ioctl(fd, SPI_IOC_WR_MAX_SPEED_HZ, &hz)) die("SPI speed");
}
static void setup(void) {
    fd = open("/dev/spidev1.1", O_RDWR|O_CLOEXEC);
    if (fd < 0 || flock(fd, LOCK_EX|LOCK_NB)) die("SPI1 CS1");
    uint8_t mode = SPI_MODE_0, bits = 8;
    if (ioctl(fd,SPI_IOC_WR_MODE,&mode) || ioctl(fd,SPI_IOC_WR_BITS_PER_WORD,&bits)) die("SPI mode");
    speed(1000000);
    dc  = pin("34120000.gpio", 9, 1);  // BOARD 15
    rst = pin("34120000.gpio", 0, 1);  // BOARD 13
    bl  = pin("32150000.gpio",10, 0);  // BOARD 12
    usleep(20000);
    level(rst,0); usleep(25000);
    level(rst,1); usleep(150000);
    // Panel-specific timing and gamma from Waveshare's st7796s.bin.
    CMD(0x01); usleep(150000);
    const char *orientation = getenv("LCD_MADCTL");
    unsigned int madctl = orientation ? strtoul(orientation,NULL,0) : 0x28;
    if (madctl > 255 || !(madctl & 0x20)) { fprintf(stderr,"Need landscape MADCTL\n"); exit(2); }
    CMD(0x36,madctl); CMD(0x3a,0x05);
    CMD(0xf0,0xc3); CMD(0xf0,0x96);
    CMD(0xb4,1); CMD(0xb7,0xc6); CMD(0xc0,0x80,0x45);
    CMD(0xc1,0x13); CMD(0xc2,0xa7); CMD(0xc5,0x0a);
    CMD(0xe8,0x40,0x8a,0,0,0x29,0x19,0xa5,0x33);
    CMD(0xe0,0xd0,8,15,6,6,0x33,0x30,0x33,0x47,0x17,0x13,0x13,0x2b,0x31);
    CMD(0xe1,0xd0,10,17,11,9,7,0x2f,0x33,0x47,0x38,0x15,0x16,0x2c,0x32);
    CMD(0xf0,0x3c); CMD(0xf0,0x69);
    CMD(0x21); CMD(0x11); usleep(150000);
    CMD(0x29); usleep(100000); CMD(0x13); usleep(20000);
    const char *freq = getenv("LCD_HZ");
    unsigned long hz = freq ? strtoul(freq,NULL,10) : 25000000;
    if (hz < 1000000 || hz > 32000000) { fprintf(stderr,"Invalid LCD_HZ\n"); exit(2); }
    const char *wb = getenv("LCD_WORD_BITS");
    use_words = (!wb || !strcmp(wb, "16"));
    speed(hz);
    printf("SPI1.1 %lu Hz (%d-bit pixels), ST7796S MADCTL 0x%02x\n",
           hz, use_words ? 16 : 8, madctl);
}
static void update_rows(int lo, int hi, int full) {
    // Send tight 2D bounding boxes; coalesce nearby changed rows (<=3px gap).
    int first = -1, last = -1, x0 = W, x1 = -1;
    for (int y = lo; y <= hi; ++y) {
        if (y < hi && (full || memcmp(previous[y], pixels[y], sizeof pixels[y]))) {
            if (first < 0) first = y;
            last = y;
            if (full) {
                x0 = 0; x1 = W - 1;
            } else {
                for (int x = 0; x < x0; ++x)
                    if (previous[y][x] != pixels[y][x]) { x0 = x; break; }
                for (int x = W - 1; x > x1; --x)
                    if (previous[y][x] != pixels[y][x]) { x1 = x; break; }
            }
        }
        if (first >= 0 && (y == hi || y - last > 3)) {
            CMD(0x2a, (uint8_t)(x0 >> 8), (uint8_t)(x0 & 255),
                      (uint8_t)(x1 >> 8), (uint8_t)(x1 & 255));
            CMD(0x2b, (uint8_t)(first >> 8), (uint8_t)(first & 255),
                      (uint8_t)(last >> 8), (uint8_t)(last & 255));
            CMD(0x2c);
            size_t stride = (size_t)(x1 - x0 + 1) * sizeof(uint16_t);
            size_t n = (size_t)(last - first + 1) * stride;
            if (stride == sizeof pixels[0]) {
                send_pixels(pixels[first], n);
                memcpy(previous[first], pixels[first], n);
            } else {
                static uint8_t region[sizeof pixels];
                for (int i = first; i <= last; i++) {
                    memcpy(region + (size_t)(i - first) * stride, &pixels[i][x0], stride);
                    memcpy(&previous[i][x0], &pixels[i][x0], stride);
                }
                send_pixels(region, n);
            }
            payload_bytes += n;
            first = -1; x0 = W; x1 = -1;
        }
    }
}
static void flush(int full) {
    unsigned long before = payload_bytes;
    if (full) {
        update_rows(0, H, 1);
    } else {
        // Flush bottom navigation/controls first so touch feedback appears immediately.
        update_rows(260, H, 0);
        update_rows(0, 260, 0);
    }
    if (payload_bytes != before) written_frames++;
    if (full) level(bl, 1);
}
static void capture(Display *d, Window root, int sw, int sh, int cursor) {
    XImage *im = XGetImage(d,root,0,0,sw,sh,AllPlanes,ZPixmap);
    if (!im || im->bits_per_pixel!=32 || im->red_mask!=0xff0000 ||
        im->green_mask!=0xff00 || im->blue_mask!=255 || im->byte_order!=LSBFirst) {
        fprintf(stderr,"Unsupported X11 pixel format\n"); exit(1);
    }
    // Composite the real X11 pointer before scaling the desktop.
    CursorImage *cur = cursor ? XFixesGetCursorImage(d) : NULL;
    if (cur) {
        for (int j=0; j<cur->height; ++j) {
            int y=cur->y-cur->yhot+j;
            if (y<0 || y>=sh) continue;
            uint32_t *row=(uint32_t *)(im->data + y*im->bytes_per_line);
            for (int i=0; i<cur->width; ++i) {
                int x=cur->x-cur->xhot+i;
                if (x<0 || x>=sw) continue;
                uint32_t c=cur->pixels[j*cur->width+i];
                unsigned a=255-(c>>24);
                if (a==255) continue;
                uint32_t v=row[x], out=c&0xffffff;
                for (int k=0;k<24;k+=8) out+=((((v>>k)&255)*a+127)/255)<<k;
                row[x]=out;
            }
        }
        XFree(cur);
    }
    // Native 480x320 fast path: skip pixman allocation & bilinear composite.
    if (sw == W && sh == H) {
        for (int y = 0; y < H; y++) {
            const uint32_t *row = (const uint32_t *)(im->data + y * im->bytes_per_line);
            for (int x = 0; x < W; x++) {
                uint32_t v = row[x];
                pixels[y][x] = htons(((v >> 8) & 0xf800) | ((v >> 5) & 0x7e0) | ((v >> 3) & 31));
            }
        }
        XDestroyImage(im);
        return;
    }
    int w=W, h=H;
    if (sw*H>sh*W) h=(sh*W+sw/2)/sw;
    else w=(sw*H+sh/2)/sh;
    if (!w || !h) exit(1);
    memset(canvas,0,sizeof canvas);
    pixman_image_t *src=pixman_image_create_bits(PIXMAN_x8r8g8b8,sw,sh,(uint32_t *)im->data,im->bytes_per_line);
    pixman_image_t *dst=pixman_image_create_bits(PIXMAN_x8r8g8b8,W,H,&canvas[0][0],W*4);
    if (!src || !dst) die("pixman");
    pixman_transform_t t;
    pixman_transform_init_scale(&t,pixman_double_to_fixed((double)sw/w),pixman_double_to_fixed((double)sh/h));
    pixman_image_set_transform(src,&t);
    pixman_image_set_filter(src,PIXMAN_FILTER_BILINEAR,NULL,0);
    pixman_image_composite32(PIXMAN_OP_SRC,src,NULL,dst,0,0,0,0,(W-w)/2,(H-h)/2,w,h);
    pixman_image_unref(dst);
    pixman_image_unref(src);
    XDestroyImage(im);
    for (int y=0;y<H;y++) for (int x=0;x<W;x++) {
        uint32_t v=canvas[y][x];
        pixels[y][x]=htons(((v>>8)&0xf800)|((v>>5)&0x7e0)|((v>>3)&31));
    }
}
// Wake immediately on XDamage when idle; pace back-to-back refreshes by min_ms.
static void wait_for_frame(Display *d, XID damage, long start, int flushed, int min_ms) {
    long elapsed=ms()-start;
    if (!damage) {
        if (elapsed<min_ms) usleep((useconds_t)((min_ms-elapsed)*1000));
        return;
    }
    if (flushed && elapsed<min_ms) usleep((useconds_t)((min_ms-elapsed)*1000));
    long remaining=100-(ms()-start);
    if (remaining>0 && !stopped && !redraw && !dump_stats && !XPending(d)) {
        struct pollfd p={.fd=ConnectionNumber(d),.events=POLLIN};
        if (poll(&p,1,(int)remaining)<0 && errno!=EINTR) die("poll X11");
    }
}
int main(void) {
    setvbuf(stdout,NULL,_IOLBF,0);
    signal(SIGTERM,on_signal);
    signal(SIGINT,on_signal);
    signal(SIGUSR1,on_signal);
    signal(SIGUSR2,on_signal);
    int min_ms = getenv("LCD_MIN_MS") ? atoi(getenv("LCD_MIN_MS")) : 15;
    if (min_ms < 8 || min_ms > 250) min_ms = 15;
    Display *d=NULL;
    while (!stopped && !(d=XOpenDisplay(NULL))) sleep(2);
    if (!d) return 0;
    Window root=DefaultRootWindow(d), r,c;
    int ev=0,err=0,base=0;
    int fixes=XFixesQueryExtension(d,&base,&err);
    XID damage=XDamageQueryExtension(d,&ev,&err)
        ? XDamageCreate(d,root,XDamageReportNonEmpty) : None;
    XSelectInput(d,root,StructureNotifyMask);
    setup();
    int sw=0,sh=0,px=-1,py=-1;
    long next_check=0, next_full=0;
    while (!stopped) {
        long now=ms();
        if (dump_stats) {
            dump_stats = 0;
            printf("Stats: written_frames=%lu payload_bytes=%lu\n", written_frames, payload_bytes);
        }
        int full=redraw || now>=next_full;
        redraw=0;
        int changed=full || !damage || now>=next_check;
        int x,y,dx,dy;
        unsigned int mask;
        if (XQueryPointer(d,root,&r,&c,&x,&y,&dx,&dy,&mask) && (px!=x || py!=y)) {
            px=x; py=y; changed=1;
        }
        while (XPending(d)) {
            XEvent event; XNextEvent(d,&event);
            if (damage && event.type==ev+XDamageNotify) {
                XDamageSubtract(d,damage,None,None);
                changed=1;
            }
            if (event.type==ConfigureNotify) full=changed=1;
        }
        if (changed) {
            XWindowAttributes attrs;
            if (!XGetWindowAttributes(d,root,&attrs)) return 1;
            if (sw!=attrs.width || sh!=attrs.height) {
                sw=attrs.width; sh=attrs.height; full=1;
                printf("X11 %dx%d -> 480x320, cursor=%d, damage=%d, min_ms=%d\n",
                       sw,sh,fixes,!!damage,min_ms);
            }
            capture(d,root,sw,sh,fixes);
            flush(full);
            next_check=now+1500;
            if (full) {
                if (!next_full || now<next_full) printf("Full desktop frame sent, %zu bytes\n",sizeof pixels);
                next_full=now+60000;
            }
        }
        wait_for_frame(d,damage,now,changed,min_ms);
    }
    level(bl,0);
    CMD(0x28);
    close(fd);
    XCloseDisplay(d);
    return 0;
}
