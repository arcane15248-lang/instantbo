#!/usr/bin/env python3
"""Unit tests for InstantViewBot preview engine (offline, no network needed).

Run with:  python test_preview.py
Exits 0 on success — used as the CI gate of the GitHub Actions workflow.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

from preview import (
    build_caption,
    extract_url,
    make_card,
    parse_html,
    assert_public_url,
    _truncate,
    _wrap,
    _font,
    Preview,
)

PASS = 0
FAIL = 0


def ok(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def test_extract_url() -> None:
    ok("simple url", extract_url("hola https://arcanechat.me/x!") == "https://arcanechat.me/x")
    ok("no url", extract_url("solo texto") == "")
    ok("empty text", extract_url("") == "")
    ok("strips trailing punctuation", extract_url("ve https://a.com/b).") == "https://a.com/b")
    ok("http allowed", extract_url("http://example.org") == "http://example.org")
    ok("ignores ftp", extract_url("ftp://example.org") == "")


def test_truncate_and_wrap() -> None:
    ok("truncate short", _truncate("hola mundo", 100) == "hola mundo")
    t = _truncate("palabra " * 50, 40)
    ok("truncate long ends with ellipsis", t.endswith("…") and len(t) <= 41, t)
    font = _font(30, bold=True)
    lines = _wrap("una frase bastante larga con varias palabras para probar el ajuste de línea del motor", font, 300, 3)
    ok("wrap limited to max_lines", 1 <= len(lines) <= 3, str(lines))
    ok("wrap lines fit width", all(font.getlength(ln) <= 300 + 1 for ln in lines), str(lines))


def test_parse_html() -> None:
    html = """
    <html><head>
      <title>Título fallback</title>
      <meta property="og:title" content="OG Title" />
      <meta property="og:description" content="Descripción OG" />
      <meta property="og:image" content="/img/cover.png" />
      <meta property="og:site_name" content="Sitio" />
    </head><body><p>ignored</p></body></html>
    """
    title, desc, image, site = parse_html("https://example.org/page", html)
    ok("og:title wins", title == "OG Title", title)
    ok("og:description", desc == "Descripción OG", desc)
    ok("og:image resolved", image == "https://example.org/img/cover.png", image)
    ok("site_name", site == "Sitio", site)

    html2 = "<html><head><title>Solo título</title><meta name='description' content='desc meta'></head></html>"
    title2, desc2, image2, _ = parse_html("https://x.org", html2)
    ok("fallback title", title2 == "Solo título", title2)
    ok("fallback description", desc2 == "desc meta", desc2)
    ok("no image -> empty", image2 == "", image2)


def test_public_url_guard() -> None:
    for bad in (
        "http://127.0.0.1/admin",
        "http://localhost/x",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "file:///etc/passwd",
        "ftp://example.org/",
    ):
        try:
            assert_public_url(bad)
            ok(f"block {bad}", False, "was not blocked")
        except ValueError:
            ok(f"block {bad}", True)
    # public host must be accepted (no exception)
    try:
        assert_public_url("https://example.org/page")
        ok("allow public host", True)
    except ValueError as exc:
        ok("allow public host", False, str(exc))


def test_make_card_with_image() -> None:
    # synthesize a "site image"
    img = Image.new("RGB", (800, 500), (60, 90, 200))
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, "PNG")
    pv = Preview(
        url="https://site.test/a",
        final_url="https://site.test/a",
        domain="site.test",
        title="Un título de prueba suficientemente largo para envolver en dos líneas",
        description="Descripción de prueba. " * 5,
        image=buf.getvalue(),
    )
    out = Path("/tmp/test_card_img.png")
    make_card(pv, Path("icon.png"), out)
    ok("card file created", out.exists() and out.stat().st_size > 5000, str(out))
    card = Image.open(out)
    ok("card dimensions", card.size == (1000, 600), str(card.size))
    cap = build_caption(pv)
    ok("caption has title", "Un título de prueba" in cap)
    ok("caption has domain", "site.test" in cap)


def test_make_card_gradient_fallback() -> None:
    pv = Preview(
        url="https://other.test/",
        final_url="https://other.test/",
        domain="other.test",
        title="",
        description="",
        image=None,
    )
    out = Path("/tmp/test_card_grad.png")
    make_card(pv, None, out)
    ok("gradient card created", out.exists() and out.stat().st_size > 3000, str(out))
    cap = build_caption(pv)
    ok("caption uses domain as title", cap.startswith("other.test"), cap[:40])


def test_error_preview() -> None:
    pv = Preview(url="http://127.0.0.1/x", final_url="", domain="", error="blocked")
    ok("error preview not ok", not pv.ok)


def main() -> int:
    print("Running InstantViewBot unit tests…")
    test_extract_url()
    test_truncate_and_wrap()
    test_parse_html()
    test_public_url_guard()
    test_make_card_with_image()
    test_make_card_gradient_fallback()
    test_error_preview()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
