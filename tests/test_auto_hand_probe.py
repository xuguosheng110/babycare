"""Preflight safety checks; no ROS, real model, child process or device use."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from experiments import x5_auto_hand_probe as probe

class AutoHandProbeTests(unittest.TestCase):
    def invoke(self, out):
        with patch("sys.argv", ["probe", "--output", str(out)]), patch.dict(os.environ), patch.object(probe.signal, "signal"), patch.object(probe.subprocess, "Popen") as popen, contextlib.redirect_stderr(io.StringIO()):
            code=probe.main()
            popen.assert_not_called()
            return code

    def test_existing_directory_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"existing";out.mkdir();sentinel=out/"sentinel";sentinel.write_text("preserve")
            self.assertEqual(self.invoke(out),2)
            self.assertEqual(list(out.iterdir()),[sentinel]);self.assertEqual(sentinel.read_text(),"preserve")

    def test_dangling_output_symlink_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"link";target=Path(d)/"missing";out.symlink_to(target)
            self.assertEqual(self.invoke(out),2)
            self.assertTrue(out.is_symlink());self.assertFalse(target.exists())

    def check_rejected_fixture(self, kind):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);fixture=root/"public.nv12";out=root/"result"
            if kind!="missing":fixture.write_bytes(b"fixed123")
            expected="0"*64 if kind=="hash" else hashlib.sha256(b"fixed123").hexdigest()
            with patch.object(probe,"NV12_SRC",str(fixture)),patch.object(probe,"NV12_SIZE",9 if kind=="size" else 8),patch.object(probe,"EXPECTED_SHA256",{str(fixture):expected}):
                self.assertEqual(self.invoke(out),1)
            r=json.loads((out/"result.json").read_text());self.assertEqual(r["status"],"failed")
            self.assertTrue(r["errors"]);self.assertEqual(r["publication_count"],0);self.assertEqual(r["children"],[])
            self.assertFalse(r["production_enabled"]);self.assertFalse(r["infant_quality_validated"])
            return r

    def test_wrong_public_hash_starts_no_nodes(self):
        r=self.check_rejected_fixture("hash");self.assertTrue(any("mismatch" in e for e in r["errors"]))

    def test_wrong_public_size_starts_no_nodes(self):
        r=self.check_rejected_fixture("size");self.assertTrue(any("size" in e for e in r["errors"]))

    def test_missing_input_starts_no_nodes(self):
        self.check_rejected_fixture("missing")

if __name__=="__main__":unittest.main()
