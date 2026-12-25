import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from tests.fixtures import PRIMARY, ROOT, SETTINGS, copy_release, fetch, upstream
from tools import cos_publish as cos, eggtv_assets as a, eggtv_sync as sync

ENV = {"TENCENT_COS_SECRET_ID": "unit-id", "TENCENT_COS_SECRET_KEY": "unit-key",
       "TENCENT_COS_BUCKET": "bucket-test"}


def response(data=b""):
    result = MagicMock()
    result.__enter__.return_value = result
    result.status = 200
    result.headers = {"Content-Length": str(len(data))}
    result.read.return_value = data
    return result


@patch.dict(os.environ, ENV, clear=True)
class CosTests(unittest.TestCase):
    def test_missing_settings_skip_and_keep_pages(self):
        for key in ENV:
            with patch.dict(os.environ, {key: ""}):
                self.assertIsNone(cos.Cos.from_env())
        with patch.dict(os.environ, {}, clear=True), patch.object(sync, "fetch", side_effect=fetch):
            with tempfile.TemporaryDirectory() as tmp, patch.object(sync.retention, "tracked_assets", return_value=set()):
                root = Path(tmp)
                copy_release(root)
                with patch.object(cos.Cos, "publish") as publish:
                    sync.sync(root, {}, publish=True)
                    publish.assert_not_called()
                self.assertEqual(sync.local_release(root)[0], a.PAGES)

    def test_signature_utf8_path_and_encoded_sorted_headers(self):
        auth = cos.authorization("PUT", "deps/测试.js", {"host": "bucket.test", "content-type": "text/plain"},
                                 "unit-id", "unit-key", 1700000000)
        self.assertEqual(auth, "q-sign-algorithm=sha1&q-ak=unit-id&q-sign-time=1699999940;1700000900"
                         "&q-key-time=1699999940;1700000900&q-header-list=content-type;host"
                         "&q-url-param-list=&q-signature=d4b3572ddf31410cbdc790ccd627dbadf8f9da7e")

    def test_nested_rewrite_and_custom_domain_rehash_parents(self):
        client = cos.Cos.from_env()
        self.assertEqual(client.base, "https://bucket-test.cos.ap-guangzhou.myqcloud.com")
        with patch.dict(os.environ, {"TENCENT_COS_BASE_URL": "https://media.test/tv/"}):
            custom = cos.Cos.from_env()
        self.assertEqual(custom.host, client.host)
        self.assertEqual(custom.base, "https://media.test/tv")
        payload = sync.clean(upstream(), SETTINGS["tvbox"])
        _, pages = a.bundle(payload, PRIMARY, a.PAGES, fetch)
        config, files = a.bundle(payload, PRIMARY, custom.base, fetch)
        self.assertTrue(config["spider"].startswith(custom.base + "/jar/"))
        self.assertEqual(a.verify_assets(config, files.__getitem__, custom.base), set(files))
        by_name = {Path(k).name: k for k in files}
        for name in ("豆瓣.js", "_shanglei.js", "dual.js"):
            self.assertNotIn(by_name[name], pages)
            self.assertIn(custom.base.encode(), files[by_name[name]])
        for name in ("gbk.js", "catvod.js", "movie.py", "cfg.json"):
            self.assertIn(by_name[name], pages)
        self.assertIn(b'from "catvod"', files[by_name["dual.js"]])

    def test_real_graph_survives_domain_change_and_publication(self):
        import json
        old, keys = sync.local_release(ROOT)
        original = json.loads((ROOT / a.MAIN).read_bytes())
        source = {old + "/" + quote(k): (ROOT / k).read_bytes() for k in keys}
        base = "https://new-media.example.test"
        config, files = a.bundle(original, old + "/" + a.MAIN, base, source.__getitem__)
        self.assertEqual(a.verify_assets(config, files.__getitem__, base), set(files))
        self.assertEqual(len(files), len(keys))
        self.assertNotIn(old + "/deps/", str(config))
        dual = next(data for k, data in files.items() if k.endswith("/dual.js"))
        self.assertIn((base + "/deps/").encode(), dual)
        self.assertIn(b"/catvod.js", dual)

    def test_successful_cos_release_uses_same_bytes_for_all_destinations(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sync, "fetch", side_effect=fetch), \
                patch.object(sync.retention, "tracked_assets", return_value=set()), \
                patch.object(cos.Cos, "publish", return_value={"verified": 8}) as publish:
            root = Path(tmp)
            copy_release(root)
            sync.sync(root, {}, publish=True)
            files, configs = publish.call_args.args
            self.assertEqual(set(configs), {*a.CONFIGS, "connection_test.json"})
            self.assertEqual(sync.local_release(root), (cos.Cos.from_env().base, set(files)))
            for name, body in {**files, **configs}.items():
                self.assertEqual(body, (root / name).read_bytes())

    def test_order_head_dedup_cache_and_anonymous_public_get(self):
        with patch.dict(os.environ, {"TENCENT_COS_BASE_URL": "https://media.test"}):
            client = cos.Cos.from_env()
        files = {"jar/a": b"jar", "deps/测试.js": b"ok", "deps/b": b"updated"}
        configs = dict.fromkeys([*a.CONFIGS, "connection_test.json"], b"{}")
        events = []

        def endpoint(req, timeout):
            if isinstance(req, str):
                events.append(("GET", req))
                return response(next(v for k, v in files.items() if req == client.base + "/" + quote(k)))
            self.assertIn("q-signature=", req.get_header("Authorization"))
            self.assertTrue(req.full_url.startswith("https://" + client.host + "/"))
            events.append((req.method, req.selector))
            if req.method == "HEAD":
                if req.selector == "/jar/a":
                    raise HTTPError(req.full_url, 404, "absent", {}, None)
                return response(b"ok")
            cache = cos.SHORT if req.selector[1:] in configs else cos.IMMUTABLE
            self.assertEqual(req.get_header("Cache-control"), cache)
            self.assertTrue(req.get_header("Content-md5"))
            return response()

        client.open = endpoint
        stats = client.publish(files, configs)
        self.assertEqual(stats, {"uploaded": 2, "verified": 3, "configs": 6})
        self.assertEqual([m for m, _ in events], ["HEAD", "PUT", "HEAD", "HEAD", "PUT"] + ["GET"] * 3 + ["PUT"] * 6)
        self.assertEqual(events[-1], ("PUT", "/" + a.MAIN))
        self.assertEqual({k[1:] for _, k in events[-6:]}, set(configs))

    @patch("time.sleep")
    def test_put_retries_with_fresh_signatures(self, sleep):
        client = cos.Cos.from_env()
        client.open = MagicMock(side_effect=[TimeoutError(), HTTPError("", 502, "", {}, None), response()])
        with patch("time.time", side_effect=[100, 101, 103]):
            client.request("PUT", "jar/a", b"jar", cos.IMMUTABLE)
        self.assertEqual(sleep.call_args_list, [call(1), call(2)])
        for sent, now in zip(client.open.call_args_list, [100, 101, 103], strict=True):
            self.assertEqual(sent.kwargs, {"timeout": 120})
            auth = sent.args[0].get_header("Authorization")
            self.assertIn(f"q-sign-time={now - 60};{now + 900}&", auth)
            self.assertIn("q-header-list=cache-control;content-md5;content-type;host&", auth)

    @patch("time.sleep")
    def test_put_exhaustion_reports_only_key_and_reason(self, sleep):
        client = cos.Cos.from_env()
        client.open = MagicMock(side_effect=TimeoutError("unit-key"))
        with self.assertRaisesRegex(OSError, "^COS PUT 失败 jar/a: TimeoutError$"):
            client.request("PUT", "jar/a", b"jar", cos.IMMUTABLE)
        self.assertEqual(client.open.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch("time.sleep")
    def test_head_permanent_http_errors(self, sleep):
        client = cos.Cos.from_env()
        for code in (403, 404):
            client.open = MagicMock(side_effect=HTTPError("", code, "", {}, None))
            with self.assertRaises(HTTPError):
                client.request("HEAD", "jar/a")
            client.open.assert_called_once()
            self.assertEqual(client.open.call_args.kwargs["timeout"], 60)
        sleep.assert_not_called()

    @patch("time.sleep")
    def test_public_get_retries_only_the_failed_read(self, sleep):
        client = cos.Cos.from_env()
        failed = response()
        failed.read.side_effect = URLError("reset")
        client.open = MagicMock(side_effect=[response(b"jar"), failed, response(b"jar")])
        client.publish({"jar/a": b"jar"}, {})
        self.assertEqual(client.open.call_args_list[1:], [call(client.base + "/jar/a", timeout=60)] * 2)
        sleep.assert_called_once_with(1)

    @patch("time.sleep")
    def test_public_read_failure_blocks_all_config_puts(self, sleep):
        for data in (b"bad", b"", b"longer"):
            client = cos.Cos.from_env()
            client.open = MagicMock(return_value=response(data))
            client.request = MagicMock(return_value=3)
            with self.assertRaises(ValueError):
                client.publish({"jar/a": b"jar"}, {a.MAIN: b"{}"})
            client.request.assert_called_once_with("HEAD", "jar/a")

            client.open.assert_called_once()
        sleep.assert_not_called()

    def test_permission_error_is_not_a_missing_object(self):
        client = cos.Cos.from_env()
        client.request = MagicMock(side_effect=HTTPError("", 403, "forbidden", {}, None))
        with self.assertRaises(HTTPError):
            client.publish({"jar/a": b"jar"}, {a.MAIN: b"{}"})
        client.request.assert_called_once_with("HEAD", "jar/a")

    @patch("time.sleep")
    def test_upload_or_public_failure_never_promotes_candidate(self, sleep):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sync, "fetch", side_effect=fetch), \
                patch.object(sync.retention, "tracked_assets", return_value=set()):
            root = Path(tmp)
            copy_release(root)
            before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            for method in ("PUT", "GET"):
                with patch.object(cos.Cos, "request", side_effect=(
                        [0, OSError("upload failed")] if method == "PUT" else None), return_value=0), \
                        patch.object(cos, "build_opener") as opener:
                    opener.return_value.open.side_effect = OSError("public read failed")
                    with self.assertRaises(OSError):
                        sync.sync(root, {}, publish=True)
                self.assertEqual(before, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
