"""Check same-site links and anchors before deployment."""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.links = set()
        self.ids = set()
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src"):
                self.links.add(value)
            if name == "id":
                self.ids.add(value)


root = Path(__file__).parent / "dist"
pages = {path: Page(path) for path in root.rglob("*.html")}
errors = []
for path, page in pages.items():
    for url in page.links:
        parts = urlsplit(url)
        if parts.scheme or parts.netloc:
            continue
        target = root / unquote(parts.path).lstrip("/") if parts.path else path
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file() or (
            parts.fragment and unquote(parts.fragment) not in pages[target].ids
        ):
            errors.append(f"{path.name} → {url}")
if errors or not pages:
    raise SystemExit(f"Invalid site or links: {errors}")
print(f"Checked {len(pages)} pages including 404")
