"""Local YOLO26M person observations from the single capture's completed chunks.

This is generic person detection, never baby identity or verified absence.
Pixels remain in process memory. The caller owns source progression, deadlines
and any recording policy; an empty candidate alone must not stop recording.
"""
import hashlib
import importlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time


MODEL_SHA256 = '5c727aa1ba6adee75fd802d7d05845b77c987df9ec3b907b98a9d0dbffb56269'
MANIFEST_SHA256 = '0895ed5b5fd0800f90d40737e09ecb30e81c1c6d248fb2ad4c4a919111421e6b'
MODEL_SOURCE = 'samples/vision/ultralytics_yolo26/runtime/python/yolo26_det.py'
REQUIRED_FILE_SHA256S = {
    MODEL_SOURCE: '038cb791a774ab3303a4dc12abdda70566bebdf2a2e6056f496efec61940e5d8',
    'utils/py_utils/preprocess.py': '63c2bd0c64fb7d7f397e00d8b631d0437aef8817759f46e5b4633db5b8eb06f4',
    'utils/py_utils/postprocess.py': '3f007c21e8b5b2b6e27d90f88e7150cf5f8129d31dbe7762b1321cb6b0688646',
    'LICENSE': '43070e2d4e532684de521b885f385d0841030efa2b1a20bafb76133a5e1379c1',
}
REQUIRED_SOURCES = set(REQUIRED_FILE_SHA256S)


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def verify_assets(settings):
    """Reject unpinned or changed executable/model assets before importing BPU."""
    if settings.get('expected_model_sha256') != MODEL_SHA256:
        raise ValueError('Only the verified YOLO26M assets are supported')
    use_direct_pins = settings.get('source_manifest') is None and settings.get('expected_manifest_sha256') is None
    if not use_direct_pins and settings.get('expected_manifest_sha256') != MANIFEST_SHA256:
        raise ValueError('Only the verified YOLO26M assets are supported')
    model = Path(settings['model_path'])
    root = Path(settings['upstream_root']).resolve(strict=True)
    if model.is_symlink() or not model.is_file():
        raise ValueError('Regular pinned assets required')
    if _sha(model) != MODEL_SHA256:
        raise ValueError('Pinned asset hash mismatch')
    if use_direct_pins:
        entries = [{'path': k, 'sha256': v} for k, v in REQUIRED_FILE_SHA256S.items()]
    else:
        manifest = Path(settings['source_manifest'])
        if manifest.is_symlink() or not manifest.is_file():
            raise ValueError('Regular pinned assets required')
        if _sha(manifest) != MANIFEST_SHA256:
            raise ValueError('Pinned asset hash mismatch')
        entries = json.loads(manifest.read_text())['files']
        if {entry['path'] for entry in entries} != REQUIRED_SOURCES:
            raise ValueError('Unexpected upstream manifest')
    for entry in entries:
        source = root / entry['path']
        if source.is_symlink() or not source.resolve().is_relative_to(root) or _sha(source) != entry['sha256']:
            raise ValueError('Upstream source hash mismatch')
    return model.resolve(), root


def _source_metadata(source):
    if source is None:
        return {}
    if not isinstance(source, dict):
        raise ValueError('Invalid source metadata')
    epoch, sequence = source.get('epoch'), source.get('sequence')
    if not isinstance(epoch, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', epoch):
        raise ValueError('Invalid source epoch')
    if type(sequence) is not int or sequence < 0:
        raise ValueError('Invalid source sequence')
    start, end = source.get('start_pts'), source.get('end_pts')
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (start, end)) or not 0 <= start < end:
        raise ValueError('Invalid source interval')
    return {'epoch': epoch, 'sequence': sequence, 'start_pts': start, 'end_pts': end}


class PersonDetector:
    def __init__(self, predictor, *, source_root, width=1280, height=720, flexible_resolution=False):
        import numpy as np
        self.np = np
        self.predictor = predictor
        self.source_root = Path(source_root).resolve()
        if type(width) is not int or type(height) is not int or not (16 <= width <= 3840 and 16 <= height <= 2160):
            raise ValueError('Invalid frame dimensions')
        self.width, self.height = width, height
        self.flexible_resolution = bool(flexible_resolution)
        self.previous_border = None
        self.motion_hold = 0
        self.last_epoch = None

    @classmethod
    def from_settings(cls, settings):
        model_path, root = verify_assets(settings)
        module_dir = root / Path(MODEL_SOURCE).parent
        sys.path.insert(0, str(root))
        sys.path.insert(0, str(module_dir))
        module = importlib.import_module('yolo26_det')
        if Path(module.__file__).resolve() != root / MODEL_SOURCE:
            raise ValueError('Unexpected model adapter import')
        import cv2
        cv2.setNumThreads(1)
        model = module.YOLO26Detect(module.YOLO26Config(
            str(model_path), score_thres=0.25, nms_thres=0.7, resize_type=1))
        return cls(model.predict, source_root=settings['source_root'],
                   width=settings.get('expected_width', 1280), height=settings.get('expected_height', 720),
                   flexible_resolution=settings.get('flexible_resolution', False))

    def _result(self, reason, source=None):
        return {'decision': 'unknown', 'state': 'unknown', 'reason': reason,
                'healthy': False, 'camera_stable': False, 'frames': 0,
                'person_frames': 0, 'person_detections': 0, 'quality_failures': {},
                'model_sha256': MODEL_SHA256, 'backend': 'x5_bpu_hbm_runtime',
                'sample_fps': 3, 'resize': 'official_letterbox',
                'source': _source_metadata(source), 'source_freshness_verified': False,
                'baby_identity_verified': False, 'absence_verified': False,
                'semantic_quality_validated': False}

    def _quality(self, frame):
        np = self.np
        if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
            return 'invalid_frame', None
        fh, fw = frame.shape[:2]
        if self.flexible_resolution:
            if not (16 <= fw <= 3840 and 16 <= fh <= 2160):
                return 'invalid_frame', None
            if (fw, fh) != (self.width, self.height):
                self.width, self.height = fw, fh
                self.previous_border = None
        elif (fh, fw) != (self.height, self.width):
            return 'invalid_frame', None
        gray = frame[::max(1, fh // 36), ::max(1, fw // 64)].astype(np.float32).mean(axis=2)
        if float(gray.mean()) < 18 or float(np.mean(gray < 12)) > .90:
            return 'dark_frame', None
        if float(gray.mean()) > 242 or float(np.mean(gray > 245)) > .90:
            return 'washed_out_frame', None
        if float(gray.std()) < 4:
            return 'low_texture_frame', None
        # Coarse outer-border change detects camera/scene movement conservatively;
        # identical healthy pixels are legitimate and are not a frozen-stream test.
        border = np.concatenate((gray[:3].ravel(), gray[-3:].ravel(),
                                 gray[3:-3, :3].ravel(), gray[3:-3, -3:].ravel()))
        return None, border

    def _persons(self, prediction):
        np = self.np
        if not isinstance(prediction, (tuple, list)) or len(prediction) != 3:
            raise ValueError('Malformed model output')
        boxes, scores, classes = [np.asarray(value) for value in prediction]
        if boxes.ndim != 2 or boxes.shape[1] != 4 or scores.shape != (len(boxes),) or classes.shape != scores.shape or len(boxes) > 10000:
            raise ValueError('Malformed detection dimensions')
        if not all(np.isfinite(value).all() for value in (boxes, scores, classes)):
            raise ValueError('Nonfinite model output')
        if np.any((scores < 0) | (scores > 1)) or np.any((classes < 0) | (classes >= 80) | (classes != np.floor(classes))):
            raise ValueError('Invalid detection values')
        if np.any(boxes[:, 2] <= boxes[:, 0]) or np.any(boxes[:, 3] <= boxes[:, 1]):
            raise ValueError('Degenerate detection boxes')
        return int(np.sum((classes == 0) & (scores >= .25)))

    def analyze_frames(self, frames, *, source=None):
        """At most 12 full-resolution, 3fps samples; returns no pixels or boxes."""
        result = self._result('no_frames', source)
        epoch = result['source'].get('epoch')
        if epoch != self.last_epoch:
            self.previous_border, self.motion_hold, self.last_epoch = None, 0, epoch
        baseline_missing = self.previous_border is None
        motion = False
        held = self.motion_hold > 0
        started = time.monotonic()
        for frame in frames:
            result['frames'] += 1
            if result['frames'] > 12:
                result['quality_failures']['frame_budget'] = 1
                break
            quality, border = self._quality(frame)
            if quality:
                result['quality_failures'][quality] = result['quality_failures'].get(quality, 0) + 1
                continue
            if self.previous_border is not None:
                delta = self.np.abs(border - self.previous_border)
                motion |= bool(float(delta.mean()) > 12 or float(self.np.mean(delta > 20)) > .25)
            self.previous_border = border
            try:
                count = self._persons(self.predictor(frame))
            except Exception:
                result['quality_failures']['inference_failed'] = result['quality_failures'].get('inference_failed', 0) + 1
                continue
            result['person_frames'] += bool(count)
            result['person_detections'] += count
        if motion:
            self.motion_hold = 2
        elif self.motion_hold:
            self.motion_hold -= 1
        healthy = result['frames'] >= 3 and not result['quality_failures']
        stable = not (motion or held or baseline_missing)
        result.update(healthy=healthy, camera_stable=stable, elapsed_s=round(time.monotonic()-started, 6))
        if result['person_frames']:
            result.update(decision='present', state='present', reason='generic_person_detected')
        elif healthy and stable:
            result.update(decision='empty', state='empty_candidate', reason='no_person_in_healthy_samples')
        else:
            reason = (next(iter(result['quality_failures'])) if result['quality_failures'] else
                      'camera_or_scene_motion' if motion or held else
                      'camera_stability_warmup' if baseline_missing else 'insufficient_frames')
            result['reason'] = reason
        return result

    def analyze_chunk(self, path, *, source=None):
        """Decode a regular completed local chunk; never opens a camera or URL."""
        started = time.monotonic()
        result = self._result('decode_failed', source)
        chunk = Path(path)
        try:
            if chunk.is_symlink() or not chunk.resolve().is_relative_to(self.source_root) or not chunk.is_file():
                raise ValueError('Untrusted chunk path')
            if chunk.suffix.lower() not in ('.ts', '.mp4') or not 0 < chunk.stat().st_size <= 64 * 1024 * 1024:
                raise ValueError('Invalid chunk')
            probe = subprocess.run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file,pipe',
                                    '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                                    '-of', 'json', str(chunk)], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, timeout=2, check=True)
            streams = json.loads(probe.stdout).get('streams', [])
            if len(streams) != 1 or streams[0].get('width') != self.width or streams[0].get('height') != self.height:
                raise ValueError('Unexpected source dimensions')
            # A fixed frame cap bounds raw pipe memory; the outer worker also
            # enforces a total deadline and rejects stale source generations.
            process = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                                      '-threads', '1', '-filter_threads', '1',
                                      '-protocol_whitelist', 'file,pipe', '-i', str(chunk),
                                      '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', 'fps=3',
                                      '-frames:v', '13', '-pix_fmt', 'bgr24', '-f', 'rawvideo', 'pipe:1'],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=True)
            frame_bytes = self.width * self.height * 3
            count, tail = divmod(len(process.stdout), frame_bytes)
            if tail or not 3 <= count <= 12:
                raise ValueError('Incomplete or over-budget frames')
            frames = self.np.frombuffer(process.stdout, dtype=self.np.uint8).reshape(count, self.height, self.width, 3)
            result = self.analyze_frames(frames, source=source)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            self.previous_border, self.motion_hold = None, 2
            result['reason'] = 'decode_failed_or_untrusted_chunk'
        result['elapsed_s'] = round(time.monotonic()-started, 6)
        return result
