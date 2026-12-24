"""Verify the five public subscriptions and every asset reachable from them."""
import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

if __package__:
    from . import eggtv_assets as assets
else:
    import eggtv_assets as assets


def local_release(root):
    read = lambda key: (root / key).read_bytes()
    assets.check_profile(json.loads(read("eggtv_sync.json"))["tvbox"])
    body = read(assets.MAIN)
    for name in assets.CONFIGS[1:]:
        if read(name) != body:
            raise ValueError(f"兼容入口内容不一致 {name}")
    payload = json.loads(body)
    base = assets.asset_base(payload)
    keys = assets.verify_assets(payload, read, base)
    jar = next(k for k in keys if k.startswith("jar/"))
    if read("jar/tvbox_spider.jar") != read(jar):
        raise ValueError("本地爬虫与正式 Jar 不一致")
    return base, keys


def publication_targets(root):
    base, keys = local_release(root)
    targets = {}
    for host, paths in ((assets.PAGES, assets.CONFIGS), (base, sorted(keys))):
        for path in paths:
            targets[host + "/" + quote(path)] = hashlib.sha256((root / path).read_bytes()).digest()
    return targets


def read_url(url, timeout=15):
    request = Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "eggtv-sync/2"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(16 * 1024**2 + 1)
        if response.status != 200 or len(data) > 16 * 1024**2:
            raise ValueError("文件过大或响应不完整")
        return data


def wait_for_publication(root, timeout=300, interval=10, fetch=read_url):
    targets = publication_targets(root)
    deadline = time.monotonic() + timeout
    report = root / ".artifacts/publication_report.json"
    report.parent.mkdir(exist_ok=True)

    def check(url):
        try:
            if hashlib.sha256(fetch(url)).digest() != targets[url]:
                return {"url": url, "error": "内容不一致"}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"url": url, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=6) as pool:
        while True:
            failures = list(filter(None, pool.map(check, targets)))
            report.write_bytes(assets.json_bytes({"targets": len(targets), "errors": failures}))
            if not failures:
                return
            if time.monotonic() >= deadline:
                raise ValueError(f"线上仍有 {len(failures)} 个文件未通过核验")
            time.sleep(interval)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    if args.local_only:
        print(f"本地发布校验通过，共 {len(publication_targets(args.repo_root))} 个文件")
    else:
        wait_for_publication(args.repo_root)
        print("线上发布校验通过")
