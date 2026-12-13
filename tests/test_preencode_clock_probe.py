"""Synthetic metadata and media only; no camera or real recording fixtures."""
from pathlib import Path
import shutil
import os
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from experiments.preencode_clock_probe import parse_ashowinfo, replay, public_report, _run_ffmpeg


def showinfo_line(n, pts, *, samples=1024, rate=48000, instance='2 @ 0x123abc'):
    return (f'[Parsed_ashowinfo_{instance}] n:{n} pts:{pts} pts_time:0 '
            f'pos:0 fmt:fltp channels:1 chlayout:mono rate:{rate} '
            f'nb_samples:{samples} checksum:00000000 '
            'plane_checksums: [ 00000000 ]\n').encode('ascii')


def showinfo(*, count=7, stride=1024, start=0):
    return b''.join(showinfo_line(n, start + n * stride) for n in range(count))


class PreencodeParserTests(unittest.TestCase):
    def test_contiguous_frames_use_integer_pts_and_sample_counts(self):
        result = parse_ashowinfo(showinfo())
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(result['sample_rate'], 48000)
        self.assertEqual(result['timebase'], '1/48000')
        self.assertEqual(result['frames'], 7)
        self.assertEqual(result['total_samples'], 7168)
        self.assertEqual(result['first_pts'], 0)
        self.assertEqual(result['last_pts'], 6144)
        self.assertEqual(result['timing']['gap_count_over_1ms'], 0)
        self.assertEqual(result['timing']['overlap_count_over_1ms'], 0)

    def test_level_tagged_ashowinfo_retains_same_timing(self):
        original = showinfo(stride=1168)
        tagged = original.replace(b'] n:', b'] [info] n:')
        self.assertEqual(parse_ashowinfo(tagged), parse_ashowinfo(original))

    def test_gap_and_overlap_are_observed_before_encoding(self):
        for delta, kind in ((144, 'gap'), (-144, 'overlap')):
            with self.subTest(delta=delta):
                result = parse_ashowinfo(showinfo(stride=1024 + delta))
                self.assertEqual(result['timing'][f'{kind}_count_over_1ms'], 6)
                self.assertAlmostEqual(result['timing'][f'max_{kind}_s'], .003)

    def test_one_millisecond_threshold_is_exact(self):
        for delta, count in ((48, 0), (49, 6), (-48, 0), (-49, 6)):
            with self.subTest(delta=delta):
                result = parse_ashowinfo(showinfo(stride=1024 + delta))
                kind = 'gap' if delta > 0 else 'overlap'
                self.assertEqual(result['timing'][f'{kind}_count_over_1ms'], count)

    def test_variable_frame_sizes_do_not_imply_fixed_aac_frames(self):
        data = (showinfo_line(0, 0, samples=960)
                + showinfo_line(1, 960, samples=1024)
                + showinfo_line(2, 1984, samples=512))
        result = parse_ashowinfo(data)
        self.assertEqual(result['frames'], 3)
        self.assertEqual(result['total_samples'], 2496)
        self.assertEqual(result['timing']['gap_count_over_1ms'], 0)
        self.assertEqual(result['timing']['overlap_count_over_1ms'], 0)

    def test_negative_first_pts_is_not_a_rewind(self):
        result = parse_ashowinfo(showinfo(start=-1024))
        self.assertEqual(result['first_pts'], -1024)
        self.assertEqual(result['timing']['gap_count_over_1ms'], 0)

    def test_non_filter_info_does_not_count_as_frames(self):
        data = b'Input #0, wav, from synthetic fixture:\n' + showinfo()
        data += b'size=1kB time=00:00:00.15 speed=1x\n'
        self.assertEqual(parse_ashowinfo(data)['frames'], 7)

    def test_empty_or_missing_ashowinfo_is_invalid(self):
        for data in (b'', b'encoder finished with no frames\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_ashowinfo(data)

    def test_ordinal_must_start_at_zero_and_not_skip_or_repeat(self):
        for ordinals in ((1, 2, 3), (0, 2, 3), (0, 1, 1)):
            data = b''.join(showinfo_line(n, index * 1024)
                            for index, n in enumerate(ordinals))
            with self.subTest(ordinals=ordinals), self.assertRaises(ValueError):
                parse_ashowinfo(data)

    def test_rewinding_or_duplicate_pts_is_invalid(self):
        for pts in ((0, 1024, 1024), (0, 1024, 1000)):
            data = b''.join(showinfo_line(n, value) for n, value in enumerate(pts))
            with self.subTest(pts=pts), self.assertRaises(ValueError):
                parse_ashowinfo(data)

    def test_missing_or_malformed_required_field_is_invalid(self):
        line = showinfo_line(0, 0)
        replacements = ((b'n:0 ', b''), (b'pts:0 ', b''),
                        (b'rate:48000 ', b''), (b'nb_samples:1024 ', b''),
                        (b'pts:0 ', b'pts:NOPTS '),
                        (b'n:0 ', b'n:bad '),
                        (b'nb_samples:1024 ', b'nb_samples:1.5 '))
        for before, after in replacements:
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                parse_ashowinfo(line.replace(before, after) + showinfo_line(1, 1024))

    def test_duplicate_key_is_not_silently_accepted(self):
        for field in (b'n:0', b'pts:0', b'rate:48000', b'nb_samples:1024'):
            line = showinfo_line(0, 0).replace(field, field + b' ' + field)
            with self.subTest(field=field), self.assertRaises(ValueError):
                parse_ashowinfo(line + showinfo_line(1, 1024))

    def test_zero_or_negative_sample_count_is_invalid(self):
        for count in (0, -1):
            with self.subTest(count=count), self.assertRaises(ValueError):
                parse_ashowinfo(showinfo_line(0, 0, samples=count)
                                + showinfo_line(1, 1024))

    def test_unsupported_or_changed_sample_rate_is_invalid(self):
        for rate in (0, 16000, 44100, 96000):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                parse_ashowinfo(showinfo_line(0, 0)
                                + showinfo_line(1, 1024, rate=rate))

    def test_multiple_filter_instances_are_not_joined(self):
        for instance in ('3 @ 0x123abc', '2 @ 0x456def'):
            with self.subTest(instance=instance), self.assertRaises(ValueError):
                parse_ashowinfo(showinfo_line(0, 0)
                                + showinfo_line(1, 1024, instance=instance))

    def test_bad_bytes_cannot_disappear_from_filter_metadata(self):
        with self.assertRaises(ValueError):
            parse_ashowinfo(showinfo_line(0, 0).replace(b'pts:0', b'pts:\xff')
                            + showinfo_line(1, 1024))

    def test_unexpected_sample_format_or_layout_is_invalid(self):
        for before, after in ((b'fmt:fltp', b'fmt:s16'),
                              (b'channels:1', b'channels:2'),
                              (b'chlayout:mono', b'chlayout:stereo')):
            with self.subTest(after=after), self.assertRaises(ValueError):
                parse_ashowinfo(showinfo().replace(before, after))

    def test_metadata_byte_line_and_frame_budgets(self):
        for constant, limit, data in (('MAX_METADATA_BYTES', 100, showinfo()),
                                      ('MAX_LINE_BYTES', 32, showinfo()),
                                      ('MAX_FRAMES', 2, showinfo(count=3))):
            with self.subTest(constant=constant), patch(
                    'experiments.preencode_clock_probe.' + constant, limit):
                with self.assertRaises(ValueError):
                    parse_ashowinfo(data)


class PreencodeReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'synthetic-input.pcm'
        self.source.write_bytes(b'original')
        self.output = self.root / 'replay'

    def encode(self, command, timeout_s):
        Path(command[-1] % 0).write_bytes(b'synthetic mocked encoded output')
        return (0, showinfo(), None)

    @staticmethod
    def post_audit():
        return {'status': 'observed', 'source_unchanged': True,
                'source_sha256': 'private-output-digest', 'decoded_frames': 9,
                'decoded_timing': {'gap_count_over_1ms': 0,
                                   'overlap_count_over_1ms': 0}}

    def test_success_reports_stages_without_ordinal_frame_pairing(self):
        with patch('experiments.preencode_clock_probe._run_ffmpeg',
                   side_effect=self.encode) as encode, patch(
                   'experiments.preencode_clock_probe.inspect_clock',
                   return_value=self.post_audit()) as inspect:
            result = replay(self.source, self.output, seconds=2, timeout_s=5)
        self.assertEqual(result['status'], 'observed', result)
        self.assertEqual(result['preencode']['frames'], 7)
        self.assertEqual(result['postmux']['segment_count'], 1)
        self.assertEqual(result['postmux']['segments'][0]['decoded_frames'], 9)
        self.assertFalse(result['packet_frame_pairing'])
        self.assertFalse(result['clock_mapping_valid'])
        self.assertFalse(result['source_original_alsa_observed'])
        self.assertFalse(result['inference_enabled'])
        self.assertFalse(result['recording_control_enabled'])
        self.assertFalse(result['live_capture_modified'])
        self.assertTrue(result['source_unchanged'])
        self.assertEqual(self.source.read_bytes(), b'original')
        command = encode.call_args.args[0]
        self.assertEqual(command[command.index('-protocol_whitelist') + 1], 'file,pipe')
        self.assertEqual(command[command.index('-segment_time') + 1], '60')
        self.assertIn('-n', command)
        self.assertNotIn('-y', command)
        self.assertNotIn('alsa', command)
        self.assertIn('ashowinfo', command[command.index('-af') + 1])
        self.assertNotIn('asetpts', command[command.index('-af') + 1])
        self.assertNotIn('async', command[command.index('-af') + 1])
        self.assertGreater(inspect.call_args.kwargs['timeout_s'], 0)
        self.assertLessEqual(inspect.call_args.kwargs['timeout_s'], 5)

    def test_invalid_budgets_do_not_launch_encoder_or_create_outputs(self):
        for kwargs in ({'seconds': 0}, {'seconds': 61}, {'seconds': float('nan')},
                       {'seconds': True}, {'timeout_s': -1}, {'timeout_s': 121},
                       {'timeout_s': float('inf')}):
            with self.subTest(kwargs=kwargs), patch(
                    'experiments.preencode_clock_probe._run_ffmpeg') as encode:
                with self.assertRaises(ValueError):
                    replay(self.source, self.output, **kwargs)
                encode.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_existing_output_directory_is_preserved(self):
        self.output.mkdir()
        existing = self.output / 'keep.txt'
        existing.write_bytes(b'protected')
        with patch('experiments.preencode_clock_probe._run_ffmpeg') as encode:
            with self.assertRaises(FileExistsError):
                replay(self.source, self.output)
            encode.assert_not_called()
        self.assertEqual(existing.read_bytes(), b'protected')

    def test_symlink_or_directory_source_is_rejected(self):
        link = self.root / 'input-link'
        link.symlink_to(self.source)
        for source in (link, self.root):
            with self.subTest(source=source), patch(
                    'experiments.preencode_clock_probe._run_ffmpeg') as encode:
                with self.assertRaises(ValueError):
                    replay(source, self.output)
                encode.assert_not_called()

    def test_encoder_failure_timeout_and_metadata_limit_are_unknown(self):
        cases = ((1, b'encoder failed', None, 'ffmpeg_failed'),
                 (-9, showinfo(), 'timeout', 'timeout'),
                 (-9, showinfo(), 'metadata_limit', 'metadata_limit'))
        for index, (code, metadata, failure, reason) in enumerate(cases):
            with self.subTest(reason=reason), patch(
                    'experiments.preencode_clock_probe._run_ffmpeg',
                    return_value=(code, metadata, failure)), patch(
                    'experiments.preencode_clock_probe.inspect_clock') as inspect:
                result = replay(self.source, self.root / f'failed-{index}')
                self.assertEqual(result['status'], 'unknown')
                self.assertEqual(result['reason'], reason)
                inspect.assert_not_called()

    def test_error_log_with_zero_exit_still_fails_closed(self):
        for index, level in enumerate(('error', 'fatal', 'panic')):
            metadata = (showinfo() + b'[warning] synthetic warning\n'
                        + f'[{level}] synthetic failure\n'.encode())
            with self.subTest(level=level), patch(
                    'experiments.preencode_clock_probe._run_ffmpeg',
                    return_value=(0, metadata, None)), patch(
                    'experiments.preencode_clock_probe.inspect_clock') as inspect:
                result = replay(self.source, self.root / f'error-log-{index}')
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(result['reason'], 'ffmpeg_failed')
            self.assertEqual(result['ffmpeg_error_lines'], 1)
            self.assertEqual(result['ffmpeg_warning_lines'], 1)
            inspect.assert_not_called()

    def test_wrong_storage_device_rejected_before_directory_or_encoder(self):
        output = self.root / 'new-parent' / 'new-output'
        with patch('experiments.preencode_clock_probe._run_ffmpeg') as encode:
            with self.assertRaises(ValueError):
                replay(self.source, output, storage_device=self.root.stat().st_dev + 1)
            encode.assert_not_called()
        self.assertFalse(output.parent.exists())
        self.assertEqual(self.source.read_bytes(), b'original')

    def test_correct_storage_device_allows_new_output(self):
        with patch('experiments.preencode_clock_probe._run_ffmpeg', side_effect=self.encode), patch(
                'experiments.preencode_clock_probe.inspect_clock', return_value=self.post_audit()):
            result = replay(self.source, self.output, storage_device=self.root.stat().st_dev)
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(self.output.stat().st_dev, self.root.stat().st_dev)
        self.assertTrue(result['source_unchanged'])

    def test_encoder_unavailable_is_unknown(self):
        with patch('experiments.preencode_clock_probe._run_ffmpeg',
                   side_effect=FileNotFoundError('synthetic missing executable')):
            result = replay(self.source, self.output)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'replay_unavailable')

    def test_malformed_encoder_metadata_is_unknown(self):
        with patch('experiments.preencode_clock_probe._run_ffmpeg',
                   return_value=(0, b'no frames', None)):
            result = replay(self.source, self.output)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'invalid_replay_metadata')

    def test_missing_replay_segment_is_unknown(self):
        with patch('experiments.preencode_clock_probe._run_ffmpeg',
                   return_value=(0, showinfo(), None)):
            result = replay(self.source, self.output)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'invalid_segment_count')

    def test_postmux_failure_does_not_validate_the_replay(self):
        for index, audit in enumerate(({'status': 'unknown', 'source_unchanged': True},
                                       {'status': 'observed', 'source_unchanged': False})):
            with self.subTest(audit=audit), patch(
                    'experiments.preencode_clock_probe._run_ffmpeg', side_effect=self.encode), patch(
                    'experiments.preencode_clock_probe.inspect_clock', return_value=audit):
                result = replay(self.source, self.root / f'post-failed-{index}')
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(result['reason'], 'postmux_unknown')

    def test_source_modification_invalidates_otherwise_successful_stages(self):
        def encode(command, timeout_s):
            self.source.write_bytes(b'changed contents')
            return self.encode(command, timeout_s)
        with patch('experiments.preencode_clock_probe._run_ffmpeg', side_effect=encode), patch(
                'experiments.preencode_clock_probe.inspect_clock', return_value=self.post_audit()):
            result = replay(self.source, self.output)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'source_changed')
        self.assertFalse(result['source_unchanged'])

    def test_hash_detects_source_change_even_with_restored_size_and_mtime(self):
        original = self.source.stat()
        def encode(command, timeout_s):
            self.source.write_bytes(b'changed!')
            os.utime(self.source, ns=(original.st_atime_ns, original.st_mtime_ns))
            return self.encode(command, timeout_s)
        with patch('experiments.preencode_clock_probe._run_ffmpeg', side_effect=encode), patch(
                'experiments.preencode_clock_probe.inspect_clock', return_value=self.post_audit()):
            result = replay(self.source, self.output)
        self.assertEqual(result['source_fingerprint_before'], result['source_fingerprint_after'])
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'source_changed')

    def test_source_deletion_is_unknown(self):
        def encode(command, timeout_s):
            self.source.unlink()
            return self.encode(command, timeout_s)
        with patch('experiments.preencode_clock_probe._run_ffmpeg', side_effect=encode), patch(
                'experiments.preencode_clock_probe.inspect_clock', return_value=self.post_audit()):
            result = replay(self.source, self.output)
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(result['reason'], 'source_changed')
        self.assertFalse(result['source_unchanged'])

    def test_public_report_removes_nested_paths_and_source_identities(self):
        private = {'status': 'observed', 'source_file': '/private/source',
                   'output_dir': '/private/output', 'source_sha256': 'secret-digest',
                   'source_fingerprint_before': [1, 2, 3, 4],
                   'source_fingerprint_after': [1, 2, 3, 4],
                   'snapshot_sha256': 'private-index-digest',
                   'replay_outputs': [{'file': '/private/generated', 'sha256': 'private-output'}],
                   'postmux': {'segments': [{'status': 'observed', 'source_sha256': 'nested-secret'}]}}
        public = public_report(private)
        self.assertEqual(public, {'status': 'observed',
                                 'postmux': {'segments': [{'status': 'observed'}]}})
        self.assertIn('source_file', private)


class BoundedEncoderTests(unittest.TestCase):
    def test_stderr_metadata_limit_terminates_producer(self):
        with patch('experiments.preencode_clock_probe.MAX_METADATA_BYTES', 128):
            code, metadata, failure = _run_ffmpeg(
                [sys.executable, '-c', 'import sys; sys.stderr.write("x" * 4096)'], 3)
        self.assertEqual(failure, 'metadata_limit')
        self.assertLessEqual(len(metadata), 128)

    def test_timeout_remains_bounded_after_stderr_eof(self):
        code, metadata, failure = _run_ffmpeg(
            [sys.executable, '-c', 'import os,time; os.close(2); time.sleep(30)'], .1)
        self.assertEqual(failure, 'timeout')
        self.assertNotEqual(code, 0)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),
                     'FFmpeg/FFprobe required for synthetic PCM/AAC integration')
class SyntheticStageIntegrationTests(unittest.TestCase):
    def test_continuous_and_known_three_ms_pcm_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for shifted in (False, True):
                with self.subTest(shifted=shifted):
                    source = root / ('step.nut' if shifted else 'continuous.nut')
                    audio_filter = 'asetnsamples=n=960:p=0'
                    if shifted:
                        audio_filter += ',asetpts=PTS+144*gte(N\\,48000)'
                    subprocess.run([
                        'ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        'sine=frequency=440:sample_rate=48000:duration=2',
                        '-af', audio_filter, '-c:a', 'pcm_s16le', '-threads', '1',
                        '-f', 'nut', str(source)],
                        check=True, capture_output=True, timeout=30)
                    result = replay(source, root / ('step-output' if shifted else 'continuous-output'),
                                    seconds=2, timeout_s=20)
                    self.assertEqual(result['status'], 'observed', result)
                    pre = result['preencode']['timing']
                    self.assertEqual(pre['gap_count_over_1ms'], int(shifted))
                    self.assertEqual(pre['overlap_count_over_1ms'], 0)
                    self.assertAlmostEqual(pre['max_gap_s'], .003 if shifted else 0)
                    self.assertEqual(result['postmux']['status'], 'observed')
                    self.assertFalse(result['packet_frame_pairing'])
                    self.assertFalse(result['source_original_alsa_observed'])
                    if shifted:
                        post_gap = sum(segment['decoded_timing']['gap_count_over_1ms']
                                       for segment in result['postmux']['segments'])
                        duration_mismatch = sum(
                            segment['interior']['duration_mismatch_over_1ms']
                            for segment in result['postmux']['segments'])
                        self.assertGreater(post_gap + duration_mismatch, 0, result)
                    for segment in result['postmux']['segments']:
                        self.assertGreater(segment['decoded_frames'], 0)
                        self.assertIn('gap_count_over_1ms', segment['decoded_timing'])
                        if not shifted:
                            self.assertEqual(segment['decoded_timing']['gap_count_over_1ms'], 0)
                            self.assertEqual(segment['decoded_timing']['overlap_count_over_1ms'], 0)
