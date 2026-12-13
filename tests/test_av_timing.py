import unittest
from experiments.av_timing import audit_packets

STREAMS = [{'index': 0, 'codec_type': 'video'},
           {'index': 1, 'codec_type': 'audio'}]


def packet(track, pts, duration=.04, dts=None):
    return {'stream_index': track, 'pts_time': str(pts),
            'dts_time': str(pts if dts is None else dts),
            'duration_time': str(duration)}


class PacketTimingTests(unittest.TestCase):
    def test_b_frames_and_negative_audio_priming(self):
        packets = [packet(0, 0, dts=-.08), packet(0, .08, dts=-.04),
                   packet(0, .04, dts=0)]
        packets += [packet(1, t) for t in (-.04, 0, .04, .08)]
        result = audit_packets(STREAMS, packets, require_audio=True)
        self.assertEqual(result['status'], 'passed')
        self.assertFalse(result['physical_sync_validated'])

    def test_missing_audio_is_not_a_valid_av_sample(self):
        result = audit_packets(STREAMS[:1], [packet(0, 0)], require_audio=True)
        self.assertIn('missing_audio', result['issues'])
        self.assertEqual(audit_packets(STREAMS[:1], [packet(0, 0)])['status'], 'passed')

    def test_missing_packets_even_with_declared_audio(self):
        self.assertIn('audio_empty', audit_packets(STREAMS, [packet(0, 0)])['issues'])

    def test_internal_hole_with_matching_endpoints(self):
        packets = [packet(0, t) for t in (0, .04, .08, .12, .16, .20, .24)]
        packets += [packet(1, 0), packet(1, .24)]
        result = audit_packets(STREAMS, packets)
        self.assertIn('audio_presentation_gap', result['issues'])
        self.assertNotIn('av_endpoint_offset', result['issues'])

    def test_order_duplicate_and_overlap(self):
        packets = [packet(0, 0, .3), packet(0, .04, .3, dts=0)]
        result = audit_packets(STREAMS[:1], packets)
        self.assertIn('video_nonincreasing_dts', result['issues'])
        self.assertIn('video_presentation_overlap', result['issues'])

    def test_offset_is_signed_and_not_hidden_by_duration(self):
        result = audit_packets(STREAMS, [packet(0, 0), packet(1, .2)])
        self.assertIn('av_endpoint_offset', result['issues'])
        self.assertAlmostEqual(result['endpoint_offsets']['start_audio_minus_video_s'], .2)

    def test_invalid_timestamp_fails_closed(self):
        for field in ('pts_time', 'dts_time', 'duration_time'):
            for value in ('N/A', 'nan', 'inf', None, True):
                p = packet(0, 0)
                p[field] = value
                with self.subTest(field=field, value=value):
                    self.assertEqual(audit_packets(STREAMS[:1], [p])['status'], 'failed')
        p = packet(0, 0, 0)
        self.assertEqual(audit_packets(STREAMS[:1], [p])['status'], 'failed')

    def test_tolerance_validation(self):
        for value in (-1, 'nan', True):
            with self.assertRaises(ValueError):
                audit_packets([], [], tolerance_s=value)
