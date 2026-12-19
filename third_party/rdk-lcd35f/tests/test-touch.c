// Feed simulated GT911 packets to the real parser. All events go to a pipe.
#define main touch_service
#include "rdk-touch35f.c"
#undef main
#include <assert.h>

static int reader;
static uint8_t data[5*8];
static void point(int slot, int id, int rx, int ry) {
    uint8_t *p=data+slot*8;
    p[0]=id; p[1]=rx; p[2]=rx>>8; p[3]=ry; p[4]=ry>>8;
}
static void check(int n,int starts,int ends,int ax,int ay) {
    assert(report(data,n));
    struct input_event ev[48];
    ssize_t len=read(reader,ev,sizeof ev);
    if (ax==-2) { assert(len<0 && errno==EAGAIN); return; }
    assert(len>0 && len%(ssize_t)sizeof ev[0]==0);
    int total=len/sizeof ev[0], x=-1, y=-1;
    assert(ev[0].type==EV_KEY && ev[0].code==BTN_TOUCH && ev[0].value==(ax>=0));
    assert(ev[total-1].type==EV_SYN && ev[total-1].code==SYN_REPORT);
    for (int i=0;i<total;i++) if (ev[i].type==EV_ABS) {
        switch(ev[i].code) {
        case ABS_MT_TRACKING_ID: if (ev[i].value==-1) ends--; else starts--; break;
        case ABS_MT_SLOT: assert(ev[i].value>=0 && ev[i].value<5); break;
        case ABS_X: x=ev[i].value; break;
        case ABS_Y: y=ev[i].value; break;
        }
    }
    assert(!starts && !ends && x==ax && y==ay);
}
static int menus;
static void mock_menu(int x,int y) {
    assert(x==scale(200,480) && y==scale(119,320));
    menus++;
}
static void events(int down,int up) {
    struct input_event e[160];
    ssize_t len=read(reader,e,sizeof e);
    if (!down && !up) { assert(len<0 && errno==EAGAIN); return; }
    assert(len>0 && len%(ssize_t)sizeof e[0]==0);
    for (int i=0;i<len/(int)sizeof e[0];i++) {
        if (e[i].type==EV_KEY) assert(e[i].code==BTN_TOUCH);
        if (e[i].type==EV_ABS && e[i].code==ABS_MT_TRACKING_ID) {
            if (e[i].value==-1) up--; else down--;
        }
    }
    assert(!down && !up);
}
static int hit_count;
static int mock_direct(int x,int y) {
    assert(x==scale(200,480) && y==scale(119,320));
    hit_count++;
    return 1;
}
static void test_gestures(void) {
    on_menu=mock_menu;
    flip_x=0; flip_y=1;
    viewport(480,320);
    point(0,4,200,200);
    assert(gesture(data,1,0));
    events(0,0);
    point(0,4,203,206);
    assert(gesture(data,1,50) && gesture(NULL,0,115));
    events(1,1);
    assert(gesture(data,1,300) && gesture(NULL,0,366));
    events(1,1);
    assert(gesture(data,1,500) && gesture(NULL,0,1499));
    events(1,1);
    assert(!menus);
    point(0,4,200,200);
    assert(gesture(data,1,2000));
    expire_contact(1000);
    assert(state==PENDING);
    assert(!menus);
    events(0,0);
    assert(gesture(NULL,0,3001) && gesture(NULL,0,3100));
    assert(menus==1);
    events(0,0);
    assert(gesture(data,1,4000));
    point(0,4,200,215);
    assert(gesture(data,1,4050) && gesture(NULL,0,5200));
    events(1,1);
    assert(gesture(data,1,6100));
    point(1,5,20,10);
    assert(gesture(data,2,6150) && gesture(data,1,6700) && gesture(NULL,0,7500));
    events(2,2);
    assert(gesture(data,1,8000));
    expire_contact(4500);
    assert(gesture(data,1,9150) && gesture(NULL,0,9200));
    events(0,0);
    hold_ms=0;
    assert(gesture(data,1,9350));
    events(1,0);
    assert(gesture(NULL,0,11000));
    events(0,1);
    assert(menus==1 && !active && state==UP);
    hold_ms=1000;
    point(0,4,200,200);
    wants_direct=mock_direct;
    assert(gesture(data,1,12000));
    events(1,0); // Down is visible before lift.
    assert(gesture(data,1,12100));
    assert(hit_count==1);
    wants_direct=direct_at;
    assert(gesture(NULL,0,13100));
    events(0,1);
    assert(menus==1 && state==UP);
    assert(gesture(data,1,14000));
    events(0,0);
    assert(gesture(NULL,0,15000));
    events(0,0);
    assert(menus==2 && state==UP);
    puts("PASS direct press before lift, single release and desktop hold after switching");
    puts("PASS tap jitter, double tap, 999 ms tap, hold on release, no duplicate click, drag, multitouch, cancellation, native mode");
}
// Optional integration check on an isolated X server. No uinput or I2C.
static void test_x11(void) {
    desktop=XOpenDisplay(NULL);
    assert(desktop);
    role=XInternAtom(desktop,"WM_WINDOW_ROLE",False);
    Window root=DefaultRootWindow(desktop);
    Window frame=XCreateSimpleWindow(desktop,root,0,0,260,200,0,0,0);
    Window app=XCreateSimpleWindow(desktop,frame,2,2,245,180,0,0,0);
    Window overlay=XCreateSimpleWindow(desktop,root,180,100,50,50,0,0,0);
    XMapWindow(desktop,app);
    XMapRaised(desktop,frame);
    viewport(DisplayWidth(desktop,DefaultScreen(desktop)),DisplayHeight(desktop,DefaultScreen(desktop)));
    int x=scale(200,screen_w), y=scale(119,screen_h);
    XStoreName(desktop,app,"rdk-touch-direct");
    assert(!direct_at(x,y)); // A matching title is insufficient.
    static const unsigned char value[]="rdk-touch-direct-extra";
    XChangeProperty(desktop,app,role,XA_STRING,8,PropModeReplace,value,sizeof value-1);
    assert(!direct_at(x,y));
    XChangeProperty(desktop,app,role,XA_STRING,8,PropModeReplace,value,strlen("rdk-touch-direct"));
    assert(direct_at(x,y));
    XMapRaised(desktop,overlay);
    assert(!direct_at(x,y));
    XDestroyWindow(desktop,overlay);
    assert(direct_at(x,y));
    XUnmapWindow(desktop,frame);
    assert(!direct_at(x,y));
    XCloseDisplay(desktop);
    puts("PASS X11 role, nested window, overlay, hide and desktop fallback");
}
int main(void) {
    int fds[2];
    assert(!pipe(fds)); reader=fds[0]; ui=fds[1];
    assert(fcntl(reader,F_SETFL,O_NONBLOCK)==0);
    viewport(1024,768);
    assert(left==26 && top==0 && width==427 && height==320);
    // Four corners and a drag beyond the right edge.
    point(0,3,319,26); check(1,1,0,0,0);
    point(0,3,319,452); check(1,0,0,LIMIT,0);
    point(0,3,0,470); check(1,0,0,LIMIT,LIMIT);
    point(0,3,0,26); check(1,0,0,0,LIMIT);
    check(0,0,1,-1,-1);
    point(0,1,159,239); check(1,1,0,32768,32870);
    check(0,0,1,-1,-1);
    // Two presses in the margins must stay ignored even if dragged in.
    point(0,0,50,25); point(1,1,50,453); check(2,0,0,-2,-2);
    point(0,0,20,120); check(1,0,0,-2,-2); check(0,0,0,-2,-2);
    // Tracking IDs survive reordered packets and a change of primary finger.
    for (int i=0;i<5;i++) point(i,i+4,319-50*i,26+40*i);
    check(5,5,0,0,0);
    point(0,8,0,452); point(4,4,319,26); check(5,0,0,0,0);
    check(1,0,4,LIMIT,LIMIT);
    check(0,0,1,-1,-1);
    point(0,0,500,10); assert(!report(data,1));
    point(0,0,50,60); point(1,0,50,70); assert(!report(data,2));
    assert(!report(data,6));
    viewport(1920,1080);
    assert(top==25 && height==270 && left==0 && width==480);
    flip_x=1; flip_y=0;
    point(0,0,25,479); check(1,1,0,0,0); check(0,0,1,-1,-1);
    puts("PASS corners, tap, drag, release, margins, five contacts, reordered IDs, malformed data, rotation, resize");
    test_gestures();
    if (getenv("TEST_TOUCH_X11")) test_x11();
    return 0;
}
