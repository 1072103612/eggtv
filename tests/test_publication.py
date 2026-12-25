import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from tests.fixtures import ROOT, copy_release
from tools import eggtv_assets as a, verify_published as verify


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        copy_release(self.root)

    def test_real_subscription_includes_transitive_modules_and_all_aliases(self):
        targets = verify.publication_targets(ROOT)
        for name in a.CONFIGS:
            self.assertIn(a.PAGES + "/" + name, targets)
        names = {unquote(url).split("/")[-1] for url in targets}
        self.assertTrue({"dual.js", "catvod.js", "豆瓣.js"} <= names)
        self.assertTrue(any(name.startswith("mirror-") for name in names))
        self.assertNotIn("tvbox_config_local.json", names)

    def test_each_alias_requires_byte_equality(self):
        body = (self.root / a.MAIN).read_bytes()
        for name in a.CONFIGS[1:]:
            path = self.root / name
            path.write_bytes(body + b" ")
            with self.assertRaises(ValueError):
                verify.local_release(self.root)
            path.write_bytes(body)

    def test_tampered_homepage_is_rejected_even_if_all_copies_match(self):
        for k, v in (("api", "csp_XBPQ"), ("key", "bad"), ("name", "   "), ("type", 1)):
            payload = json.loads((ROOT / a.MAIN).read_bytes())
            payload["sites"][0][k] = v
            for name in a.CONFIGS:
                (self.root / name).write_bytes(a.json_bytes(payload))
            with self.assertRaises(ValueError):
                verify.local_release(self.root)

    def test_corrupt_transitive_dependency_blocks_network(self):
        _, keys = verify.local_release(self.root)
        key = next(k for k in keys if k.endswith("/catvod.js"))
        (self.root / key).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            verify.wait_for_publication(self.root, fetch=lambda u: self.fail(u))

    def test_bad_jar_name_and_mixed_hosts_block_release(self):
        raw = json.loads((self.root / a.MAIN).read_bytes())
        for key in ("spider", "module"):
            payload = json.loads(json.dumps(raw))
            if key == "spider":
                payload[key] = payload[key].replace("mirror-", "mirror-0")
            else:
                payload[key] = "https://other.test/script.js"
            with self.assertRaises(ValueError):
                a.verify_assets(payload, lambda k: (self.root / k).read_bytes(), a.asset_base(payload))

    def test_stale_publication_fails_then_retries_with_exact_bytes(self):
        base, _ = verify.local_release(self.root)
        first = a.PAGES + "/" + a.MAIN
        attempts = []

        def fetch(url):
            if url == first:
                attempts.append(url)
                if len(attempts) < 3:
                    return b"old"
            key = url.removeprefix((a.PAGES if url.endswith(tuple(a.CONFIGS)) else base) + "/")
            return (self.root / unquote(key)).read_bytes()

        with self.assertRaises(ValueError):
            verify.wait_for_publication(self.root, timeout=0, fetch=fetch)
        report = self.root / ".artifacts/publication_report.json"
        self.assertEqual(json.loads(report.read_bytes())["errors"][0]["url"], first)
        verify.wait_for_publication(self.root, timeout=10, interval=0, fetch=fetch)
        self.assertEqual(json.loads(report.read_bytes())["errors"], [])
        self.assertEqual(len(attempts), 3)
