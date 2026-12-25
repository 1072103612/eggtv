import hashlib
import json
import shutil
from pathlib import Path

from tools import eggtv_assets as a
from tools.verify_published import local_release

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = json.loads((ROOT / "eggtv_sync.json").read_bytes())
PRIMARY = SETTINGS["tvbox"]["upstream_url"]
BACKUP = SETTINGS["tvbox"]["upstream_fallback_urls"][0]
JAR = (ROOT / "jar/tvbox_spider.jar").read_bytes()
MD5 = hashlib.md5(JAR).hexdigest()


def site(key, api="csp_Duboku"):
    return dict(key=key, name=key, api=api, type=3)


def upstream():
    return {"spider": f"./jar/spider.jar;md5;{MD5}", "lives": ["drop"],
            "sites": [site("4k-TV"), site(a.HOME, "./js/豆瓣.js"), site("独播影视"),
                      dict(site("天堂", "csp_AppDrama"), name="天堂 • APP", ext={"appName": "电影天堂"}),
                      site("新闪雷"), site("Film", "./py/movie.py"), site("Film"),
                      site("Ext", "./cfg.json")]}


MODULES = {
    "豆瓣.js": b'import * as lib from "./dual.js"; import("./_shanglei.js");',
    "dual.js": b'import * as BUILTIN from "catvod"; export * from "./catvod.js";',
    "catvod.js": b"export class Spider {}",
    "_shanglei.js": b'import "./dual.js";import "./gbk.js";',
    "gbk.js": b"export const gbk = 1;",
    "movie.py": b"class Spider: pass",
    "cfg.json": b"{}",
}


def fetch(url, timeout=60):
    if url in (PRIMARY, BACKUP):
        return a.json_bytes(upstream())
    if url.endswith("/spider.jar"):
        return JAR
    return MODULES[url.split("/")[-1]]


def copy_release(root):
    _, keys = local_release(ROOT)
    versions = json.loads((ROOT / "retention_manifest.json").read_bytes())
    for version in versions["versions"]:
        keys.update(version["assets"])
    for key in [*a.CONFIGS, *keys, "jar/tvbox_spider.jar", "eggtv_sync.json",
                "connection_test.json", "search_state.json", "retention_manifest.json"]:
        (root / key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / key, root / key)
