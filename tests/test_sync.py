import io
import json
import tempfile
import unittest
import zipfile
from copy import deepcopy
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

from tests.fixtures import BACKUP, JAR, MD5, PRIMARY, SETTINGS, fetch, site, upstream
from tools import eggtv_assets as a, eggtv_sync as sync

PROFILE = SETTINGS["tvbox"]


class SyncTests(unittest.TestCase):
    @patch("time.sleep")
    def test_fetch_retries_transient_failures(self, sleep):
        errors = [URLError("reset"), HTTPError(PRIMARY, 503, "", {}, None), b"ok"]
        with patch.object(sync, "read_url", side_effect=errors) as read:
            self.assertEqual(sync.fetch(PRIMARY), b"ok")
        self.assertEqual(read.call_args_list, [call(PRIMARY, 60)] * 3)
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])

    @patch("time.sleep")
    def test_fetch_permanent_errors_and_short_timeout(self, sleep):
        url = "https://preview.test/menu?token=hidden"
        for code in (403, 404):
            with patch.object(sync, "read_url", side_effect=HTTPError(url, code, "", {}, None)) as read:
                with self.assertRaises(OSError) as error:
                    sync.fetch(url)
                self.assertEqual(str(error.exception), f"HTTP {code} preview.test/menu")
                read.assert_called_once_with(url, 60)
        with patch.object(sync, "read_url", side_effect=URLError("slow")) as read:
            with self.assertRaises(URLError):
                sync.fetch(url, timeout=10)
            read.assert_called_once_with(url, 10)
        sleep.assert_not_called()

    def test_candidate_reports_each_failure_without_tokens(self):
        report = {}
        errors = [TimeoutError("slow"), OSError("HTTP 403 cdn.jsdelivr.net/spider.jar?token=hidden")]
        with patch.object(sync, "fetch", side_effect=errors), self.assertRaises(ValueError) as error:
            sync.candidate(SETTINGS, {}, "", a.PAGES, report)
        self.assertIn("raw.githubusercontent.com: TimeoutError: slow", str(error.exception))
        self.assertIn("cdn.jsdelivr.net: OSError: HTTP 403", str(error.exception))
        self.assertNotIn("hidden", str(error.exception) + str(report))

    def test_rules_and_native_home(self):
        raw = upstream()
        raw["sites"][1]["name"] = "搜索 • 豆瓣"
        result = sync.clean(raw, PROFILE)
        self.assertNotIn("lives", result)
        self.assertEqual([s["key"] for s in result["sites"]],
                         [a.HOME, "独播影视", "天堂", "Film", "Ext", "drpy_js_豆瓣_legacy"])
        self.assertEqual(result["sites"][0], dict(result["sites"][2], key=a.HOME,
                                                   name="🎬 欢迎来到蛋壳影院"))
        self.assertEqual(result["sites"][-1]["searchable"], 0)
        self.assertEqual(result["sites"][3]["api"], "./py/movie.py")

    def test_configurable_source_title_and_api(self):
        profile = deepcopy(PROFILE)
        profile["rename_first"] = "我的首页"
        fallback = profile["homepage_fallback"]
        fallback["source_key"] = "独播影视"
        for api in (None, "csp_Duboku"):
            fallback["source_api"] = api
            payload = sync.clean(upstream(), profile)
            self.assertEqual(payload["sites"][0], dict(site(a.HOME), name="我的首页"))
            a.check_home(payload, profile)
        fallback["source_api"] = "csp_AppDrama"
        with self.assertRaisesRegex(ValueError, "source_api"):
            sync.clean(upstream(), profile)
        with self.assertRaisesRegex(ValueError, "source_api"):
            a.check_home(payload, profile)

    def test_candidate_requires_configured_title_even_when_source_matches(self):
        payload = sync.clean(upstream(), PROFILE)
        payload["sites"][0]["name"] = "其他标题"
        a.check_home(payload)
        with self.assertRaisesRegex(ValueError, "显示名"):
            a.bundle(payload, PRIMARY, a.PAGES, fetch, profile=PROFILE)
        with self.assertRaisesRegex(ValueError, "显示名"):
            a.verify_assets(payload, {}.__getitem__, a.PAGES, profile=PROFILE)

    def test_malformed_source_or_wrong_home_blocks_release(self):
        for sites in ([], [{}], [site("other")], [dict(site("天堂"), type=1)]):
            with self.subTest(sites=sites), self.assertRaises(ValueError):
                sync.clean(dict(upstream(), sites=sites), PROFILE)
        for field, value in (("first_site_key", "天堂"), ("rename_first", ""),
                             ("rename_first", "  "), ("rename_first", 1),
                             ("homepage_fallback", None), ("homepage_fallback", {})):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                sync.clean(upstream(), dict(PROFILE, **{field: value}))
        for field in ("source_key", "keep_original_as", "diagnostic_name", "source_api"):
            for value in (" ", 1, " padded "):
                profile = deepcopy(PROFILE)
                profile["homepage_fallback"][field] = value
                with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, field):
                    sync.clean(upstream(), profile)

    def test_historical_home_still_requires_a_matching_site(self):
        home = dict(site(a.HOME), name="旧首页")
        source = site("独播影视")
        for sites in ([home], [home, site("other", "csp_Other")], [home, source, source],
                      [home, home], [dict(home, type=1), dict(source, type=1)], [source, home]):
            with self.subTest(sites=sites), self.assertRaises(ValueError):
                a.check_home({"spider": "jar", "sites": sites})
        with self.assertRaises(ValueError):
            a.check_home({"spider": "jar", "sites": [home, source], "lives": []})

    def test_local_release_accepts_duboku_before_first_sync(self):
        old = deepcopy(PROFILE)
        old["rename_first"] = "欢迎来到蛋壳影院"
        old["homepage_fallback"]["source_key"] = "独播影视"
        payload, files = a.bundle(sync.clean(upstream(), old), PRIMARY, a.PAGES, fetch)
        a.check_home(payload)
        self.assertEqual(PROFILE["homepage_fallback"]["source_key"], "天堂")
        with self.assertRaises(ValueError):
            a.check_home(payload, PROFILE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sync.write_changed(root, "eggtv_sync.json", a.json_bytes(SETTINGS))
            for name in a.CONFIGS:
                sync.write_changed(root, name, a.json_bytes(payload))
            for key, body in files.items():
                sync.write_changed(root, key, body)
            sync.write_changed(root, "jar/tvbox_spider.jar", JAR)
            self.assertEqual(sync.local_release(root), (a.PAGES, set(files)))

    def test_jar_matching_md5_still_requires_dex_and_actual_class(self):
        a.check_jar(JAR, MD5, [site("独播影视")])
        with self.assertRaisesRegex(ValueError, "爬虫类"):
            a.check_jar(JAR, MD5, [site("bad", "csp_Nonexistent")])
        for name in ("classes.dex", "a.class"):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as z:
                z.writestr(name, b"Lcom/github/catvod/spider/Duboku;")
            body = data.getvalue()
            with self.assertRaises(ValueError):
                a.check_jar(body, a.hashlib.md5(body).hexdigest(), [site("独播影视")])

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
