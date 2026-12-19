// GT911 on the Waveshare 3.5inch RPi LCD (F), RDK X5 I2C5.
// Type B multitouch, without changing calibration in the controller's flash.
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/i2c-dev.h>
#include <linux/i2c.h>
#include <linux/uinput.h>
#include <pwd.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

enum { WIDTH=480, HEIGHT=320, MAX_TOUCH=5, IDS=16, LIMIT=65535 };
static int bus, ui, address, left, top, width, height;
static int screen_w,screen_h;
static int flip_x=0, flip_y=1;
static volatile sig_atomic_t stopping;
static void stop(int signo) { (void)signo; stopping=1; }
static void fail(const char *msg) { perror(msg); exit(1); }
static long millis(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return t.tv_sec*1000L+t.tv_nsec/1000000;
}
static int get16(const uint8_t *p) { return p[0] | (p[1]<<8); }
static int read_reg(int reg, uint8_t *out, int n) {
    uint8_t sel[] = {reg>>8, reg&255};
    struct i2c_msg m[]={{address,0,2,sel},{address,I2C_M_RD,n,out}};
    struct i2c_rdwr_ioctl_data x={m,2};
    return ioctl(bus,I2C_RDWR,&x)==2;
}
static int ack(void) {
    const uint8_t clear[]={0x81,0x4e,0};
    return write(bus,clear,sizeof clear)==sizeof clear;
}
static void connect_controller(void) {
    bus=open("/dev/i2c-5",O_RDWR|O_CLOEXEC);
    if (bus<0) fail("I2C5");
    const int candidates[]={0x5d,0x14};
    for (int i=0;i<2;i++) {
        address=candidates[i];
        uint8_t id[10]={0};
        if (ioctl(bus,I2C_SLAVE,address)<0 || !read_reg(0x8140,id,10)) continue;
        if (memcmp(id,"911\0",4) || get16(id+6)!=320 || get16(id+8)!=480) continue;
        printf("GT911 at I2C5 0x%02x, 320x480\n",address);
        if (!ack()) fail("GT911 acknowledge");
        return;
    }
    fprintf(stderr,"GT911 not ready on I2C5\n"); exit(1);
}
static void control(unsigned long op, int val) {
    if (ioctl(ui,op,val)<0) fail("uinput setup");
}
static void axis(int code, int max, int resolution) {
    control(UI_SET_ABSBIT,code);
    struct uinput_abs_setup axis={.code=code,.absinfo={.maximum=max,.resolution=resolution}};
    if (ioctl(ui,UI_ABS_SETUP,&axis)<0) fail("uinput axis");
}
static void create_input(void) {
    control(UI_SET_PROPBIT,INPUT_PROP_DIRECT);
    control(UI_SET_EVBIT,EV_KEY);
    control(UI_SET_KEYBIT,BTN_TOUCH);
    control(UI_SET_EVBIT,EV_ABS);
    axis(ABS_X,LIMIT,950); axis(ABS_Y,LIMIT,1337);
    axis(ABS_MT_SLOT,MAX_TOUCH-1,0);
    axis(ABS_MT_TRACKING_ID,LIMIT,0);
    axis(ABS_MT_POSITION_X,LIMIT,950); axis(ABS_MT_POSITION_Y,LIMIT,1337);
    struct uinput_setup s={.id={BUS_I2C,0x0416,0x0911,1},
                           .name="RDK X5 Waveshare GT911"};
    if (ioctl(ui,UI_DEV_SETUP,&s)<0 || ioctl(ui,UI_DEV_CREATE)<0) fail("uinput create");
}
static void emit(int type,int code,int val) {
    struct input_event e={.type=type,.code=code,.value=val};
    ssize_t n;
    do n=write(ui,&e,sizeof e); while (n<0 && errno==EINTR);
    if (n!=sizeof e) fail("uinput event");
}
static void viewport(int sw,int sh) {
    screen_w=sw; screen_h=sh;
    width=WIDTH; height=HEIGHT;
    if (sw*HEIGHT>sh*WIDTH) height=(sh*WIDTH+sw/2)/sw;
    else width=(sw*HEIGHT+sh/2)/sh;
    if (width<2 || height<2) exit(1);
    left=(WIDTH-width)/2; top=(HEIGHT-height)/2;
    printf("X11 %dx%d, touch area %dx%d+%d+%d, flip X=%d Y=%d\n",
           sw,sh,width,height,left,top,flip_x,flip_y);
}
static int scale(int n,int size) {
    if (n<=0) return 0;
    if (n>=size-1) return LIMIT;
    return (n*LIMIT+(size-1)/2)/(size-1);
}
static int map(int rx,int ry,int *x,int *y) {
    int u=(flip_x ? WIDTH-1-ry : ry)-left;
    int v=(flip_y ? HEIGHT-1-rx : rx)-top;
    *x=scale(u,width); *y=scale(v,height);
    return u>=0 && u<width && v>=0 && v<height;
}
struct point { int x,y; };
static int slots[MAX_TOUCH]={-1,-1,-1,-1,-1};
static unsigned active, ignored, serial;
static int primary=-1;
static int report(const uint8_t *data,int count) {
    struct point points[IDS]={0};
    unsigned mask=0, skip=ignored;
    if (count>MAX_TOUCH) return 0;
    for (int i=0;i<count;i++) {
        const uint8_t *p=data+i*8;
        int id=p[0]&15, rx=get16(p+1), ry=get16(p+3);
        if (rx>HEIGHT || ry>WIDTH || (mask&(1u<<id))) return 0;
        if (rx==HEIGHT) --rx;
        if (ry==WIDTH) --ry;
        mask|=1u<<id;
        // Ignore new presses on black bars. Keep existing drags at the edge.
        if (!map(rx,ry,&points[id].x,&points[id].y) && !(active&(1u<<id))) skip|=1u<<id;
    }
    ignored=skip&mask;
    mask&=~ignored;
    if (!mask && !active) return 1;
    emit(EV_KEY,BTN_TOUCH,!!mask);
    for (int s=0;s<MAX_TOUCH;s++) {
        int id=slots[s];
        if (id>=0 && !(mask&(1u<<id))) {
            emit(EV_ABS,ABS_MT_SLOT,s);
            emit(EV_ABS,ABS_MT_TRACKING_ID,-1);
            if (primary==id) primary=-1;
            slots[s]=-1;
        }
    }
    for (int id=0;id<IDS;id++) {
        if (!(mask&(1u<<id))) continue;
        int fresh=!(active&(1u<<id)), s=0;
        while (s<MAX_TOUCH && slots[s]!=(fresh ? -1 : id)) s++;
        if (s==MAX_TOUCH) { fprintf(stderr,"Invalid touch slot\n"); exit(1); }
        emit(EV_ABS,ABS_MT_SLOT,s);
        if (fresh) {
            slots[s]=id;
            emit(EV_ABS,ABS_MT_TRACKING_ID,serial++&LIMIT);
        }
        if (primary<0) primary=id;
        emit(EV_ABS,ABS_MT_POSITION_X,points[id].x);
        emit(EV_ABS,ABS_MT_POSITION_Y,points[id].y);
    }
    if (primary>=0) {
        emit(EV_ABS,ABS_X,points[primary].x);
        emit(EV_ABS,ABS_Y,points[primary].y);
    }
    emit(EV_SYN,SYN_REPORT,0);
    active=mask;
    return 1;
}
// The image includes libXtst.so.6 and the XTEST extension, but no XTest.h.
extern Bool XTestFakeMotionEvent(Display *,int,int,int,unsigned long);
extern Bool XTestFakeButtonEvent(Display *,unsigned int,Bool,unsigned long);
extern Bool XTestQueryExtension(Display *,int *,int *,int *,int *);
static Display *desktop;
static Atom role;
static XErrorHandler previous_handler;
static int on_xerror(Display *d,XErrorEvent *e) {
    // A window can close between the coordinate and property requests.
    if (e->error_code==BadWindow) return 0;
    return previous_handler(d,e);
}
static int direct_at(int x,int y) {
    if (!desktop || !role) return 0;
    static const char opt_in[]="rdk-touch-direct";
    Window root=DefaultRootWindow(desktop), parent=root, child;
    int sx=(int)(((long)x*(screen_w-1)+LIMIT/2)/LIMIT);
    int sy=(int)(((long)y*(screen_h-1)+LIMIT/2)/LIMIT);
    // Follow the actual hit, including reparenting by the window manager.
    // Check only the first contact, never motion, idle polls or the title.
    for (int depth=0;depth<8;depth++) {
        int tx,ty,format;
        Atom type;
        unsigned long n,extra;
        unsigned char *value=NULL;
        if (!XTranslateCoordinates(desktop,root,parent,sx,sy,&tx,&ty,&child) || !child)
            return 0;
        // XGetWindowProperty counts 32-bit units, even for string data.
        int rc=XGetWindowProperty(desktop,child,role,0,(sizeof opt_in-1+3)/4,False,XA_STRING,
                                  &type,&format,&n,&extra,&value);
        int match=rc==Success && type==XA_STRING && format==8 && !extra &&
                  n==sizeof opt_in-1 && value && !memcmp(value,opt_in,n);
        if (value) XFree(value);
        if (match) return 1;
        if (rc!=Success) return 0;
        parent=child;
    }
    return 0;
}
static int (*wants_direct)(int,int)=direct_at;
static void menu_at(int x,int y) {
    Window r,c;
    int px,py,wx,wy;
    unsigned int state;
    if (!XQueryPointer(desktop,DefaultRootWindow(desktop),&r,&c,&px,&py,&wx,&wy,&state) ||
        (state&(Button1Mask|Button2Mask|Button3Mask))) return;
    int sx=(int)(((long)x*(screen_w-1)+LIMIT/2)/LIMIT);
    int sy=(int)(((long)y*(screen_h-1)+LIMIT/2)/LIMIT);
    if (!XTestFakeMotionEvent(desktop,DefaultScreen(desktop),sx,sy,0)) return;
    XTestFakeButtonEvent(desktop,3,True,0);
    XTestFakeButtonEvent(desktop,3,False,0);
    XFlush(desktop);
}

// Delay only the first stationary contact. A tap and a menu are mutually
// exclusive. Motion and multi-touch switch to native input until all lift.
enum gesture_state { UP, PENDING, DIRECT, CANCELLED };
static enum gesture_state state;
static uint8_t start_point[8];
static int first_x,first_y,hold_ms=1000,slop=8;
static long started;
static void (*on_menu)(int,int)=menu_at;
static void cancel_contact(void) {
    if (state!=UP) state=CANCELLED;
    report(NULL,0);
}
static void expire_contact(long quiet_ms) {
    // Some controllers stay silent under a stationary finger. Nothing has
    // been pressed in X yet, so keep the pending tap past the hold threshold.
    if ((state==DIRECT && quiet_ms>350) ||
        (state==PENDING && quiet_ms>hold_ms+3000)) cancel_contact();
}
static int gesture(const uint8_t *data,int n,long now) {
    if (n<0 || n>MAX_TOUCH) return 0;
    if (state==CANCELLED) {
        if (!n) state=UP;
        return 1;
    }
    if (state==UP) {
        if (!n) return 1;
        if (hold_ms && n==1) {
            int rx=get16(data+1), ry=get16(data+3);
            if (rx>HEIGHT || ry>WIDTH) return 0;
            if (rx==HEIGHT) --rx;
            if (ry==WIDTH) --ry;
            if (map(rx,ry,&first_x,&first_y) && !wants_direct(first_x,first_y)) {
                state=PENDING;
                started=now;
                memcpy(start_point,data,8);
                return 1;
            }
        }
        state=DIRECT;
    }
    if (state==PENDING) {
        if (!n) {
            state=UP;
            if (now-started>=hold_ms) {
                on_menu(first_x,first_y);
            } else {
                if (!report(start_point,1)) return 0;
                usleep(12000);
                return report(NULL,0);
            }
            return 1;
        }
        if (n==1 && (data[0]&15)==(start_point[0]&15)) {
            int rx=get16(data+1),ry=get16(data+3);
            if (rx>HEIGHT || ry>WIDTH) return 0;
            int dx=rx-get16(start_point+1),dy=ry-get16(start_point+3);
            if (dx*dx+dy*dy<=slop*slop) return 1;
            if (!report(start_point,1)) return 0;
        }
        state=DIRECT;
    }
    if (!n) state=UP;
    return report(data,n);
}
static int bounded(const char *key,int fallback,int lo,int hi) {
    const char *s=getenv(key);
    if (!s || !*s) return fallback;
    char *end;
    long v=strtol(s,&end,10);
    return !*end && v>=lo && v<=hi ? (int)v : fallback;
}
static void options(void) {
    const char *m=getenv("LCD_MADCTL");
    int madctl=m ? strtol(m,NULL,0) : 0x28;
    flip_x=!!(madctl&0x80);
    flip_y=!(madctl&0x40);
    if (getenv("TOUCH_FLIP_X")) flip_x=!!atoi(getenv("TOUCH_FLIP_X"));
    if (getenv("TOUCH_FLIP_Y")) flip_y=!!atoi(getenv("TOUCH_FLIP_Y"));
    hold_ms=bounded("TOUCH_HOLD_MS",1000,500,3000);
    slop=bounded("TOUCH_SLOP_PX",8,2,16);
    if (getenv("TOUCH_HOLD_MS") && !strcmp(getenv("TOUCH_HOLD_MS"),"0")) hold_ms=0;
}
int main(void) {
    setvbuf(stdout,NULL,_IOLBF,0);
    signal(SIGINT,stop); signal(SIGTERM,stop);
    options();
    ui=open("/dev/uinput",O_WRONLY|O_CLOEXEC);
    if (ui<0) fail("/dev/uinput");
    struct passwd *pw=getpwnam("sunrise");
    if (!pw) fail("sunrise");
    uid_t uid=pw->pw_uid;
    gid_t gid=pw->pw_gid;
    struct group *i2c=getgrnam("i2c");
    if (!i2c || setgroups(1,&i2c->gr_gid) || setgid(gid) || setuid(uid)) fail("setuid");
    Display *d=NULL;
    while (!stopping && !(d=XOpenDisplay(NULL))) sleep(2);
    if (!d) return 0;
    desktop=d;
    previous_handler=XSetErrorHandler(on_xerror);
    role=XInternAtom(d,"WM_WINDOW_ROLE",False);
    int ev,err,major,minor;
    if (!XTestQueryExtension(d,&ev,&err,&major,&minor)) hold_ms=0;
    printf("Tap on release, hold=%d ms (0=native), movement tolerance=%d px\n",hold_ms,slop);
    Window root=DefaultRootWindow(d);
    XSelectInput(d,root,StructureNotifyMask);
    XWindowAttributes attr;
    if (!XGetWindowAttributes(d,root,&attr)) return 1;
    viewport(attr.width,attr.height);
    connect_controller();
    create_input();
    long last=millis(), next=last;
    int errors=0;
    printf("GT911 ready for up to five contacts\n");
    while (!stopping) {
        long now=millis();
        if (now>=next) {
            while (XPending(d)) {
                XEvent e;
                XNextEvent(d,&e);
                if (e.type==ConfigureNotify && e.xconfigure.window==root) {
                    if (screen_w!=e.xconfigure.width || screen_h!=e.xconfigure.height) {
                        cancel_contact();
                        viewport(e.xconfigure.width,e.xconfigure.height);
                    }
                }
            }
            next=now+350;
        }
        uint8_t status=0, buf[MAX_TOUCH*8];
        int ok=read_reg(0x814e,&status,1);
        if (ok && (status&0x80)) {
            int n=status&15;
            ok=n<=MAX_TOUCH && (!n || read_reg(0x814f,buf,n*8));
            int cleared=ack();
            if (!stopping && ok && cleared && gesture(buf,n,now)) last=now;
            else ok=0;
        }
        if (!ok && state==PENDING) cancel_contact();
        if (ok) errors=0;
        else if (++errors>=12) {
            fprintf(stderr,"GT911 transport error, reopening\n");
            break;
        }
        expire_contact(now-last);
        int delay=state==UP ? 12000 : (state==DIRECT ? 3500 : 6500);
        usleep(errors ? 30000 : delay);
    }
    cancel_contact();
    ioctl(ui,UI_DEV_DESTROY);
    close(ui); close(bus); XCloseDisplay(d);
    return stopping ? 0 : 1;
}
