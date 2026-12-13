"""Local replay + terminal annotation; immutable revisions stay on the bound disk.

This does not infer labels or enable events. Inspect is read-only. Review requires
an interactive operator, explicit labels and a final SAVE confirmation.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from babycare.config import Config
from babycare.storage import check_storage
from experiments.annotations import EVENTS, validate_dataset


def digest(path):
    with Path(path).open('rb') as source:
        h = hashlib.sha256()
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            h.update(chunk)
        return h.hexdigest()


def fingerprint(path):
    stat = Path(path).stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def within(root, path):
    resolved = Path(path).resolve(strict=True)
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValueError('Review assets must stay on the configured data disk')
    if resolved.stat().st_dev != root.stat().st_dev:
        raise ValueError('Review asset is on a different filesystem')
    return resolved


class ReviewSession:
    def __init__(self, config, batch_dir, index):
        if not config.storage_uuid:
            raise ValueError('Bound disk required')
        self.config = config
        check_storage(config)
        self.root = Path(config.storage_root).resolve(strict=True)
        self.batch = within(self.root, batch_dir)
        self.mapping = within(self.root, self.batch / 'private-sources.json')
        self.mapping_hash = digest(self.mapping)
        sources = json.loads(self.mapping.read_text())
        if not isinstance(sources, list) or type(index) is not int or not 0 <= index < len(sources):
            raise ValueError('Invalid annotation index')
        self.index = index
        self.mapped_source = sources[index]
        self.paths = [within(self.root, self.batch / f'annotation-{i}.json') for i in range(len(sources))]
        self.base_hashes = [digest(path) for path in self.paths]
        self.records = [json.loads(path.read_text()) for path in self.paths]
        validate_dataset(self.records)
        self.base = copy.deepcopy(self.records[index])
        self.source = within(self.root, sources[index])
        self.source_fingerprint = fingerprint(self.source)
        self.verify()

    def verify(self):
        check_storage(self.config)
        within(self.root, self.batch)
        if within(self.root, self.batch / 'private-sources.json') != self.mapping or digest(self.mapping) != self.mapping_hash:
            raise ValueError('Source mapping changed during review')
        for i, (path, expected) in enumerate(zip(self.paths, self.base_hashes)):
            if within(self.root, self.batch / f'annotation-{i}.json') != path or digest(path) != expected:
                raise ValueError('Annotation batch changed during review')
        if (within(self.root, self.mapped_source) != self.source or fingerprint(self.source) != self.source_fingerprint
                or digest(self.source) != self.base['source_sha256']
                or fingerprint(self.source) != self.source_fingerprint):
            raise ValueError('Reviewed source changed or hash mismatch')

    def summary(self):
        return {'schema_version': 1, 'index': self.index, 'duration_s': self.base['duration_s'],
                'review_status': self.base['review_status'], 'source_verified': True,
                'labels_written': False, 'event_quality_validated': False}

    def play(self, start_s, end_s):
        if (any(type(t) not in (int, float) or not math.isfinite(t) for t in (start_s, end_s))
                or not 0 <= start_s < end_s <= self.base['duration_s']):
            raise ValueError('Playback interval outside source')
        self.verify()
        subprocess.run(['ffplay', '-loglevel', 'error', '-threads', '2', '-autoexit',
                        '-window_title', 'Babycare local review', '-protocol_whitelist', 'file,pipe',
                        '-ss', str(start_s), '-t', str(end_s-start_s), str(self.source)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=end_s-start_s+30)
        self.verify()

    def save(self, proposed, reviewer):
        if not isinstance(reviewer, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', reviewer):
            raise ValueError('Use a local reviewer alias (letters, numbers, underscore or dash)')
        # Only labels may change. Source grouping and split cannot be changed by
        # the review UI, preventing accidental evaluation leakage on export.
        candidate = copy.deepcopy(self.base)
        if set(proposed) != set(self.base) or any(proposed[k] != self.base[k]
                for k in self.base if k not in ('spans', 'review_status')):
            raise ValueError('Review cannot change source, group, split or timebase')
        if proposed['review_status'] != 'reviewed':
            raise ValueError('Explicit review completion required')
        candidate.update(spans=copy.deepcopy(proposed['spans']), review_status='reviewed')
        records = copy.deepcopy(self.records)
        records[self.index] = candidate
        result = validate_dataset(records)[self.index]
        self.verify()
        audit = {'schema_version': 1, 'reviewer_alias': reviewer,
                 'reviewed_at': datetime.now(timezone.utc).isoformat(),
                 'base_annotation_sha256': self.base_hashes[self.index],
                 'review_tool_sha256': digest(Path(__file__)),
                 'method': 'local_operator_review', 'event_quality_validated': False}
        candidate['review_audit'] = audit
        payload = (json.dumps(candidate, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode()
        # Each successful review is a new immutable revision; originals and other
        # revisions are never overwritten or automatically promoted for scoring.
        directory = self.batch / 'reviews'
        if directory.is_symlink():
            raise ValueError('Review directory must not be a symlink')
        directory.mkdir(mode=0o700, exist_ok=True)
        within(self.root, directory)
        check_storage(self.config)
        target = directory / f'annotation-{self.index}-{uuid.uuid4().hex}.json'
        temporary = directory / f'.{target.name}.pending'
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'wb') as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            self.verify()
            # link is atomic and refuses any existing target; pending files from
            # an interrupted write are never considered completed revisions.
            os.link(temporary, target)
            temporary.unlink()
            return target, result
        finally:
            temporary.unlink(missing_ok=True)


def choice(prompt, allowed, input_fn=input):
    while True:
        answer = input_fn(f'{prompt} [{" / ".join(allowed)}] (Enter=unknown): ').strip()
        if not answer:
            return 'unknown'
        if answer in allowed:
            return answer
        print('请输入列出的值；无法判断就选择 unknown。')


def collect_review(session, input_fn=input):
    record = copy.deepcopy(session.base)
    duration = record['duration_s']
    spans, cursor = [], 0.0
    print('按原片相对秒划分连续区间；无法确认的维度保留 unknown。播放可按 q 关闭。')
    while cursor < duration:
        raw = input_fn(f'区间从 {cursor:g}s 开始，结束秒数 (Enter={duration:g}): ').strip()
        try:
            end = float(raw) if raw else duration
        except ValueError:
            print('请输入有效秒数。')
            continue
        if not math.isfinite(end) or not cursor < end <= duration:
            print('结束点须在起点之后、原片结束之前。')
            continue
        if input_fn('播放该段视频及音频？[Y/n]: ').strip().lower() != 'n':
            session.play(cursor, end)
        span = {'start_s': cursor, 'end_s': end,
                'subject': choice('主体', ('baby', 'adult', 'ambiguous', 'unknown'), input_fn),
                'presence': choice('宝宝在场', ('present', 'absent', 'unknown'), input_fn),
                'face_visibility': choice('宝宝脸可见性', ('clear', 'partial', 'occluded', 'out_of_frame', 'unknown'), input_fn),
                'baby_roi_xyxy': None, 'events': {}}
        if span['subject'] == 'baby' and span['presence'] == 'present':
            raw_roi = input_fn('可选归一化宝宝框 x1 y1 x2 y2 (Enter=无): ').strip()
            if raw_roi:
                try:
                    roi = [float(x) for x in raw_roi.split()]
                    if len(roi) != 4 or not all(math.isfinite(x) for x in roi) or not (
                            0 <= roi[0] < roi[2] <= 1 and 0 <= roi[1] < roi[3] <= 1):
                        raise ValueError('invalid ROI')
                    span['baby_roi_xyxy'] = roi
                except ValueError:
                    print('框无效，本段重新填写，未保存。')
                    continue
        for event in EVENTS:
            span['events'][event] = choice(event, ('positive', 'negative', 'unknown'), input_fn)
        spans.append(span)
        cursor = end
    record.update(spans=spans, review_status='reviewed')
    print(json.dumps(record['spans'], ensure_ascii=False, indent=2))
    if input_fn('确认已逐段核对；输入 SAVE 保存新修订，其他输入取消: ').strip() != 'SAVE':
        return None
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture-config', required=True)
    parser.add_argument('--batch-dir', type=Path, required=True)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--review', action='store_true', help='Interactive operator review; otherwise inspect only')
    parser.add_argument('--reviewer', help='Local pseudonymous operator alias')
    args = parser.parse_args()
    if args.review and (not sys.stdin.isatty() or not args.reviewer):
        parser.error('--review requires an interactive terminal and --reviewer alias')
    session = ReviewSession(Config.load(args.capture_config), args.batch_dir, args.index)
    if not args.review:
        print(json.dumps(session.summary()))
        return
    proposal = collect_review(session)
    if proposal is None:
        print('已取消；未写入标签。')
        return
    target, result = session.save(proposal, args.reviewer)
    print(f'本地修订已保存：{target}')
    print(json.dumps(result, ensure_ascii=False))
    print('原模板未覆盖；新修订尚未自动纳入评测或训练，未知不算负例。')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('已取消；未确认的标签不会保存。', file=sys.stderr)
        raise SystemExit(130)
