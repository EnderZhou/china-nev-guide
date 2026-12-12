"""Exercise release isolation and rollback using disposable files only."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_candidate


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.release = self.root / "packages/v1.0.0"
        self.release.parent.mkdir()
        self.manifest = self.root / "SHA256SUMS.txt"
        self.old = b"# history\r\n"
        self.manifest.write_bytes(self.old)
        (self.root / "expert-config.json").write_text('{"version":"1.0.0"}', encoding="utf-8")

    def run_check(self, promote=True, fail=False):
        def build(directory):
            directory.mkdir(parents=True)
            for name in ("a.zip", "b.zip", "c.zip"):
                (directory / name).write_bytes(name.encode())

        def test(command, env, cwd, check):
            candidate = Path(env["NEV_CANDIDATE_ROOT"])
            self.assertTrue((candidate / "packages/v1.0.0/a.zip").is_file())
            self.assertEqual(len((candidate / "SHA256SUMS.txt").read_bytes().splitlines()), 3)
            self.assertTrue(check)
            if fail:
                raise subprocess.CalledProcessError(1, command)

        with patch.object(check_candidate, "ROOT", self.root), patch.object(check_candidate, "build", build), \
                patch.object(subprocess, "run", test), patch("builtins.print"):
            check_candidate.check(promote)

    def test_default_and_failed_checks_leave_no_release(self):
        self.run_check(promote=False)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_check(fail=True)
        self.assertFalse(self.release.exists())
        self.assertEqual(self.manifest.read_bytes(), self.old)
        self.assertFalse(list(self.root.glob(".candidate-*")))

    def test_idempotent_updates_preserve_history_and_reject_same_version_drift(self):
        self.run_check()
        expected = self.old + b"\r\n".join(check_candidate.checksums(self.release)) + b"\r\n"
        self.run_check()
        self.assertEqual(self.manifest.read_bytes(), expected)
        item = self.release / "a.zip"
        item.write_bytes(b"other")
        with self.assertRaises(FileExistsError):
            self.run_check()
        self.assertEqual(item.read_bytes(), b"other")
        self.assertEqual(self.manifest.read_bytes(), expected)

    def test_conflicting_checksum_rejected_before_moving_packages(self):
        conflict = self.old + b"bad  packages/v1.0.0/c.zip\n"
        self.manifest.write_bytes(conflict)
        with self.assertRaises(FileExistsError):
            self.run_check()
        self.assertFalse(self.release.exists())
        self.assertEqual(self.manifest.read_bytes(), conflict)

    def test_failed_manifest_update_rolls_back_new_directory(self):
        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.run_check()
        self.assertFalse(self.release.exists())
        self.assertEqual(self.manifest.read_bytes(), self.old)
