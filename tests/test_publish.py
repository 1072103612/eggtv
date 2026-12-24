import json
import os
import subprocess
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from tests.fixtures import copy_release, fetch
from tools import eggtv_assets as a, eggtv_publish, eggtv_sync as sync, retention as r


class RetentionTests(unittest.TestCase):
    def test_distinct_versions_window_minimum_and_no_clock_noise(self):
        today = date(2026, 12, 25)
        history = [(today - timedelta(days=i), {"common", str(i)}) for i in range(1, 9)]
        current = {"common", "today"}
        versions = r.rotate(history, current, today)
        self.assertEqual(versions, [(today, current), *history[:5]])
        self.assertEqual(r.unpack(r.pack(versions)), versions)
        later = today + timedelta(days=60)
        self.assertIs(r.rotate(versions, current, later), versions)
        self.assertEqual(r.rotate(versions, {"next"}, later)[1:], versions[:2])
        self.assertEqual(len(r.rotate(versions, history[0][1], today)), 6)
        self.assertEqual(len(r.rotate(history, current, today + timedelta(days=27))), 4)

    def test_non_hash_paths_are_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("jar/spider.jar", "jar/tvbox_spider.jar", "deps/local/test.js", "../elsewhere"):
                with self.assertRaises(ValueError):
                    r.prune(Path(tmp), {key})


class CommitTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, stderr=subprocess.PIPE)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        copy_release(self.root)
        (self.root / "jar/spider.jar").write_bytes(b"local-only")
        self.git("init", "-q")
        for name, value in (("user.name", "unit"), ("user.email", "unit@example.test"),
                            ("core.autocrlf", "false"), ("commit.gpgsign", "false"),
                            ("core.hooksPath", ".no-hooks")):
            self.git("config", name, value)
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")

    def test_no_commit_for_diagnostics_or_manifest_alone(self):
        for key in ("retention_manifest.json", "sync_report.json", "jar/spider.jar"):
            (self.root / key).write_bytes(b"noise")
        self.assertFalse(eggtv_publish.commit_release(self.root))
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), b"1")

    def test_search_change_committed_once_with_no_unrelated_files(self):
        (self.root / "search_state.json").write_bytes(b'{"changed":{}}\n')
        (self.root / "connection_test.json").write_bytes(b"local")
        self.assertTrue(eggtv_publish.commit_release(self.root))
        self.assertFalse(eggtv_publish.commit_release(self.root))
        self.assertEqual(self.git("diff", "--name-only", "HEAD^", "HEAD").strip(), b"search_state.json")

    @patch.dict(os.environ, {"TENCENT_COS_SECRET_ID": ""})
    @patch.object(sync, "fetch", side_effect=fetch)
    def test_release_prunes_only_obsolete_and_rollback_restores_complete_snapshot(self, network):
        old = (self.root / a.MAIN).read_bytes()
        old_state = (self.root / "search_state.json").read_bytes()
        sync.sync(self.root, {}, publish=True)
        self.assertTrue(eggtv_publish.commit_release(self.root))
        manifest = self.root / r.MANIFEST
        versions = r.unpack(json.loads(manifest.read_bytes()))
        self.assertEqual(len(versions), 6)
        self.assertEqual(r.tracked_assets(self.root), set().union(*(keys for _, keys in versions)))
        self.assertEqual((self.root / "jar/spider.jar").read_bytes(), b"local-only")
        times = {p: p.stat().st_mtime_ns for p in (manifest, self.root / a.MAIN, self.root / "search_state.json")}
        sync.sync(self.root, {}, publish=True)
        self.assertEqual(times, {p: p.stat().st_mtime_ns for p in times})
        self.assertFalse(eggtv_publish.commit_release(self.root))
        network.reset_mock()
        sync.sync(self.root, {}, publish=True, restore=True)
        network.assert_not_called()
        # Without credentials rollback targets Pages, even for a COS snapshot.
        # Rebuild on the original host to compare every URL and nested JS hash.
        base, keys = sync.local_release(self.root)
        self.assertEqual(base, a.PAGES)
        restored = json.loads((self.root / a.MAIN).read_bytes())
        files = {base + "/" + quote(k): (self.root / k).read_bytes() for k in keys}
        original, _ = a.bundle(restored, base + "/" + a.MAIN,
                               a.asset_base(json.loads(old)), files.__getitem__)
        self.assertEqual(a.json_bytes(original), old)
        self.assertEqual((self.root / "search_state.json").read_bytes(), old_state)
