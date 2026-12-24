"""One current graph and at most five distinct rollback graphs, newest first."""
import hashlib
import json
import subprocess
from datetime import date, timedelta

if __package__:
    from .eggtv_assets import DEP, JAR
else:
    from eggtv_assets import DEP, JAR

MANIFEST = "retention_manifest.json"


def pack(versions):
    common = set.intersection(*(keys for _, keys in versions))
    return {"shared": sorted(common),
            "versions": [{"date": day.isoformat(), "assets": sorted(keys - common)}
                         for day, keys in versions]}


def unpack(manifest):
    return [(date.fromisoformat(v["date"]), set(manifest["shared"]) | set(v["assets"]))
            for v in manifest["versions"]]


def rotate(versions, current, today):
    if versions and versions[0][1] == current:
        return versions
    result = [(today, current)]
    for day, keys in versions:
        if len(result) == 6:
            break
        if day < today - timedelta(days=30) and len(result) >= 3:
            break
        if all(keys != saved for _, saved in result):
            result.append((day, keys))
    return result


def tracked_assets(root):
    data = subprocess.check_output(["git", "ls-files", "-z", "--", "jar", "deps"], cwd=root)
    return {key for key in data.decode().split("\0") if JAR.fullmatch(key) or DEP.fullmatch(key)}


def plan(root, previous, current, today):
    versions = unpack(json.loads((root / MANIFEST).read_bytes()))
    if not versions or versions[0][1] != previous:
        raise ValueError("留存清单与正式配置不符，拒绝清理")
    updated = rotate(versions, current, today)
    if updated is versions:
        return None, set()
    keep = set().union(*(keys for _, keys in updated))
    for key in keep - current:
        match = JAR.fullmatch(key) or DEP.fullmatch(key)
        if not match:
            raise ValueError("非法留存路径")
        digest = hashlib.md5 if key.startswith("jar/") else hashlib.sha256
        if digest((root / key).read_bytes()).hexdigest() != match[1]:
            raise ValueError(f"回滚资产损坏 {key}")
    return pack(updated), tracked_assets(root) - keep


def prune(root, obsolete):
    size = 0
    for key in sorted(obsolete):
        path = root / key
        if not (JAR.fullmatch(key) or DEP.fullmatch(key)) or path.resolve() != path.absolute():
            raise ValueError("拒绝清理非托管文件")
        size += path.stat().st_size
        path.unlink()
        if key.startswith("deps/") and not any(path.parent.iterdir()):
            path.parent.rmdir()
    return {"files": len(obsolete), "bytes": size}
