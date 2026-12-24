import io
import json
import tempfile
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from tests.fixtures import BACKUP, JAR, MD5, PRIMARY, SETTINGS, fetch, site, upstream
from tools import eggtv_assets as a, eggtv_sync as sync

PROFILE = SETTINGS["tvbox"]


class SyncTests(unittest.TestCase):
    def test_rules_and_native_home(self):
        raw = upstream()
        raw["sites"][1]["name"] = "搜索 • 豆瓣"
        result = sync.clean(raw, PROFILE)
        self.assertNotIn("lives", result)
        self.assertEqual([s["key"] for s in result["sites"]],
                         [a.HOME, a.SOURCE, "Film", "Ext", "drpy_js_豆瓣_legacy"])
        self.assertEqual(result["sites"][0], dict(site(a.HOME), name=a.TITLE))
        self.assertEqual(result["sites"][-1]["searchable"], 0)
        self.assertEqual(result["sites"][2]["api"], "./py/movie.py")

    def test_malformed_source_or_wrong_home_blocks_release(self):
        for sites in ([], [{}], [site("other")], [site(a.SOURCE, "csp_Other")]):
            with self.subTest(sites=sites), self.assertRaises(ValueError):
                sync.clean(dict(upstream(), sites=sites), PROFILE)
        for field in ["first_site_key", "rename_first", "homepage_fallback"]:
            profile = deepcopy(PROFILE)
            profile[field] = {} if field == "homepage_fallback" else "bad"
            with self.assertRaises(ValueError):
                sync.clean(upstream(), profile)

    def test_jar_matching_md5_still_requires_dex_and_actual_class(self):
        a.check_jar(JAR, MD5, [site(a.SOURCE)])
        with self.assertRaisesRegex(ValueError, "爬虫类"):
            a.check_jar(JAR, MD5, [site("bad", "csp_Nonexistent")])
        for name in ("classes.dex", "a.class"):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                z.writestr(name, b"Lcom/github/catvod/spider/Duboku;")
            body = data.getvalue()
            with self.assertRaises(ValueError):
                a.check_jar(body, a.hashlib.md5(body).hexdigest(), [site(a.SOURCE)])

    def test_whole_source_retry_for_network_md5_dex_and_class_failures(self):
        for failure in ("network", "md5", "dex", "class", "dependency"):
            def broken(url):
                if url.startswith("https://raw."):
                    raw = upstream()
                    raw["sites"].append(site("primary-only", "csp_Absent" if failure == "class" else "csp_Duboku"))
                    if failure == "dex":
                        raw["spider"] = "./jar/spider.jar;md5;" + a.hashlib.md5(b"bad").hexdigest()
                    if url == PRIMARY:
                        return a.json_bytes(raw)
                    if url.endswith(".jar"):
                        if failure == "network":
                            raise OSError("timeout")
                        if failure in ("md5", "dex"):
                            return b"bad"
                    if failure == "dependency" and url.endswith(".js"):
                        raise OSError("missing")
                return fetch(url)
            report = {}
            with self.subTest(failure=failure), patch.object(sync, "fetch", side_effect=broken):
                result, files, _ = sync.candidate(SETTINGS, {}, "", a.PAGES, report)
                self.assertEqual(len(report["attempts"]), 2)
                self.assertIn("error", report["attempts"][0])
                self.assertNotIn("primary-only", str(result))
                self.assertNotIn("jsdelivr", str(result))
                self.assertEqual(len(files), 8)

    def test_all_sources_failing_never_write_a_new_menu(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "eggtv_sync.json").write_bytes(a.json_bytes(SETTINGS))
            (root / "search_state.json").write_bytes(b"{}")
            (root / a.MAIN).write_bytes(b"previous")
            (root / "jar").mkdir()
            (root / "jar/tvbox_spider.jar").write_bytes(JAR)
            before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            with patch.object(sync, "fetch", side_effect=lambda u: b"bad" if u.endswith(".jar") else fetch(u)), \
                    patch.object(sync.Cos, "from_env") as cos, self.assertRaises(ValueError):
                sync.sync(root, {}, publish=True)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
            cos.return_value.publish.assert_not_called()

    def test_bad_modules_and_cycles(self):
        for name, body in (("dual.js", b'import "./dual.js"'), ("movie.py", b"if("),
                           ("cfg.json", b"not-json"), ("gbk.js", b"<!--oops--><html>error")):
            with self.subTest(name=name), self.assertRaises((ValueError, SyntaxError)):
                a.bundle(sync.clean(upstream(), PROFILE), PRIMARY, a.PAGES,
                         lambda u: body if u.endswith(name) else fetch(u))
        for invalid in ("./a%2fb.js", "./%5cfoo.js", "./a%00.js"):
            raw = upstream()
            raw["sites"][1]["api"] = invalid
            with self.assertRaises(ValueError):
                a.bundle(sync.clean(raw, PROFILE), PRIMARY, a.PAGES, fetch)

    def test_override_isolated_even_with_publish_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for key, obj in (("eggtv_sync.json", SETTINGS), ("connection_test.json", {}), ("search_state.json", {})):
                (root / key).write_bytes(a.json_bytes(obj))
            report = {}
            with patch.object(sync, "fetch", side_effect=fetch) as network, patch.object(sync.Cos, "from_env") as cos:
                sync.sync(root, report, publish=True, upstream_url=BACKUP, restore=True)
            cos.assert_not_called()
            self.assertFalse((root / a.MAIN).exists())
            self.assertTrue((root / ".artifacts/preview" / a.MAIN).is_file())
            self.assertEqual(report["mode"], "dry-run")
            self.assertTrue(all(call.args[0].startswith("https://cdn.jsdelivr.net/") for call in network.call_args_list))

    def test_override_never_tries_production_on_error(self):
        with patch.object(sync, "fetch", side_effect=OSError) as mock, self.assertRaises(ValueError):
            sync.candidate(SETTINGS, {}, "https://preview.test/menu", a.PAGES, {})
        mock.assert_called_once_with("https://preview.test/menu")
