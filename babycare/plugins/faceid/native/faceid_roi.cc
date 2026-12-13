// faceID.hbm is a "resizer" model: hbDNNInfer refuses it, only hbDNNRoiInfer
// works. This tiny C ABI runs N ROIs of one NV12 image in a single task and
// returns dequantised float features. Loaded from Python via ctypes.
//
//   g++ -O2 -shared -fPIC faceid_roi.cc -o libfaceid_roi.so -ldnn
#include <dnn/hb_dnn.h>
#include <dnn/hb_sys.h>
#include <cmath>
#include <cstring>
#include <mutex>
#include <vector>

struct Ctx {
  hbPackedDNNHandle_t pk;
  hbDNNHandle_t h;
  hbDNNTensorProperties inp, outp;
  int dim;
  std::mutex mu;
  hbSysMem y{}, uv{};
  int ycap = 0;
  hbSysMem out{};              // output[0] holds all ROIs back to back
  int ocap = 0;
};

extern "C" {

void *fr_open(const char *model, int *dim_out) {
  Ctx *c = new Ctx();
  const char *m = model;
  if (hbDNNInitializeFromFiles(&c->pk, &m, 1)) { delete c; return nullptr; }
  const char **names; int n;
  if (hbDNNGetModelNameList(&names, &n, c->pk) || hbDNNGetModelHandle(&c->h, c->pk, names[0])) {
    hbDNNRelease(c->pk); delete c; return nullptr;
  }
  hbDNNGetInputTensorProperties(&c->inp, c->h, 0);
  hbDNNGetOutputTensorProperties(&c->outp, c->h, 0);
  int d = 1;
  for (int i = 0; i < c->outp.validShape.numDimensions; i++) d *= c->outp.validShape.dimensionSize[i];
  c->dim = d;
  if (dim_out) *dim_out = d;
  return c;
}

static int ensure(Ctx *c, int W, int H, int nr) {
  int need = W * H;
  if (need > c->ycap) {
    if (c->ycap) { hbSysFreeMem(&c->y); hbSysFreeMem(&c->uv); }
    if (hbSysAllocCachedMem(&c->y, need) || hbSysAllocCachedMem(&c->uv, need / 2)) return -1;
    c->ycap = need;
  }
  if (nr > c->ocap) {
    if (c->ocap) hbSysFreeMem(&c->out);
    if (hbSysAllocCachedMem(&c->out, c->outp.alignedByteSize * nr)) return -2;
    c->ocap = nr;
  }
  return 0;
}

// nv12: W*H*3/2 bytes; rois: nr*4 ints (l,t,r,b inclusive); feats: nr*dim floats
int fr_embed(void *ctx, const unsigned char *nv12, int W, int H, const int *rois, int nr, float *feats) {
  Ctx *c = (Ctx *)ctx;
  std::lock_guard<std::mutex> g(c->mu);
  if (int e = ensure(c, W, H, nr)) return e;
  memcpy(c->y.virAddr, nv12, W * H);
  memcpy(c->uv.virAddr, nv12 + W * H, W * H / 2);
  hbSysFlushMem(&c->y, HB_SYS_MEM_CACHE_CLEAN);
  hbSysFlushMem(&c->uv, HB_SYS_MEM_CACHE_CLEAN);
  hbDNNTensor in{};
  in.sysMem[0] = c->y; in.sysMem[1] = c->uv;
  in.properties = c->inp;
  in.properties.tensorType = HB_DNN_IMG_TYPE_NV12_SEPARATE;
  in.properties.tensorLayout = HB_DNN_LAYOUT_NCHW;
  int v[4] = {1, 3, H, W};
  memcpy(in.properties.validShape.dimensionSize, v, sizeof v);
  in.properties.validShape.numDimensions = 4;
  in.properties.alignedShape = in.properties.validShape;
  std::vector<hbDNNTensor> ins(nr, in);
  hbDNNTensor ot{};
  ot.properties = c->outp;
  ot.sysMem[0] = c->out;
  std::vector<hbDNNRoi> rr(nr);
  for (int i = 0; i < nr; i++) {
    rr[i] = {rois[4 * i], rois[4 * i + 1], rois[4 * i + 2], rois[4 * i + 3]};
  }
  hbDNNTensor *op = &ot;
  hbDNNTaskHandle_t task = nullptr;
  hbDNNInferCtrlParam p; HB_DNN_INITIALIZE_INFER_CTRL_PARAM(&p);
  int r = hbDNNRoiInfer(&task, &op, ins.data(), rr.data(), nr, c->h, &p);
  if (r) return r;
  r = hbDNNWaitTaskDone(task, 0);
  hbDNNReleaseTask(task);
  if (r) return r;
  const hbDNNTensorProperties &o = c->outp;
  int esz = (o.tensorType == HB_DNN_TENSOR_TYPE_F32 || o.tensorType == HB_DNN_TENSOR_TYPE_S32) ? 4 : 4;
  for (int i = 0; i < nr; i++) {
    if (i == 0) hbSysFlushMem(&c->out, HB_SYS_MEM_CACHE_INVALIDATE);
    const char *base = (const char *)c->out.virAddr + (size_t)i * o.alignedByteSize;
    // (1,C,1,1) NCHW: element k at byte offset k*stride[1]
    int step = o.stride[1] > 0 ? o.stride[1] : esz;
    for (int k = 0; k < c->dim; k++) {
      float x;
      if (o.tensorType == HB_DNN_TENSOR_TYPE_F32) x = *(const float *)(base + k * step);
      else x = (float)*(const int32_t *)(base + k * step);
      if (o.quantiType == SCALE) x *= o.scale.scaleData[o.scale.scaleLen > 1 ? k : 0];
      else if (o.quantiType == SHIFT) x /= (float)(1 << o.shift.shiftData[o.shift.shiftLen > 1 ? k : 0]);
      feats[i * c->dim + k] = x;
    }
  }
  return 0;
}

int fr_info(void *ctx, int *out8) {
  Ctx *c = (Ctx *)ctx;
  out8[0] = c->outp.tensorType; out8[1] = c->outp.quantiType; out8[2] = c->outp.alignedByteSize;
  out8[3] = c->outp.stride[0]; out8[4] = c->outp.stride[1]; out8[5] = c->outp.scale.scaleLen;
  out8[6] = c->inp.tensorType; out8[7] = c->dim;
  return 0;
}

void fr_close(void *ctx) {
  Ctx *c = (Ctx *)ctx;
  if (!c) return;
  if (c->ycap) { hbSysFreeMem(&c->y); hbSysFreeMem(&c->uv); }
  if (c->ocap) hbSysFreeMem(&c->out);
  hbDNNRelease(c->pk);
  delete c;
}
}
