"""Report local JS referenced by the production homepage, excluding lazy chunks."""
from html.parser import HTMLParser
from pathlib import Path
import gzip
import json
from urllib.parse import urlsplit


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = set()

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            path = urlsplit(dict(attrs).get('src') or '').path
            if path.startswith('/_next/static/') and path.endswith('.js'):
                self.assets.add(path.removeprefix('/_next/'))


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1] / 'apps/web/.next'
    parser = Scripts()
    parser.feed((root / 'server/app/index.html').read_text(encoding='utf-8'))
    if not parser.assets:
        raise SystemExit('No scripts found; inspect the build before comparing sizes.')
    assets = [(root / asset).read_bytes() for asset in sorted(parser.assets)]
    print(json.dumps(dict(count=len(assets), raw_bytes=sum(map(len, assets)),
                          gzip_bytes=sum(len(gzip.compress(a, mtime=0)) for a in assets))))
