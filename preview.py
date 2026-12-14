"""Link preview engine for InstantViewBot.

Fetches a web page (or image), extracts its metadata (Open Graph / meta tags)
and composes a polished preview card image with Pillow.

Design goals: no headless browser, few dependencies, resilient fallbacks.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont, ImageOps

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:144.0) Gecko/20100101 Firefox/144.0"
)
HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

URL_RE = re.compile(
    r"https?://(?:[a-zA-Z0-9]|[$-_@.&+]|[!*(),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+"
)
CHARSET_RE = re.compile(rb"charset=[\"']?([a-zA-Z0-9_\-]+)", re.I)

HTML_SNIFF_BYTES = 512 * 1024   # only the head is needed for metadata
MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 6 * 1024 * 1024
FETCH_TIMEOUT = 15
IMAGE_TIMEOUT = 10

CARD_W, CARD_H = 1000, 600
BAND_H = 320                      # image/gradient band height

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
)
_FONT_REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    candidates = _FONT_CANDIDATES if bold else _FONT_REGULAR_CANDIDATES
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # very old Pillow
        return ImageFont.load_default()


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #


@dataclass
class Preview:
    """Result of fetching + parsing a URL."""

    url: str
    final_url: str
    domain: str
    title: str = ""
    description: str = ""
    image: Optional[bytes] = None          # raw bytes of the site image
    image_is_direct: bool = False          # True when the URL itself is an image
    direct_ext: str = ""                   # extension for direct image downloads
    error: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error


# --------------------------------------------------------------------------- #
# Safety helpers
# --------------------------------------------------------------------------- #


def extract_url(text: str) -> str:
    """Return the first http(s) URL found in *text* ("" if none)."""
    if not text:
        return ""
    match = URL_RE.search(text)
    return match.group().rstrip(").,;:!?'\"") if match else ""


def assert_public_url(url: str) -> None:
    """Raise ValueError for non-http(s) URLs or hosts resolving to private IPs.

    This mitigates SSRF: chat users must not be able to make the bot probe
    the runner's internal network (localhost, metadata services, etc.).
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"unsupported scheme: {parsed.scheme or '?'}")
    host = parsed.hostname
    if not host:
        raise ValueError("URL without host")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve host {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError(f"host {host} resolves to a non-public address")


def _truncate(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


# --------------------------------------------------------------------------- #
# Fetching + parsing
# --------------------------------------------------------------------------- #


def _decode_html(raw: bytes, content_type: str) -> str:
    match = re.search(r"charset=([\w\-]+)", content_type, re.I)
    encoding = match.group(1) if match else None
    if not encoding:
        m = CHARSET_RE.search(raw[:4096])
        if m:
            encoding = m.group(1).decode("ascii", "ignore")
    for enc in (encoding, "utf-8", "latin-1"):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace")


def _meta(soup: BeautifulSoup, *queries) -> str:
    for attrs in queries:
        tag = soup.find(attrs=attrs)
        if tag and tag.get("content"):
            value = tag.get("content", "").strip()
            if value:
                return value
    return ""


def parse_html(final_url: str, html: str) -> tuple[str, str, str, str]:
    """Return (title, description, image_url, site_name) from HTML markup."""
    soup = BeautifulSoup(html, "html.parser")

    title = _meta(soup, {"property": "og:title"}) or _meta(soup, {"name": "twitter:title"})
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    title = _truncate(title, 160)

    description = (
        _meta(soup, {"property": "og:description"})
        or _meta(soup, {"name": "description"})
        or _meta(soup, {"name": "twitter:description"})
    )
    if not description:
        # last resort: first non-empty paragraph
        p = soup.find("p")
        if p:
            description = p.get_text(" ", strip=True)
    description = _truncate(description, 300)

    image = (
        _meta(soup, {"property": "og:image"})
        or _meta(soup, {"property": "og:image:secure_url"})
        or _meta(soup, {"name": "twitter:image"})
    )
    image = urljoin(final_url, image) if image else ""

    site_name = _meta(soup, {"property": "og:site_name"})
    return title, description, image, _truncate(site_name, 60)


def _download(url: str, limit: int, timeout: int) -> tuple[bytes, str]:
    assert_public_url(url)
    with requests.get(
        url, headers=HEADERS, timeout=timeout, stream=True, allow_redirects=True
    ) as resp:
        resp.raise_for_status()
        ctype = resp.headers.get("content-type", "").lower()
        chunks: list[bytes] = []
        size = 0
        for chunk in resp.iter_content(chunk_size=65536):
            size += len(chunk)
            if size > limit:
                raise ValueError("resource too large")
            chunks.append(chunk)
        return b"".join(chunks), ctype


def fetch_preview(url: str) -> Preview:
    """Fetch *url* and build a :class:`Preview` (never raises)."""
    try:
        assert_public_url(url)
    except ValueError as exc:
        return Preview(url=url, final_url=url, domain="", error=str(exc))

    try:
        with requests.get(
            url,
            headers=HEADERS,
            timeout=FETCH_TIMEOUT,
            stream=True,
            allow_redirects=True,
        ) as resp:
            resp.raise_for_status()
            final_url = resp.url
            domain = urlparse(final_url).hostname or urlparse(url).hostname or ""
            ctype = resp.headers.get("content-type", "").lower()

            # ---- direct image URL ---------------------------------------- #
            if ctype.startswith("image/"):
                data = b""
                size = 0
                for chunk in resp.iter_content(chunk_size=65536):
                    size += len(chunk)
                    if size > MAX_IMAGE_BYTES:
                        break
                    data += chunk
                ext = _ext_from_ctype(ctype) or _ext_from_url(final_url) or ".img"
                return Preview(
                    url=url,
                    final_url=final_url,
                    domain=domain,
                    title=Path(urlparse(final_url).path).name or domain,
                    image=data,
                    image_is_direct=True,
                    direct_ext=ext,
                )

            # ---- read a head slice for metadata --------------------------- #
            head = b""
            size = 0
            is_html = "html" in ctype or "xml" in ctype
            for chunk in resp.iter_content(chunk_size=65536):
                head += chunk
                size += len(chunk)
                if size >= HTML_SNIFF_BYTES:
                    break
            if not is_html and head.lstrip()[:1] == b"<":
                is_html = True

            if not is_html:
                # Unknown/binary type: still make a card from the URL itself.
                return Preview(
                    url=url,
                    final_url=final_url,
                    domain=domain,
                    title=Path(urlparse(final_url).path).name or domain,
                    description=f"Content type: {ctype or 'unknown'}",
                )

            html = _decode_html(head[:HTML_SNIFF_BYTES], ctype)
            title, description, image_url, site_name = parse_html(final_url, html)

            image = None
            if image_url:
                try:
                    image, _ = _download(image_url, MAX_IMAGE_BYTES, IMAGE_TIMEOUT)
                    # make sure it really is an image
                    Image.open(BytesIO(image)).verify()
                except Exception:
                    image = None

            return Preview(
                url=url,
                final_url=final_url,
                domain=domain,
                title=title or domain,
                description=description,
                image=image,
                extra={"site_name": site_name},
            )
    except Exception as exc:  # noqa: BLE001 - any network failure becomes a message
        domain = urlparse(url).hostname or ""
        return Preview(url=url, final_url=url, domain=domain, error=str(exc))


def _ext_from_ctype(ctype: str) -> str:
    main = ctype.split(";")[0].strip()
    return {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/svg+xml": ".svg",
        "image/avif": ".avif",
    }.get(main, "")


def _ext_from_url(url: str) -> str:
    path = urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"):
        if path.endswith(ext):
            return ext
    return ""


# --------------------------------------------------------------------------- #
# Card composition
# --------------------------------------------------------------------------- #


def _gradient(size: tuple[int, int], seed: str) -> Image.Image:
    """Vertical two-stop gradient derived from a seed string (domain)."""
    digest = hashlib.md5(seed.encode()).digest()
    hue = digest[0] / 255.0
    top = _hsl_to_rgb(hue, 0.68, 0.56)
    bottom = _hsl_to_rgb((hue + 0.12) % 1.0, 0.72, 0.36)
    w, h = size
    img = Image.new("RGB", (1, h))
    px = img.load()
    for y in range(h):
        t = y / max(h - 1, 1)
        px[0, y] = tuple(int(a + (b - a) * t) for a, b in zip(top, bottom))
    return img.resize((w, h))


def _hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    def hue2rgb(p: float, q: float, t: float) -> float:
        if t < 0:
            t += 1
        if t > 1:
            t -= 1
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    if s == 0:
        r = g = b = l
    else:
        q = l * (1 + s) if l < 0.5 else l + s - l * s
        p = 2 * l - q
        r = hue2rgb(p, q, h + 1 / 3)
        g = hue2rgb(p, q, h)
        b = hue2rgb(p, q, h - 1 / 3)
    return int(r * 255), int(g * 255), int(b * 255)


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if font.getlength(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) == max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and words:
        # ellipsize the last line if we ran out of room
        joined = " ".join(words)
        if font.getlength(" ".join(lines)) < font.getlength(joined):
            last = lines[-1]
            while last and font.getlength(last + "…") > width:
                last = last[:-1]
            lines[-1] = last + "…"
    return lines


def _cover_crop(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    tw, th = size
    w, h = img.size
    scale = max(tw / w, th / h)
    img = img.resize((max(int(w * scale), 1), max(int(h * scale), 1)), Image.LANCZOS)
    w, h = img.size
    left = (w - tw) // 2
    top = (h - th) // 2
    return img.crop((left, top, left + tw, top + th))


def _round_corners(img: Image.Image, radius: int, corners: tuple[bool, bool, bool, bool]) -> Image.Image:
    """Round the given corners (top-left, top-right, bottom-right, bottom-left)."""
    tl, tr, br, bl = corners
    w, h = img.size
    r = radius
    mask = Image.new("L", img.size, 255)  # start keeping everything
    draw = ImageDraw.Draw(mask)

    def punch(bbox, start, end):
        draw.rectangle(bbox, fill=0)
        draw.pieslice(bbox, start, end, fill=255)

    if tl:
        punch([0, 0, 2 * r, 2 * r], 180, 270)
    if tr:
        punch([w - 2 * r, 0, w, 2 * r], 270, 360)
    if br:
        punch([w - 2 * r, h - 2 * r, w, h], 0, 90)
    if bl:
        punch([0, h - 2 * r, 2 * r, h], 90, 180)

    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def make_card(preview: Preview, icon_path: Optional[Path], out_path: Path) -> Path:
    """Compose the 1000x600 preview card and write it as PNG to *out_path*."""
    canvas = Image.new("RGBA", (CARD_W, CARD_H), (255, 255, 255, 255))
    draw = ImageDraw.Draw(canvas)

    # ---- top band: site image or domain gradient ------------------------- #
    band: Image.Image
    if preview.image:
        try:
            src = Image.open(BytesIO(preview.image))
            src = ImageOps.exif_transpose(src)
            if src.mode in ("P", "LA"):
                src = src.convert("RGBA")
            if src.mode == "RGBA":
                bg = Image.new("RGB", src.size, (255, 255, 255))
                bg.paste(src, mask=src.split()[-1])
                src = bg
            else:
                src = src.convert("RGB")
            band = _cover_crop(src, (CARD_W, BAND_H))
        except Exception:
            band = _gradient((CARD_W, BAND_H), preview.domain or preview.url)
    else:
        band = _gradient((CARD_W, BAND_H), preview.domain or preview.url)
        # oversized initial letter as a visual anchor
        clean = preview.domain or "?"
        if clean.startswith("www."):
            clean = clean[4:]
        letter = clean[0].upper() if clean else "?"
        big = _font(260, bold=True)
        tmp = Image.new("RGBA", (CARD_W, BAND_H), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)
        tw = big.getlength(letter)
        d.text((CARD_W - tw - 60, 10), letter, font=big, fill=(255, 255, 255, 46))
        band = Image.alpha_composite(band.convert("RGBA"), tmp)

    band = _round_corners(band.convert("RGBA"), 26, (True, True, False, False))
    canvas.paste(band, (0, 0), band)

    # ---- content ---------------------------------------------------------- #
    title_font = _font(40, bold=True)
    desc_font = _font(25, bold=False)
    foot_font = _font(23, bold=False)
    brand_font = _font(22, bold=True)

    x = 42
    y = BAND_H + 30
    max_text_w = CARD_W - 2 * x

    title_lines = _wrap(preview.title or preview.domain, title_font, max_text_w, 2)
    for line in title_lines:
        draw.text((x, y), line, font=title_font, fill=(17, 24, 39))
        y += 50
    y += 6

    if preview.description:
        desc_lines = _wrap(preview.description, desc_font, max_text_w, 3)
        for line in desc_lines:
            draw.text((x, y), line, font=desc_font, fill=(107, 114, 128))
            y += 34
        y += 10

    # ---- footer ----------------------------------------------------------- #
    foot_y = CARD_H - 46
    domain = preview.domain.replace("www.", "")
    draw.ellipse([x, foot_y + 6, x + 12, foot_y + 18], fill=(139, 92, 246))
    draw.text((x + 22, foot_y), domain, font=foot_font, fill=(156, 163, 175))

    # brand at bottom-right: bot icon + name
    label = "InstantView"
    lw = brand_font.getlength(label)
    bx = CARD_W - x - lw - 38
    if icon_path and icon_path.exists():
        try:
            icon = Image.open(icon_path).convert("RGBA").resize((26, 26), Image.LANCZOS)
            canvas.paste(icon, (bx - 34, foot_y - 1), icon)
        except Exception:
            pass
    draw.text((bx, foot_y + 1), label, font=brand_font, fill=(107, 114, 128))

    # ---- border ----------------------------------------------------------- #
    draw.rounded_rectangle([1, 1, CARD_W - 2, CARD_H - 2], radius=26,
                           outline=(229, 231, 235), width=2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path


def build_caption(preview: Preview, max_desc: int = 280) -> str:
    """Human readable caption sent along with the card image."""
    title = _truncate(preview.title or preview.domain, 160)
    parts = [title]
    if preview.description:
        parts.append("")
        parts.append(_truncate(preview.description, max_desc))
    parts.append("")
    parts.append(f"\U0001F517 {preview.domain.replace('www.', '')}")
    return "\n".join(parts)
