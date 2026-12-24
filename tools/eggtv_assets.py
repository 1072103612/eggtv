"""Build and verify the same content-addressed dependency graph for Pages and COS."""
import ast
import hashlib
import io
import json
import re
import struct
import zipfile
import zlib
from urllib.parse import quote, unquote, urljoin, urlsplit

PAGES = "https://1072103612.github.io/eggtv"
MAIN = "tvbox_config.json"
CONFIGS = (MAIN, "tvbox_config_proxy.json", "tvbox_config_cdn.json",
           "tvbox_config_accelerated.json", "tvbox_config_accelerated_alt.json")
HOME, TITLE, SOURCE = "drpy_js_豆瓣", "欢迎来到蛋壳影院", "独播影视"
JAR = re.compile(r"jar/mirror-([a-f0-9]{32})\.jar")
DEP = re.compile(r"deps/([a-f0-9]{64})/([^/\\:\x00-\x1f]+(?:\.js|\.py|\.json))")
IMPORT = re.compile(r"""\b(?:from\s*|import\s*(?:\(\s*)?)(["'])((?:https?://|\.{0,2}/)[^"'\r\n]+|[\w@./-]+\.(?:js|json|py))\1""")


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def check_profile(profile):
    if (profile.get("first_site_key"), profile.get("rename_first"),
            profile.get("homepage_fallback", {}).get("source_key")) != (HOME, TITLE, SOURCE):
        raise ValueError("首页设置必须固定为豆瓣入口、蛋壳欢迎语和独播影视")


def check_sites(payload):
    sites = payload.get("sites")
    if not isinstance(sites, list) or not sites or not payload.get("spider"):
        raise ValueError("配置缺少站点或爬虫")
    for site in sites:
        if not isinstance(site, dict) or not all(isinstance(site.get(k), str) and site[k].strip()
                                                 for k in ("key", "name", "api")):
            raise ValueError("站点缺少标识、名称或接口")


def check_home(payload):
    check_sites(payload)
    sites = payload["sites"]
    source = next((s for s in sites if s["key"] == SOURCE), None)
    if (not source or source["api"] != "csp_Duboku" or source.get("type") != 3
            or sites[0] != dict(source, key=HOME, name=TITLE)
            or len({s["key"] for s in sites}) != len(sites) or "lives" in payload):
        raise ValueError("首页或清洗校验失败，必须使用独播影视 csp_Duboku")


def dex_classes(data):
    # Follow class_defs -> type_ids -> string_ids. A string reference alone
    # does not prove the DEX actually implements a spider.
    def word(offset):
        return struct.unpack_from("<I", data, offset)[0]

    if (not re.match(rb"dex\n\d{3}\0", data) or word(32) != len(data)
            or word(8) != zlib.adler32(data[12:]) or data[12:32] != hashlib.sha1(data[32:]).digest()):
        raise ValueError("DEX 文件头或校验和异常")
    strings, types, count, classes = word(60), word(68), word(96), word(100)
    for i in range(count):
        type_id = word(classes + 32 * i)
        string_id = word(types + 4 * type_id)
        pos = word(strings + 4 * string_id)
        while data[pos] & 128:  # skip ULEB128 string length
            pos += 1
        yield data[pos + 1:data.index(b"\0", pos + 1)]


def check_jar(body, digest, sites):
    if hashlib.md5(body).hexdigest() != digest:
        raise ValueError("Jar MD5 不一致")
    required = {f"Lcom/github/catvod/spider/{s['api'][4:]};".encode()
                for s in sites if s["api"].startswith("csp_")}
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 64 * 1024**2 or archive.testzip():
            raise ValueError("Jar 文件过大或损坏")
        if "classes.dex" not in archive.namelist():
            raise ValueError("Jar 缺少 classes.dex")
        for name in archive.namelist():
            if re.fullmatch(r"classes\d*\.dex", name):
                required.difference_update(dex_classes(archive.read(name)))
    if required:
        raise ValueError(f"Jar 缺少爬虫类 {sorted(required)}")


def resource(value):
    return urlsplit(value).path.lower().endswith((".js", ".py", ".json"))


def map_values(value, transform, field=""):
    if isinstance(value, dict):
        return {k: map_values(v, transform, k) for k, v in value.items()}
    if isinstance(value, list):
        return [map_values(v, transform, field) for v in value]
    return transform(value, field) if isinstance(value, str) else value


def check_body(body, filename):
    if not body.strip() or re.match(rb"(?is)^\s*(?:<!--.*?-->\s*)*<(?:!doctype|html)", body.removeprefix(b"\xef\xbb\xbf")):
        raise ValueError(f"依赖为空或返回网页 {filename}")
    if filename.endswith(".py"):
        ast.parse(body)
    if filename.endswith(".json"):
        json.loads(body)


def rewrite_imports(body, resolve):
    def replace(match):
        spec = match[2]
        return match[0].replace(spec, resolve(spec))
    return IMPORT.sub(replace, body.decode("utf-8")).encode()


def bundle(payload, source, base, fetch):
    """Build in memory. Compute each parent hash only after rewriting its children."""
    check_home(payload)
    assets, urls, active = {}, {}, set()
    spider, marker, digest = payload["spider"].partition(";md5;")
    if not marker or not re.fullmatch("[a-fA-F0-9]{32}", digest):
        raise ValueError("上游必须提供 Jar MD5")
    digest = digest.lower()
    jar = fetch(urljoin(source, spider))
    check_jar(jar, digest, payload["sites"])
    key = f"jar/mirror-{digest}.jar"
    assets[key] = jar

    def mirror(url):
        if url in urls:
            return urls[url]
        if url in active:
            raise ValueError("循环 JS 依赖")
        active.add(url)
        name = unquote(urlsplit(url).path.split("/")[-1])
        if not DEP.fullmatch("deps/" + "0" * 64 + "/" + name):
            raise ValueError(f"非法依赖文件名 {name}")
        body = fetch(url)
        check_body(body, name)
        if name.endswith(".js"):
            body = rewrite_imports(body, lambda spec: mirror(urljoin(url, spec)))
        path = f"deps/{hashlib.sha256(body).hexdigest()}/{name}"
        assets[path] = body
        urls[url] = base + "/" + quote(path)
        active.remove(url)
        return urls[url]

    def rewrite(value, field):
        if value.startswith(("./", "../", "//")) or (value.startswith("/") and field in
                {"api", "ext", "url", "wallpaper", "logo", "epg"}):
            value = urljoin(source, value)
        if (value.startswith(("https://", "http://")) or field in {"api", "ext", "url"}) and resource(value):
            return mirror(urljoin(source, value))
        return value

    result = map_values(payload, rewrite)
    result["spider"] = f"{base}/{key};md5;{digest}"
    return result, assets


def asset_base(payload):
    base, sep, _ = payload["spider"].rpartition("/jar/")
    if not sep or not base.startswith("https://"):
        raise ValueError("无效的资产地址")
    return base


def object_key(url, base, pattern):
    prefix = base + "/"
    key = unquote(url.removeprefix(prefix))
    if not url.startswith(prefix) or not pattern.fullmatch(key) or url != prefix + quote(key):
        raise ValueError(f"依赖未正确托管 {url}")
    return key


def verify_assets(payload, read, base):
    check_home(payload)
    url, _, digest = payload["spider"].partition(";md5;")
    jar = object_key(url, base, JAR)
    if jar != f"jar/mirror-{digest}.jar":
        raise ValueError("Jar 文件名与 MD5 不符")
    check_jar(read(jar), digest, payload["sites"])
    seen = {jar}

    def visit(url):
        key = object_key(url, base, DEP)
        if key not in seen:
            body = read(key)
            if hashlib.sha256(body).hexdigest() != key.split("/")[1]:
                raise ValueError(f"依赖校验失败 {key}")
            seen.add(key)
            check_body(body, key)
            if key.endswith(".js"):
                rewrite_imports(body, visit)
        return url

    def inspect(value, field):
        if (value.startswith(("https://", "http://", "./", "../", "//")) or field in {"api", "ext", "url"}) and resource(value):
            visit(value)
    map_values(payload, inspect)
    return seen
