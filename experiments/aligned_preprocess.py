"""Explicit geometry/color controls for the pinned RDK YOLO26 preprocessor."""


def geometry(width, height, size=640):
    if min(width,height,size)<=0 or size%2:
        raise ValueError('Positive dimensions and an even target are required')
    scale=min(size/width,size/height)
    rw,rh=int(width*scale),int(height*scale)
    return {'resized_wh':(rw,rh),'left':(size-rw)//2,'top':(size-rh)//2,'scale':scale}


def restore_box(box, width, height, size=640):
    g=geometry(width,height,size)
    # Mirror the upstream inverse (floating padding) and boundary clamp.
    left,top=(size-width*g['scale'])/2,(size-height*g['scale'])/2
    return [min(width,max(0,(box[0]-left)/g['scale'])),min(height,max(0,(box[1]-top)/g['scale'])),
            min(width,max(0,(box[2]-left)/g['scale'])),min(height,max(0,(box[3]-top)/g['scale']))]


def prepare(image, padding=127, roundtrip=False, size=640):
    import cv2
    import numpy as np
    h,w=image.shape[:2]
    g=geometry(w,h,size)
    rw,rh=g['resized_wh']
    resized=cv2.resize(image,(rw,rh))
    padded=cv2.copyMakeBorder(resized,g['top'],size-rh-g['top'],g['left'],size-rw-g['left'],
                             cv2.BORDER_CONSTANT,value=(padding,)*3)
    planar=cv2.cvtColor(padded,cv2.COLOR_BGR2YUV_I420).reshape(-1)
    area=size*size
    uv=np.stack([planar[area:area+area//4],planar[area+area//4:]],axis=-1)
    nv12=np.concatenate([planar[:area],uv.reshape(-1)])
    result=cv2.cvtColor(nv12.reshape(size*3//2,size),cv2.COLOR_YUV2BGR_NV12) if roundtrip else padded
    return result,nv12
