"""Build complete accelerated subscriptions, including nested JavaScript modules."""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import quote, unquote


def build(root, proxy="https://ghfast.top", suffix="_accelerated"):
    settings = json.loads((root / 'eggtv_sync.json').read_text())
    repo = settings['repo']
    pages = repo['raw_base'].rstrip('/')
    cdn = f"{proxy}/https://raw.githubusercontent.com/{repo['github_repo']}/{repo.get('branch', 'main')}"
    pattern = re.compile(re.escape(pages) + r'/deps/[0-9a-f]{64}/[^\s\"\'<>;)]+')
    converted = {}
    visiting = set()

    def dependency(match):
        url = match.group(0)
        if url in converted:
            return converted[url]
        if url in visiting:
            raise ValueError(f'Cyclic CDN dependency: {url}')
        visiting.add(url)
        path = root / unquote(url[len(pages) + 1:])
        body = path.read_bytes()
        if hashlib.sha256(body).hexdigest() != path.parent.name:
            raise ValueError(f'Dependency checksum mismatch: {path}')
        if path.suffix == '.js':
            body = rewrite(body.decode()).encode()
        target = root / 'deps' / hashlib.sha256(body).hexdigest() / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != body:
            target.write_bytes(body)
        result = cdn + '/' + quote(target.relative_to(root).as_posix(), safe='/')
        converted[url] = result
        visiting.remove(url)
        return result

    def rewrite(text):
        return pattern.sub(dependency, text).replace(pages + '/', cdn + '/')

    outputs = []
    for profile in settings['profiles'].values():
        source = root / profile['publish_output']
        output = source.with_name(source.stem + suffix + '.json')
        payload = json.loads(rewrite(source.read_text()))
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
        outputs.append(output)
    return outputs


if __name__ == '__main__':
    root = Path(__file__).resolve().parent.parent
    for output in build(root) + build(root, 'https://gh-proxy.com', '_accelerated_alt'):
        print(output.name)
