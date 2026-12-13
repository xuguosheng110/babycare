"""Clock attribution uses metadata; the only media fixture is generated sine AAC."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from experiments.audio_clock_audit import analyze_clock, inspect_clock


def clock_info(*, count=7, stride=1024, duration=None, frame_alias=False):
    """Synthetic 48 kHz AAC metadata with stable, unique packet positions."""
    if duration is None:
        duration = stride
    entries = []
    for index in range(count):
        pts = index * stride
        pos = str(1000 + index * 100)
        entries.append({'type': 'packet', 'pts': pts, 'dts': pts,
                        'duration': duration, 'pos': pos})
        entries.append({'type': 'frame',
                        'pkt_pts' if frame_alias else 'pts': pts,
                        'nb_samples': 1024, 'pkt_pos': pos})
    return {'streams': [{'codec_name': 'aac', 'sample_rate': '48000',
                         'time_base': '1/48000'}],
            'packets_and_frames': entries}


def packets(info):
    return [entry for entry in info['packets_and_frames']
            if entry['type'] == 'packet']


def frames(info):
    return [entry for entry in info['packets_and_frames']
            if entry['type'] == 'frame']


class AudioClockAnalysisTests(unittest.TestCase):
    def test_contiguous_packet_and_decoded_sample_clocks(self):
        result = analyze_clock(clock_info())
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(result['location'], 'no_discontinuity_observed')
        self.assertEqual(result['alignment']['paired_frames'], 7)
        self.assertEqual(result['alignment']['unmatched_frames'], 0)
        self.assertEqual(result['alignment']['ambiguous_frames'], 0)
        for timing in ('packet_timing', 'decoded_timing'):
            self.assertEqual(result[timing]['gap_count_over_1ms'], 0)
            self.assertEqual(result[timing]['overlap_count_over_1ms'], 0)
        self.assertEqual(result['interior']['corroborated_discontinuities'], 0)

    def test_packet_duration_can_hide_decoded_sample_gap(self):
        # Packet durations advance by 1,168 ticks; AAC decodes only 1,024.
        result = analyze_clock(clock_info(stride=1168))
        self.assertEqual(result['packet_timing']['gap_count_over_1ms'], 0)
        self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 6)
        self.assertAlmostEqual(result['decoded_timing']['max_gap_s'], 0.003)
        self.assertEqual(result['location'], 'encoded_timeline')
        self.assertGreater(result['interior']['pairs'], 0)
        self.assertGreater(result['interior']['duration_mismatch_over_1ms'], 0)
        self.assertGreater(result['interior']['corroborated_discontinuities'], 0)

    def test_packet_duration_can_hide_decoded_sample_overlap(self):
        result = analyze_clock(clock_info(stride=880))
        self.assertEqual(result['packet_timing']['overlap_count_over_1ms'], 0)
        self.assertEqual(result['decoded_timing']['overlap_count_over_1ms'], 6)
        self.assertAlmostEqual(result['decoded_timing']['max_overlap_s'], 0.003)
        self.assertEqual(result['location'], 'encoded_timeline')

    def test_timestamp_gap_without_duration_corroboration_is_insufficient(self):
        result = analyze_clock(clock_info(stride=1168, duration=1024))
        self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 6)
        self.assertEqual(result['packet_timing']['gap_count_over_1ms'], 6)
        self.assertEqual(result['interior']['duration_mismatch_over_1ms'], 0)
        self.assertEqual(result['location'], 'insufficient_evidence')

    def test_packet_discontinuity_without_decoded_gap_is_not_clean_evidence(self):
        result = analyze_clock(clock_info(stride=1024, duration=1168))
        self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 0)
        self.assertEqual(result['decoded_timing']['overlap_count_over_1ms'], 0)
        self.assertEqual(result['packet_timing']['overlap_count_over_1ms'], 6)
        self.assertEqual(result['interior']['corroborated_discontinuities'], 0)
        self.assertEqual(result['location'], 'insufficient_evidence')

    def test_ffprobe_44_pkt_pts_alias_is_supported(self):
        canonical = analyze_clock(clock_info(stride=1168))
        legacy = analyze_clock(clock_info(stride=1168, frame_alias=True))
        for key in ('location', 'packet_timing', 'decoded_timing', 'alignment', 'interior'):
            self.assertEqual(legacy[key], canonical[key])

    def test_conflicting_pts_aliases_are_rejected(self):
        info = clock_info()
        frames(info)[2]['pkt_pts'] = frames(info)[2]['pts'] + 1
        with self.assertRaises(ValueError):
            analyze_clock(info)

    def test_matching_pts_aliases_are_accepted(self):
        info = clock_info()
        for frame in frames(info):
            frame['pkt_pts'] = frame['pts']
        self.assertEqual(analyze_clock(info)['location'], 'no_discontinuity_observed')

    def test_one_millisecond_threshold_uses_exact_sample_ticks(self):
        for delta, expected in ((48, 0), (49, 6), (-48, 0), (-49, 6)):
            with self.subTest(delta=delta):
                result = analyze_clock(clock_info(stride=1024 + delta))
                kind = 'gap' if delta > 0 else 'overlap'
                self.assertEqual(result['decoded_timing'][f'{kind}_count_over_1ms'], expected)
                self.assertEqual(result['location'],
                                 'encoded_timeline' if expected else 'no_discontinuity_observed')

    def test_first_and_last_frame_edges_are_not_attributed(self):
        for boundary in ('first', 'last'):
            with self.subTest(boundary=boundary):
                info = clock_info()
                if boundary == 'first':
                    packets(info)[0]['pts'] -= 144
                    packets(info)[0]['dts'] -= 144
                    packets(info)[0]['duration'] += 144
                    frames(info)[0]['pts'] -= 144
                else:
                    packets(info)[-2]['duration'] += 144
                    packets(info)[-1]['pts'] += 144
                    packets(info)[-1]['dts'] += 144
                    frames(info)[-1]['pts'] += 144
                result = analyze_clock(info)
                self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 1)
                self.assertEqual(result['interior']['corroborated_discontinuities'], 0)
                self.assertEqual(result['location'], 'insufficient_evidence')

    def test_packet_or_frame_side_data_excludes_attribution(self):
        for kind in ('packet', 'frame'):
            with self.subTest(kind=kind):
                info = clock_info(stride=1168)
                for entry in info['packets_and_frames']:
                    if entry['type'] == kind:
                        entry['side_data_list'] = [{'side_data_type': 'Skip Samples',
                                                   'skip_samples': 1024}]
                result = analyze_clock(info)
                self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 6)
                self.assertEqual(result['interior']['corroborated_discontinuities'], 0)
                self.assertEqual(result['location'], 'insufficient_evidence')

    def test_missing_positions_do_not_establish_packet_frame_alignment(self):
        info = clock_info(stride=1168)
        for frame in frames(info):
            frame.pop('pkt_pos')
        result = analyze_clock(info)
        self.assertEqual(result['alignment']['paired_frames'], 0)
        self.assertEqual(result['alignment']['unmatched_frames'], 7)
        self.assertEqual(result['location'], 'insufficient_evidence')

    def test_position_match_with_wrong_pts_is_not_paired(self):
        info = clock_info(stride=1168)
        for frame in frames(info):
            frame['pts'] += 1
        result = analyze_clock(info)
        self.assertEqual(result['alignment']['paired_frames'], 0)
        self.assertEqual(result['location'], 'insufficient_evidence')

    def test_repeated_packet_or_frame_positions_are_ambiguous(self):
        for rows in (packets, frames):
            with self.subTest(rows=rows.__name__):
                info = clock_info(stride=1168)
                for row in rows(info):
                    row['pos' if rows is packets else 'pkt_pos'] = '1000'
                result = analyze_clock(info)
                self.assertGreater(result['alignment']['ambiguous_frames'], 0)
                self.assertEqual(result['interior']['corroborated_discontinuities'], 0)
                self.assertEqual(result['location'], 'insufficient_evidence')

    def test_inconsistent_packet_dts_cannot_corroborate_pts_discontinuity(self):
        info = clock_info(stride=1168)
        for index, packet in enumerate(packets(info)):
            packet['dts'] = index * 1024
        result = analyze_clock(info)
        self.assertEqual(result['decoded_timing']['gap_count_over_1ms'], 6)
        self.assertEqual(result['interior']['corroborated_discontinuities'], 0)
        self.assertEqual(result['location'], 'insufficient_evidence')

    def test_repeated_or_rewinding_packet_clock_is_rejected(self):
        for field in ('pts', 'dts'):
            for delta in (0, -1):
                with self.subTest(field=field, delta=delta):
                    info = clock_info()
                    packets(info)[2][field] = packets(info)[1][field] + delta
                    with self.assertRaises(ValueError):
                        analyze_clock(info)

    def test_invalid_stream_clock_is_rejected(self):
        for field, values in (('sample_rate', ('0', '-1', 'bad', '', None)),
                              ('time_base', ('0/1', '1/0', '-1/48000', 'bad', None))):
            for value in values:
                with self.subTest(field=field, value=value):
                    info = clock_info()
                    info['streams'][0][field] = value
                    with self.assertRaises(ValueError):
                        analyze_clock(info)

    def test_missing_frame_pts_is_not_replaced_by_best_effort(self):
        info = clock_info()
        frame = frames(info)[2]
        frame['best_effort_timestamp'] = frame.pop('pts')
        with self.assertRaises(ValueError):
            analyze_clock(info)

    def test_missing_packet_timestamp_is_rejected(self):
        for field in ('pts', 'dts'):
            with self.subTest(field=field):
                info = clock_info()
                packets(info)[2].pop(field)
                with self.assertRaises(ValueError):
                    analyze_clock(info)

    def test_invalid_sample_count_is_rejected(self):
        for value in (0, -1, None, 'bad', 1.5, True):
            with self.subTest(value=value):
                info = clock_info()
                frames(info)[2]['nb_samples'] = value
                with self.assertRaises(ValueError):
                    analyze_clock(info)

    def test_repeated_or_rewinding_frame_pts_is_rejected(self):
        for delta in (0, -1):
            with self.subTest(delta=delta):
                info = clock_info()
                frames(info)[2]['pts'] = frames(info)[1]['pts'] + delta
                with self.assertRaises(ValueError):
                    analyze_clock(info)

    def test_empty_or_missing_frames_are_not_observations(self):
        for info in ({}, {'streams': [], 'packets_and_frames': []}, clock_info(count=0)):
            with self.subTest(info=info), self.assertRaises(ValueError):
                analyze_clock(info)
        info = clock_info()
        info['packets_and_frames'] = packets(info)
        with self.assertRaises(ValueError):
            analyze_clock(info)

    def test_analysis_does_not_mutate_source_metadata(self):
        info = clock_info(stride=1168)
        original = deepcopy(info)
        analyze_clock(info)
        self.assertEqual(info, original)


class AudioClockInspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'synthetic.mp4'
        self.source.write_bytes(b'synthetic test placeholder')

    def run_result(self, *, returncode=0, stdout=None, stderr=''):
        if stdout is None:
            stdout = json.dumps(clock_info())
        return subprocess.CompletedProcess(['ffprobe'], returncode, stdout, stderr.encode())

    def fake_probe(self, completion):
        def run(*args, **kwargs):
            kwargs['stdout'].write(completion.stdout.encode())
            return completion
        return run

    def test_successful_probe_is_time_bounded_and_selects_audio(self):
        with patch('experiments.audio_clock_audit.subprocess.run',
                   side_effect=self.fake_probe(self.run_result())) as run:
            result = inspect_clock(self.source, seconds=2, timeout_s=3)
        self.assertEqual(result['status'], 'observed')
        args, kwargs = run.call_args
        command = args[0]
        self.assertEqual(Path(command[0]).name, 'ffprobe')
        self.assertIn('-read_intervals', command)
        self.assertIn('-show_packets', command)
        self.assertIn('-show_frames', command)
        self.assertEqual(command[command.index('-select_streams') + 1], 'a:0')
        self.assertEqual(kwargs['timeout'], 3)
        self.assertNotIn('-show_data', command)

    def test_timeout_does_not_return_a_timing_claim(self):
        with patch('experiments.audio_clock_audit.subprocess.run',
                   side_effect=subprocess.TimeoutExpired('ffprobe', 1)):
            result = inspect_clock(self.source, timeout_s=1)
        self.assertEqual(result['status'], 'unknown')

    def test_nonzero_stderr_and_malformed_json_do_not_return_observations(self):
        for completion in (self.run_result(returncode=1),
                           self.run_result(stderr='decoder warning'),
                           self.run_result(stdout='{'),
                           self.run_result(stdout='[]'),
                           self.run_result(stdout='null')):
            with self.subTest(completion=completion), patch(
                    'experiments.audio_clock_audit.subprocess.run',
                    side_effect=self.fake_probe(completion)):
                self.assertEqual(inspect_clock(self.source)['status'], 'unknown')

    def test_extreme_duration_metadata_does_not_escape_as_overflow(self):
        info = clock_info(duration=10 ** 400)
        completion = self.run_result(stdout=json.dumps(info))
        with patch('experiments.audio_clock_audit.subprocess.run',
                   side_effect=self.fake_probe(completion)):
            result = inspect_clock(self.source)
        self.assertEqual(result['status'], 'unknown')

    def test_source_mutation_invalidates_otherwise_valid_probe(self):
        def mutate(*args, **kwargs):
            self.source.write_bytes(b'changed file during metadata inspection')
            return self.fake_probe(self.run_result())(*args, **kwargs)
        with patch('experiments.audio_clock_audit.subprocess.run', side_effect=mutate):
            result = inspect_clock(self.source)
        self.assertEqual(result['status'], 'unknown')

    def test_source_deletion_invalidates_otherwise_valid_probe(self):
        def remove(*args, **kwargs):
            self.source.unlink()
            return self.fake_probe(self.run_result())(*args, **kwargs)
        with patch('experiments.audio_clock_audit.subprocess.run', side_effect=remove):
            result = inspect_clock(self.source)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'source_changed')
        self.assertFalse(result['source_unchanged'])

    def test_invalid_probe_budgets_fail_before_invocation(self):
        for kwargs in ({'seconds': 0}, {'seconds': 61}, {'seconds': float('nan')},
                       {'seconds': True}, {'timeout_s': -1}, {'timeout_s': 121},
                       {'timeout_s': float('inf')}):
            with self.subTest(kwargs=kwargs), patch(
                    'experiments.audio_clock_audit.subprocess.run') as run:
                with self.assertRaises(ValueError):
                    inspect_clock(self.source, **kwargs)
                run.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),
                         'FFmpeg and FFprobe required for synthetic AAC compatibility check')
    def test_synthetic_aac_ffprobe_version_compatibility(self):
        source = Path(self.temp.name) / 'generated-sine.m4a'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                        'sine=frequency=440:sample_rate=48000:duration=1',
                        '-c:a', 'aac', '-threads', '1', str(source)],
                       check=True, capture_output=True, timeout=30)
        result = inspect_clock(source, seconds=1, timeout_s=10)
        self.assertEqual(result['status'], 'observed', result)
        self.assertEqual(result['location'], 'no_discontinuity_observed', result)
        self.assertGreater(result['alignment']['paired_frames'], 0)
