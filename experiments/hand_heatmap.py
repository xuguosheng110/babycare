"""Dependency-free decoder for X5 hand-landmark heatmap output buffers.

Scope: auditable decoding of the raw int8 NHWC heatmap buffers dumped by the
bounded experiments/x5_hand_roi.cpp CLI, using the output properties recorded
in native.json. This module makes no hand-presence, identity, semantic or
quality claims. Scores are raw dequantized heatmap values, not calibrated
probabilities; an all-zero/nonpositive output is decoded without classifying
it as "no hand".

Algorithm attribution: the coarse stride-4 scan (max_value initialized to 0),
the strictly-increasing up/down/left/right neighborhood ascent, and the
quarter-pixel adjustment (+0.25 if difference > 0 else -0.25, plus 0.5) are
adapted from hand_lmk_output_parser.cpp in the GitHub repository
D-Robotics/hand_lmk_detection at commit
455abc11fb79ebdc0fb2080edb6a1945a226fb23, Copyright (c) 2024 D-Robotics,
licensed under the Apache License,
Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0). The official
tie behavior (strict > comparisons, first/smallest index wins ties), the
nonpositive behavior (max_value stays 0, index stays (0, 0)), and the official
C++ ROI span computation floor(right-left), floor(bottom-top) are preserved.
"""

import math

_STRIDE = 4
_ROWS = 32
_COLS = 32
_NUM_LANDMARKS = 21
_MIN_SHIFT_LEN = 21
_MAX_SHIFT_LEN = 256
_MAX_SHIFT_VALUE = 31
_LAYOUT_NHWC = 0
_TENSOR_TYPE_S8 = 8
_QUANTI_TYPE_SHIFT = 1


def _fail(message):
    raise ValueError(message)


def _as_int(value, name):
    # Bools are rejected: they must not masquerade as integers.
    if isinstance(value, bool) or not isinstance(value, int):
        _fail("%s must be an int, got %s" % (name, type(value).__name__))
    return value


_INT32_MAX = 2147483647


def _as_finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail("%s must be a finite real number, got %s" % (name, type(value).__name__))
    # Guard BEFORE float(value): huge Python ints (and infinities) would
    # otherwise convert fine or raise OverflowError; the native hbDNNRoi ABI
    # uses int32 coordinates, so reject anything beyond signed32 range here.
    if abs(value) > _INT32_MAX:
        _fail("%s magnitude must not exceed %d (int32 ABI)" % (name, _INT32_MAX))
    result = float(value)
    if not math.isfinite(result):
        _fail("%s must be finite" % name)
    return result


def _as_shape(value, name):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        _fail("%s must be a 4 element list/tuple" % name)
    return [_as_int(v, "%s[%d]" % (name, i)) for i, v in enumerate(value)]


def decode_heatmap(data, metadata):
    """Decode one aligned int8 NHWC heatmap buffer into 21 landmark dicts.

    data: bytes of length equal to the aligned shape product (== output_bytes).
    metadata: dict with valid_shape, aligned_shape, layout, tensor_type,
    quanti_type, shift, output_bytes and roi ([left, top, right, bottom]).

    Returns {"landmarks": [{"x", "y", "score"} x 21],
             "semantic_quality_validated": False, "subject_verified": False}.
    Raises ValueError for anything unsupported. ROI coordinates and spans are
    constrained to signed32 representable positive spans.
    """
    if not isinstance(data, bytes):
        _fail("data must be bytes, got %s" % type(data).__name__)
    if not isinstance(metadata, dict):
        _fail("metadata must be a dict, got %s" % type(metadata).__name__)

    layout = _as_int(metadata.get("layout"), "layout")
    if layout != _LAYOUT_NHWC:
        _fail("unsupported layout %d (only NHWC/0)" % layout)
    tensor_type = _as_int(metadata.get("tensor_type"), "tensor_type")
    if tensor_type != _TENSOR_TYPE_S8:
        _fail("unsupported tensor_type %d (only int8/8)" % tensor_type)
    quanti_type = _as_int(metadata.get("quanti_type"), "quanti_type")
    if quanti_type != _QUANTI_TYPE_SHIFT:
        _fail("unsupported quanti_type %d (only SHIFT/1)" % quanti_type)

    valid_shape = _as_shape(metadata.get("valid_shape"), "valid_shape")
    if valid_shape != [1, _ROWS, _COLS, _NUM_LANDMARKS]:
        _fail("unsupported valid_shape %r (only [1, 32, 32, 21])" % (valid_shape,))
    aligned_shape = _as_shape(metadata.get("aligned_shape"), "aligned_shape")
    if aligned_shape[:3] != [1, _ROWS, _COLS]:
        _fail("unsupported aligned_shape %r (only [1, 32, 32, C])" % (aligned_shape,))
    channels = aligned_shape[3]
    if channels < _NUM_LANDMARKS or channels > _MAX_SHIFT_LEN:
        _fail("unsupported aligned channel count %d (need 21..256)" % channels)

    shift = metadata.get("shift")
    if not isinstance(shift, (list, tuple)):
        _fail("shift must be a list/tuple for quanti_type SHIFT")
    if len(shift) < _MIN_SHIFT_LEN or len(shift) > _MAX_SHIFT_LEN:
        _fail("shift length %d out of range 21..256" % len(shift))
    shifts = []
    for i, s in enumerate(shift):
        s = _as_int(s, "shift[%d]" % i)
        if s < 0 or s > _MAX_SHIFT_VALUE:
            _fail("shift[%d]=%d out of range 0..31" % (i, s))
        shifts.append(s)

    expected_bytes = channels * _ROWS * _COLS
    output_bytes = _as_int(metadata.get("output_bytes"), "output_bytes")
    if output_bytes != expected_bytes:
        _fail("output_bytes %d != aligned product %d" % (output_bytes, expected_bytes))
    if len(data) != expected_bytes:
        _fail("buffer length %d != aligned product %d" % (len(data), expected_bytes))

    roi = metadata.get("roi")
    if not isinstance(roi, (list, tuple)) or len(roi) != 4:
        _fail("roi must be a 4 element list [left, top, right, bottom]")
    left, top, right, bottom = (
        _as_finite(v, "roi[%d]" % i) for i, v in enumerate(roi)
    )
    if right <= left or bottom <= top:
        _fail("roi must satisfy right>left and bottom>top")
    span_width = right - left
    span_height = bottom - top
    # Finite-but-extreme coordinates can overflow the spans to inf; reject.
    if not (math.isfinite(span_width) and math.isfinite(span_height)):
        _fail("roi spans must be finite")
    # The official C++ converts floor(span) to int; spans must stay within
    # signed32 so the native hbDNNRoi int32 ABI cannot overflow.
    if span_width > _INT32_MAX or span_height > _INT32_MAX:
        _fail("roi spans must not exceed %d (int32 ABI)" % _INT32_MAX)
    if span_width <= 0 or span_height <= 0:
        _fail("roi spans must be positive")
    # Official C++ parser uses floor(right-left), floor(bottom-top).
    box_width = math.floor(span_width)
    box_height = math.floor(span_height)
    if box_width <= 0 or box_height <= 0:
        _fail("roi spans must be >= 1 after flooring")

    # Per-channel dequantization: signed byte / 2**shift[channel].
    scales = [float(1 << shifts[c]) for c in range(_NUM_LANDMARKS)]

    def value(row, col, channel):
        raw = data[(row * _COLS + col) * channels + channel]
        signed = raw - 256 if raw > 127 else raw
        return signed / scales[channel]

    # ratio maps the 0..32 heatmap grid (x stride x 4 x 0.5 offsets) onto the
    # ROI via /32, NOT an inclusive +1 mapping.
    ratio = float(_ROWS * _STRIDE)

    landmarks = []
    for c in range(_NUM_LANDMARKS):
        # Coarse stride-4 scan, max_value initialized to 0 (official parser).
        max_value = 0.0
        max_index = [0, 0]
        for h in range(0, _ROWS, _STRIDE):
            for w in range(0, _COLS, _STRIDE):
                v = value(h, w, c)
                if v > max_value:
                    max_value = v
                    max_index[0] = h
                    max_index[1] = w
        # Strictly increasing up/down/left/right neighborhood ascent. Ties do
        # not move the index; this is a local, not a global, argmax.
        is_max = False
        while not is_max:
            is_max = True
            h = max_index[0]
            w = max_index[1]
            neighbors = []
            if h > 0:
                neighbors.append((h - 1, w))
            if h < _ROWS - 1:
                neighbors.append((h + 1, w))
            if w > 0:
                neighbors.append((h, w - 1))
            if w < _COLS - 1:
                neighbors.append((h, w + 1))
            for nh, nw in neighbors:
                v = value(nh, nw, c)
                if max_value < v:
                    max_value = v
                    max_index[0] = nh
                    max_index[1] = nw
                    is_max = False
        # Quarter-pixel adjustment then +0.5, exactly as the official parser.
        y = float(max_index[0])
        x = float(max_index[1])
        diff_y = 0.0
        diff_x = 0.0
        if 0 < y < _ROWS - 1:
            diff_y = (value(max_index[0] + 1, max_index[1], c)
                      - value(max_index[0] - 1, max_index[1], c))
        if 0 < x < _COLS - 1:
            diff_x = (value(max_index[0], max_index[1] + 1, c)
                      - value(max_index[0], max_index[1] - 1, c))
        y = y + (0.25 if diff_y > 0 else -0.25) + 0.5
        x = x + (0.25 if diff_x > 0 else -0.25) + 0.5
        y = y * _STRIDE
        x = x * _STRIDE
        y = y * box_height / ratio + top
        x = x * box_width / ratio + left
        landmarks.append({"x": x, "y": y, "score": max_value})

    return {
        "landmarks": landmarks,
        "semantic_quality_validated": False,
        "subject_verified": False,
    }
