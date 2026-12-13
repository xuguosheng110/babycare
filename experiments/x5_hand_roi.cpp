// Bounded synthetic ROI API check and bounded official-size NV12 example run;
// not a hand detector or production adapter. No decoding happens here.
#include <dnn/hb_dnn.h>
#include <cerrno>
#include <chrono>
#include <climits>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

static void check(int code, const char* stage) {
  if (code) throw std::runtime_error(std::string(stage)+":"+std::to_string(code));
}

// Fixed official public NV12 example geometry: width 960, height 544.
static const int kImageWidth = 960;
static const int kImageHeight = 544;
static const size_t kNv12Bytes =
    static_cast<size_t>(kImageWidth) * static_cast<size_t>(kImageHeight) * 3 / 2;

// Strict integer parse: the whole argument must be exactly one integer.
static int parse_int_strict(const char* text, const char* what) {
  if (!text || !*text) throw std::runtime_error(std::string(what)+":empty");
  errno = 0;
  char* end = nullptr;
  const long value = std::strtol(text, &end, 10);
  if (errno != 0 || end == text || *end != '\0' || value < INT_MIN || value > INT_MAX)
    throw std::runtime_error(std::string(what)+":not_an_integer");
  return static_cast<int>(value);
}

// Serialize output tensor properties as JSON integers/arrays (valid JSON only).
static void append_output_props(std::ostream& os, const hbDNNTensorProperties& props) {
  if (props.validShape.numDimensions != 4 || props.alignedShape.numDimensions != 4)
    throw std::runtime_error("unexpected_output_dimensions");
  os << "\"output_props\":{\"valid_shape\":[";
  for (int i = 0; i < 4; i++) {
    if (i) os << ',';
    os << props.validShape.dimensionSize[i];
  }
  os << "],\"aligned_shape\":[";
  for (int i = 0; i < 4; i++) {
    if (i) os << ',';
    os << props.alignedShape.dimensionSize[i];
  }
  os << "],\"layout\":" << static_cast<int>(props.tensorLayout)
     << ",\"tensor_type\":" << static_cast<int>(props.tensorType)
     << ",\"quanti_type\":" << static_cast<int>(props.quantiType);
  if (static_cast<int>(props.quantiType) == static_cast<int>(SHIFT)) {
    const int len = static_cast<int>(props.shift.shiftLen);
    if (len < 0 || len > 256) throw std::runtime_error("shift_len_out_of_range");
    if (len > 0 && props.shift.shiftData == nullptr)
      throw std::runtime_error("shift_data_null");
    os << ",\"shift\":[";
    for (int i = 0; i < len; i++) {
      if (i) os << ',';
      os << static_cast<int>(props.shift.shiftData[i]);
    }
    os << "]";
  }
  os << "}";
}

int main(int argc, char** argv) {
  // grey128 mode: model output_dir (3 args). NV12 example mode: model
  // output_dir nv12_file left top right bottom (7 args; argc==8).
  if (argc != 3 && argc != 8) return 2;  // Wrapper pins hash.
  hbPackedDNNHandle_t packed=nullptr;
  hbDNNTensor input{}, output{};
  hbDNNTaskHandle_t task=nullptr;
  bool task_done=true;
  int result=1;
  // NV12 mode state; arguments and full file size are validated BEFORE model
  // load so empty/invalid args fail before any inference.
  const bool nv12_mode=(argc==8);
  int roi_left=0, roi_top=0, roi_right=127, roi_bottom=127;
  std::vector<char> nv12;
  try {
    for(int i=1;i<argc;i++)
      if(!argv[i] || !argv[i][0]) throw std::runtime_error("empty_argument");
    if(nv12_mode) {
      roi_left=parse_int_strict(argv[4],"roi_left");
      roi_top=parse_int_strict(argv[5],"roi_top");
      roi_right=parse_int_strict(argv[6],"roi_right");
      roi_bottom=parse_int_strict(argv[7],"roi_bottom");
      if(roi_left%2!=0 || roi_top%2!=0) throw std::runtime_error("roi_left_top_must_be_even");
      if(roi_right%2==0 || roi_bottom%2==0) throw std::runtime_error("roi_right_bottom_must_be_odd");
      if(roi_left<0 || roi_left>=roi_right || roi_right>=kImageWidth)
        throw std::runtime_error("roi_horizontal_range");
      if(roi_top<0 || roi_top>=roi_bottom || roi_bottom>=kImageHeight)
        throw std::runtime_error("roi_vertical_range");
      std::ifstream nv12_file(argv[3],std::ios::binary|std::ios::ate);
      if(!nv12_file) throw std::runtime_error("open_nv12");
      // Exactly 960*544*3/2 bytes; reject truncated or extra bytes.
      if(nv12_file.tellg()!=static_cast<std::streamoff>(kNv12Bytes))
        throw std::runtime_error("nv12_size");
      nv12_file.seekg(0,std::ios::beg);
      nv12.resize(kNv12Bytes);
      if(!nv12_file.read(nv12.data(),static_cast<std::streamsize>(kNv12Bytes)))
        throw std::runtime_error("read_nv12");
    }
    const char* filename=argv[1];
    check(hbDNNInitializeFromFiles(&packed,&filename,1),"load");
    const char** names=nullptr; int count=0;
    check(hbDNNGetModelNameList(&names,&count,packed),"names");
    if (count!=1) throw std::runtime_error("model_count");
    hbDNNHandle_t model=nullptr;
    check(hbDNNGetModelHandle(&model,packed,names[0]),"handle");
    check(hbDNNGetInputCount(&count,model),"inputs");
    if(count!=1) throw std::runtime_error("input_count");
    check(hbDNNGetOutputCount(&count,model),"outputs");
    if(count!=1) throw std::runtime_error("output_count");
    check(hbDNNGetInputTensorProperties(&input.properties,model,0),"input_spec");
    check(hbDNNGetOutputTensorProperties(&output.properties,model,0),"output_spec");
    auto& p=input.properties;
    if(p.tensorType!=HB_DNN_IMG_TYPE_NV12_SEPARATE || p.tensorLayout!=HB_DNN_LAYOUT_NCHW ||
       p.validShape.numDimensions!=4 || p.validShape.dimensionSize[0]!=1 ||
       p.validShape.dimensionSize[1]!=3 || p.validShape.dimensionSize[2]!=128 ||
       p.validShape.dimensionSize[3]!=128 || p.alignedShape.dimensionSize[3]!=128)
      throw std::runtime_error("unexpected_input");
    if(output.properties.alignedByteSize<=0 || output.properties.alignedByteSize>1024*1024)
      throw std::runtime_error("unexpected_output_bytes");
    // Model metadata was still validated as 128x128 above. Fixed width 960,
    // height 544: adjust input valid/aligned NCHW H/W and allocations to the
    // image size.
    int input_width=128, input_height=128;
    if(nv12_mode) {
      input_width=kImageWidth;
      input_height=kImageHeight;
      p.validShape.dimensionSize[2]=input_height;
      p.validShape.dimensionSize[3]=input_width;
      p.alignedShape.dimensionSize[2]=input_height;
      p.alignedShape.dimensionSize[3]=input_width;
    }
    const size_t y_bytes=static_cast<size_t>(input_width)*static_cast<size_t>(input_height);
    const size_t uv_bytes=y_bytes/2;
    check(hbSysAllocCachedMem(&input.sysMem[0],y_bytes),"allocate_y");
    check(hbSysAllocCachedMem(&input.sysMem[1],uv_bytes),"allocate_uv");
    check(hbSysAllocCachedMem(&output.sysMem[0],output.properties.alignedByteSize),"allocate_output");
    if(nv12_mode) {
      // Copy the Y and interleaved UV planes from the validated file buffer;
      // no reinterpretation of pixel data.
      std::memcpy(input.sysMem[0].virAddr,nv12.data(),y_bytes);
      std::memcpy(input.sysMem[1].virAddr,nv12.data()+y_bytes,uv_bytes);
      nv12.clear();
      nv12.shrink_to_fit();
      for(int i=0;i<2;i++)
        check(hbSysFlushMem(&input.sysMem[i],HB_SYS_MEM_CACHE_CLEAN),"flush_input");
    } else {
      for(int i=0;i<2;i++) {
        std::memset(input.sysMem[i].virAddr,128,input.sysMem[i].memSize);
        check(hbSysFlushMem(&input.sysMem[i],HB_SYS_MEM_CACHE_CLEAN),"flush_input");
      }
    }
    std::ofstream report(std::string(argv[2])+"/native.json");
    if(!report) throw std::runtime_error("open_report");
    report << "{\"api\":\"hbDNNRoiInfer\",\"mode\":\"" << (nv12_mode?"nv12_960x544":"grey128")
           << "\",\"roi\":[" << roi_left << ',' << roi_top << ',' << roi_right << ',' << roi_bottom
           << "],\"input_width\":" << input_width << ",\"input_height\":" << input_height
           << ",\"output_bytes\":" << output.properties.alignedByteSize << ',';
    append_output_props(report,output.properties);
    report << ",\"elapsed_ms\":[";
    for(int i=0;i<3;i++) {
      std::memset(output.sysMem[0].virAddr,0,output.sysMem[0].memSize);
      check(hbSysFlushMem(&output.sysMem[0],HB_SYS_MEM_CACHE_CLEAN),"flush_output");
      hbDNNRoi roi{roi_left,roi_top,roi_right,roi_bottom};
      hbDNNInferCtrlParam ctrl{}; HB_DNN_INITIALIZE_INFER_CTRL_PARAM(&ctrl);
      auto start=std::chrono::steady_clock::now();
      hbDNNTensor* output_ptr=&output;
      task_done=false;
      check(hbDNNRoiInfer(&task,&output_ptr,&input,&roi,1,model,&ctrl),"roi_infer");
      check(hbDNNWaitTaskDone(task,5000),"wait");
      task_done=true;
      double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
      check(hbSysFlushMem(&output.sysMem[0],HB_SYS_MEM_CACHE_INVALIDATE),"invalidate_output");
      std::ofstream bytes(std::string(argv[2])+"/output-"+std::to_string(i)+".bin",std::ios::binary);
      bytes.write(static_cast<char*>(output.sysMem[0].virAddr),output.properties.alignedByteSize);
      if(!bytes) throw std::runtime_error("write_output");
      if(i) report << ',';
      report << ms;
      check(hbDNNReleaseTask(task),"release_task"); task=nullptr;
    }
    report << "],\"successful_invocations\":3,\"semantic_quality_validated\":false}\n";
    report.close();
    if(!report) throw std::runtime_error("write_report");
    result=0;
  } catch(const std::exception& error) { std::cerr << error.what() << '\n'; }
  if(task) hbDNNReleaseTask(task);
  // Do not free buffers while an unsuccessful wait may leave hardware using them.
  if(!task_done && task) return result;
  for(auto& mem:input.sysMem) if(mem.virAddr) hbSysFreeMem(&mem);
  for(auto& mem:output.sysMem) if(mem.virAddr) hbSysFreeMem(&mem);
  if(packed) hbDNNRelease(packed);
  return result;
}
