import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from tools.build_cdn import build


class CompleteCdnTests(unittest.TestCase):
    def test_nested_module_urls_and_content_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pages = 'https://example.github.io/tv'
            def module(name, body):
                digest = hashlib.sha256(body.encode()).hexdigest()
                path = root / 'deps' / digest / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(body)
                return pages + '/' + path.relative_to(root).as_posix()
            child = module('_child.js', 'export const value=1;')
            parent = module('parent.js', f'import {{value}} from "{child}";')
            settings = {'repo': {'raw_base': pages, 'github_repo': 'owner/tv'},
                        'profiles': {'main': {'publish_output': 'config.json'}}}
            (root / 'eggtv_sync.json').write_text(json.dumps(settings))
            original = json.dumps({'spider': pages + '/jar/test.jar;md5;abc', 'api': parent})
            (root / 'config.json').write_text(original)
            build(root)
            payload = json.loads((root / 'config_accelerated.json').read_text())
            self.assertTrue(payload['spider'].startswith('https://ghfast.top/https://raw.githubusercontent.com/owner/tv/main/jar/'))
            parent_path = root / payload['api'].split('/owner/tv/main/')[1]
            body = parent_path.read_text()
            self.assertNotIn(pages, body)
            self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), parent_path.parent.name)
            self.assertIn('/_child.js', body)
            self.assertEqual((root / 'config.json').read_text(), original)
            build(root)
            self.assertEqual(json.loads((root / 'config_accelerated.json').read_text()), payload)
            build(root, 'https://gh-proxy.com', '_accelerated_alt')
            alternate = (root / 'config_accelerated_alt.json').read_text()
            self.assertIn('https://gh-proxy.com/https://raw.githubusercontent.com/', alternate)
            self.assertNotIn('ghfast.top', alternate)
