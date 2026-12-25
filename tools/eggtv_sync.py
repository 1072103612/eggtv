"""Prepare one complete TVBox release. Only explicit production runs may publish."""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __package__:
    from . import eggtv_assets as assets, retention
    from .cos_publish import Cos, retry_transient
    from .eggtv_search import audit_search
    from .verify_published import local_release, read_url
else:
    import eggtv_assets as assets
    import retention
    from cos_publish import Cos, retry_transient
    from eggtv_search import audit_search
    from verify_published import local_release, read_url


def fetch(url, timeout=60):
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username:
        raise ValueError("仅支持 HTTP(S) 上游")
    target = parsed._replace(path=quote(parsed.path, safe="/%:@+")).geturl()
    try:
        return retry_transient(lambda: read_url(target, timeout), attempts=3 if timeout >= 30 else 1)
    except HTTPError as exc:
        raise OSError(f"HTTP {exc.code} {parsed.hostname}{parsed.path}") from exc


def github_raw_base(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    parts = parsed.path.removeprefix("/").split("/")
    if (parsed.scheme != "https" or parsed.netloc != "raw.githubusercontent.com"
            or len(parts) < 4 or any(unquote(part) in ("", ".", "..") for part in parts)):
        return None
    owner, repo, ref = parts[:3]
    return owner, repo, unquote(ref), f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_github_api(owner, repo, ref, rel_path, timeout=60):
    if (not all(re.fullmatch(r"[\w.-]+", name) and name not in (".", "..") for name in (owner, repo))
            or re.search(r"[\\?#\x00-\x1f\x7f]", rel_path)
            or any(part in ("", ".", "..") for part in rel_path.split("/"))):
        raise ValueError("无效的 GitHub 路径")
    url = (f"https://api.github.com/repos/{owner}/{repo}/contents/"
           f"{quote(rel_path, safe='/')}?ref={quote(ref, safe='')}")
    request = Request(url, headers={
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "eggtv-sync/2",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    opener = build_opener(NoRedirect())

    def read():
        with opener.open(request, timeout=timeout) as response:
            data = response.read(16 * 1024**2 + 1)
            if response.status != 200 or len(data) > 16 * 1024**2:
                raise ValueError("文件过大或响应不完整")
            return data

    try:
        return retry_transient(read, attempts=3 if timeout >= 30 else 1)
    except HTTPError as exc:
        raise OSError(f"HTTP {exc.code} api.github.com/repos/{owner}/{repo}/contents/{rel_path}") from None


def clean(payload, profile):
    assets.check_profile(profile)
    assets.check_sites(payload)
    rules = profile["filter"]
    sites = {}
    for site in payload["sites"]:
        key = site["key"]
        if key in rules["block_keys"]:
            continue
        if key not in rules["keyword_exempt_keys"] and any(
                word.casefold() in site["name"].casefold() for word in rules["block_keywords"]):
            continue
        sites.setdefault(key, site)

    original = sites.pop(assets.HOME, None)
    fallback = profile["homepage_fallback"]
    source_key = fallback["source_key"]
    source_api = fallback.get("source_api")
    title = profile["rename_first"]
    source = assets.home_source(sites, source_key, source_api)
    home = dict(source, key=assets.HOME, name=title)
    if original and original.get("type") == 3:
        key = fallback["keep_original_as"]
        sites[key] = dict(original, key=key, name=fallback["diagnostic_name"], searchable=0, quickSearch=0)
    cleaned = {k: v for k, v in payload.items() if k not in rules["drop_fields"]}
    cleaned["sites"] = [home, *sites.values()]
    assets.check_home(cleaned, profile)
    return cleaned


def candidate_sources(profile, override):
    if override:
        yield urlsplit(override).hostname, override, fetch
        return
    primary = profile["upstream_url"]
    for source in [primary, *profile["upstream_fallback_urls"]]:
        yield urlsplit(source).hostname, source, fetch

    raw = github_raw_base(primary)
    if raw:
        owner, repo, ref, prefix = raw

        def load(url):
            if url.startswith(prefix) and "?" not in url and "#" not in url:
                return fetch_github_api(owner, repo, ref, unquote(url[len(prefix):]))
            return fetch(url)

        yield "api.github.com", primary, load


def candidate(settings, previous, override, base, report):
    profile = settings["tvbox"]
    attempts = report["attempts"] = []
    for host, source, load in candidate_sources(profile, override):
        attempt = {"host": host}
        attempts.append(attempt)
        try:
            upstream = json.loads(load(source))
            payload = clean(upstream, profile)
            payload, files = assets.bundle(payload, source, base, load, profile)
            options = settings["search_check"]
            payload["sites"], audit = audit_search(
                payload["sites"], options, lambda url: fetch(url, options["timeout"]), previous)
            if assets.verify_assets(payload, files.__getitem__, base, profile) != set(files):
                raise ValueError("依赖引用与候选文件不符")
            attempt.update(sites_before=len(upstream["sites"]), sites_after=len(payload["sites"]))
            report["search"] = audit
            return payload, files, audit["state"]
        except Exception as exc:
            # Retry a whole source, never combine its menu with another source's Jar.
            reason = re.split(r"(?i)https?://|[?\r\n]|(?:token|secret|password|authorization|api[_-]?key)\s*[:=]|bearer ", str(exc), 1)[0]
            attempt["error"] = f"{type(exc).__name__}: {reason}"[:180]
    details = "; ".join(f"{a['host']}: {a['error']}" for a in attempts)
    raise ValueError(f"所有上游均未通过校验，保留上一版：{details}")


def rollback(root, base, report):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    revisions = git("log", "-2", "--format=%H", "--", assets.MAIN).decode().splitlines()
    if len(revisions) < 2:
        raise ValueError("缺少可回滚的 Git 历史")
    revision = report["rollback"] = revisions[1]
    payload = json.loads(git("show", f"{revision}:{assets.MAIN}"))
    old = assets.asset_base(payload)
    keys = assets.verify_assets(payload, lambda k: (root / k).read_bytes(), old)
    # Rebuild hashes when the public domain changed since this snapshot.
    by_url = {old + "/" + quote(k): (root / k).read_bytes() for k in keys}
    payload, files = assets.bundle(payload, old + "/" + assets.MAIN, base, by_url.__getitem__)
    if git("ls-tree", "--name-only", revision, "--", "search_state.json"):
        state = json.loads(git("show", f"{revision}:search_state.json"))
    else:
        # Pre-migration releases store the search switches in the menu itself.
        prior = json.loads((root / "search_state.json").read_bytes())
        paused = {s["key"]: s for s in payload["sites"] if s.get("searchable") == 0}
        state = {k: row for k, row in prior.items() if k in paused
                 and all(row[field] == paused[k].get(field) for field in ("api", "type"))}
    return payload, files, state


def write_changed(root, key, body):
    target = root / key
    if target.is_file() and target.read_bytes() == body:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_bytes(body)
    temp.replace(target)


def sync(root, report, *, publish=False, upstream_url="", restore=False):
    live = publish and not upstream_url
    report["mode"] = "publish" if live else "dry-run"
    settings = json.loads((root / "eggtv_sync.json").read_bytes())
    assets.check_profile(settings["tvbox"])
    cos = Cos.from_env() if live else None
    base = cos.base if cos else assets.PAGES
    if restore and not upstream_url:
        payload, files, state = rollback(root, base, report)
        assets.verify_assets(payload, files.__getitem__, base)
    else:
        previous = json.loads((root / "search_state.json").read_bytes())
        payload, files, state = candidate(settings, previous, upstream_url, base, report)

    current = set(files)
    report.update(sites=len(payload["sites"]), assets=len(current), paused=len(state))
    configs = dict.fromkeys(assets.CONFIGS, assets.json_bytes(payload))
    configs["connection_test.json"] = (root / "connection_test.json").read_bytes()
    json.loads(configs["connection_test.json"])
    output = root if live else root / ".artifacts/preview"
    manifest, obsolete = None, set()
    if live:
        _, prior = local_release(root)
        manifest, obsolete = retention.plan(root, prior, current, datetime.now(timezone.utc).date())
        if cos:
            report["cos"] = cos.publish(files, configs)
    else:
        write_changed(output, "eggtv_sync.json", assets.json_bytes(settings))
        write_changed(output, "connection_test.json", configs["connection_test.json"])

    for key, body in files.items():
        write_changed(output, key, body)
    jar = next(k for k in current if k.startswith("jar/"))
    write_changed(output, "jar/tvbox_spider.jar", files[jar])
    write_changed(output, "search_state.json", assets.json_bytes(state))
    for name in reversed(assets.CONFIGS):
        write_changed(output, name, configs[name])
    local_release(output)
    if manifest:
        write_changed(output, retention.MANIFEST, assets.json_bytes(manifest))
        report["pruned"] = retention.prune(root, obsolete)
    report["status"] = "verified"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--upstream-url", default="")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    report = {"status": "failed"}
    try:
        sync(root, report, publish=args.publish, upstream_url=args.upstream_url, restore=args.rollback)
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        write_changed(root, ".artifacts/sync_report.json", assets.json_bytes(report))
        summary = (f"TVBox {report.get('mode')} · {report['status']} · 站点 {report.get('sites', '-')} · "
                   f"资产 {report.get('assets', '-')} · 暂停搜索 {report.get('paused', '-')} · "
                   f"COS 已验证 {report.get('cos', {}).get('verified', 0)} · "
                   f"清理 {report.get('pruned', {}).get('files', 0)} 个文件")
        print(summary)
        if report["status"] == "failed" and "error" in report:
            print(f"同步失败：{report['error']}")
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
                print(summary, file=stream)


if __name__ == "__main__":
    main()
