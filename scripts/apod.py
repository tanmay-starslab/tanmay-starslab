"""NASA's Astronomy Picture of the Day, read from NASA's own feed.

The feed (science.nasa.gov/feed/apod-basic/) is the source of truth: every
entry carries its own date, title, permalink and media. Two rules keep the
profile honest:

* an entry's date always comes from the source; nothing here ever falls back
  to "today" (that once labelled yesterday's picture as today's and hid a
  stale profile behind a fresh-looking date);
* video days are real days: the still is a frame taken from the video, so
  the README always shows the current entry.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

FEED = "https://science.nasa.gov/feed/apod-basic/"
API = "https://api.nasa.gov/planetary/apod?thumbs=true&api_key={key}"
NS = {"apod": "https://science.nasa.gov/apod/", "content": "http://purl.org/rss/1.0/modules/content/"}
EASTERN = dt.timezone(dt.timedelta(hours=-4))  # APOD dates follow US Eastern; -4 or -5 both land on the same date at 04:05 UTC
# GitHub's Camo image proxy refuses images over 5 MB; keep a comfortable margin.
MAX_IMAGE_BYTES = 4_500_000
NASA_DAM_PREFIX = "https://assets.science.nasa.gov/content/dam/"
NASA_DYNAMIC_PREFIX = "https://assets.science.nasa.gov/dynamicimage/assets/"


class StaleOrBroken(RuntimeError):
    """The source gave us something we refuse to publish."""


def entry_date(item: ET.Element) -> dt.date:
    """The date the entry is for, read from the entry itself, never assumed."""
    discussion = item.findtext("apod:discussion", "", NS)
    m = re.search(r"date=(\d{6})", discussion)
    if m:
        return dt.datetime.strptime(m.group(1), "%y%m%d").date()
    m = re.search(r"apod-(\d{4})-([a-z]+)-(\d{1,2})-", item.findtext("link", ""))
    if m:
        return dt.datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%Y %B %d").date()
    pub = item.findtext("pubDate", "")
    if pub:
        return email.utils.parsedate_to_datetime(pub).astimezone(EASTERN).date()
    raise StaleOrBroken(f"feed entry {item.findtext('title')!r} carries no date")


def display_image_url(url: str) -> str:
    """Return a display-sized URL, rewriting NASA's raw DAM path to its resizer.

    assets.science.nasa.gov/content/dam/ ignores ?w=&h=&fit= and serves the
    multi-megabyte original, which exceeds GitHub Camo's 5 MB proxy limit.
    assets.science.nasa.gov/dynamicimage/assets/ honors the resize parameters.
    """
    base = re.sub(r"\?.*$", "", url.strip())
    if base.startswith(NASA_DAM_PREFIX):
        base = NASA_DYNAMIC_PREFIX + base[len(NASA_DAM_PREFIX):]
    return base + "?w=1280&h=1280&fit=clip"


def parse_feed(raw: bytes) -> list[dict]:
    """Every entry in the feed, newest first, with its media classified."""
    entries = []
    for item in ET.fromstring(raw).iter("item"):
        title = html.unescape((item.findtext("title") or "").strip())
        encoded = item.findtext("content:encoded", "", NS)
        hd = (item.findtext("apod:hdurl", "", NS) or "").strip()
        mp4 = re.search(r"https://[^\"'\s<>]+\.mp4", encoded)
        youtube = re.search(r"(?:youtube(?:-nocookie)?\.com/embed/|youtu\.be/)([\w-]{11})", encoded)
        entry = {
            "date": entry_date(item).isoformat(),
            "title": title,
            "link": (item.findtext("link") or "").strip(),
            "alt": html.unescape((item.findtext("apod:alt", "", NS) or title).strip()),
            # Most APOD pictures belong to their photographers; the profile names them.
            "credit": " ".join(html.unescape(re.sub(r"<[^>]+>", "", item.findtext("apod:credit", "", NS))).split()),
        }
        if hd:
            # A sensible display size instead of the full-resolution original.
            entry.update(kind="image", image=display_image_url(hd), source_image=hd.strip())
        elif mp4:
            entry.update(kind="video", video=mp4.group(0))
        elif youtube:
            entry.update(kind="youtube", image=f"https://img.youtube.com/vi/{youtube.group(1)}/hqdefault.jpg")
        else:
            entry.update(kind="other")
        entries.append(entry)
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries


def plausible(entry: dict) -> dict:
    """Refuse things that are clearly not a picture of the day (the API once returned NASA's logo)."""
    title = entry.get("title", "")
    image = entry.get("image", "")
    if not title or "nasa science" in title.lower():
        raise StaleOrBroken(f"implausible APOD title {title!r}")
    if not image or "logo" in image.lower():
        raise StaleOrBroken(f"implausible APOD image {image!r}")
    dt.date.fromisoformat(entry["date"])
    return entry


def video_still(url: str, out: Path) -> None:
    """Grab a frame a few seconds into the video and mark it with a play button.

    The video is downloaded first and ffmpeg reads the local file: on GitHub's
    runners ffmpeg reading the URL directly failed without saying why.
    """
    import shutil
    from urllib.request import Request, urlopen

    import imageio_ffmpeg
    from PIL import Image, ImageDraw

    exe = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        clip, frame = Path(tmp) / "clip.mp4", Path(tmp) / "frame.png"
        with urlopen(Request(url, headers={"User-Agent": "tanmay-starslab-profile-readme"}), timeout=180) as resp, \
                open(clip, "wb") as fh:
            shutil.copyfileobj(resp, fh)
        errors = []
        for offset in ("8", "2", "0"):
            proc = subprocess.run(
                [exe, "-y", "-loglevel", "warning", "-ss", offset, "-i", str(clip), "-frames:v", "1",
                 "-vf", "scale=1280:-2", str(frame)],
                capture_output=True, text=True, timeout=180,
            )
            if proc.returncode == 0 and frame.exists():
                break
            errors.append(f"at {offset}s: exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
        else:
            raise StaleOrBroken(f"could not read a frame from {url} ({clip.stat().st_size} bytes): {' | '.join(errors)}")
        img = Image.open(frame).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")
        w, h = img.size
        r = min(w, h) // 9
        cx, cy = w // 2, h // 2
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(10, 10, 12, 150), outline=(255, 255, 255, 220), width=max(2, r // 14))
        t = r * 0.42
        draw.polygon([(cx - t * 0.7, cy - t), (cx - t * 0.7, cy + t), (cx + t, cy)], fill=(255, 255, 255, 235))
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out, "JPEG", quality=82, optimize=True)


def save_resized_still(data: bytes, out: Path, max_dim: int = 1280, max_bytes: int = MAX_IMAGE_BYTES) -> None:
    """Decode `data` and write a JPEG resized to fit within GitHub's proxy limit."""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    for quality in (85, 75, 60):
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= max_bytes:
            out.write_bytes(buf.getvalue())
            return
    raise StaleOrBroken(f"resized APOD image is still over {max_bytes} bytes")


def check_remote_image(url: str, max_bytes: int = MAX_IMAGE_BYTES, timeout: int = 40) -> tuple[bool, bytes | None, str]:
    """Check that `url` serves a renderable image under `max_bytes`.

    Returns (ok, body, reason). Uses stdlib only so watchdog.py can call it
    without installing Pillow.
    """
    from urllib.request import Request, urlopen

    try:
        req = Request(url, headers={"User-Agent": "tanmay-starslab-profile-readme"})
        with urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            data = resp.read()
    except Exception as exc:  # noqa: BLE001
        return False, None, f"fetch failed: {exc!r}"
    if not ctype.startswith("image/"):
        return False, None, f"unexpected content-type {ctype!r}"
    if not data:
        return False, None, "empty image body"
    if len(data) > max_bytes:
        return False, data, f"image is {len(data) / 1_000_000:.2f} MB (limit {max_bytes / 1_000_000:.2f} MB)"
    return True, data, "ok"


def ensure_renderable(url: str, still_path: Path, still_url: str, fallback_url: str | None = None,
                      max_bytes: int = MAX_IMAGE_BYTES) -> str:
    """Return `url` if GitHub can render it, else save a resized local still and return `still_url`."""
    ok, data, reason = check_remote_image(url, max_bytes=max_bytes)
    if ok:
        return url
    print(f"::warning title=APOD image not directly renderable::{url} ({reason}); falling back to local still",
          file=sys.stderr)
    if data is not None:
        save_resized_still(data, still_path, max_bytes=max_bytes)
        return still_url
    if fallback_url and fallback_url != url:
        _, fb_data, fb_reason = check_remote_image(fallback_url, max_bytes=max_bytes)
        if fb_data is not None:
            save_resized_still(fb_data, still_path, max_bytes=max_bytes)
            return still_url
        raise StaleOrBroken(f"APOD image {url!r} failed ({reason}) and fallback {fallback_url!r} failed ({fb_reason})")
    raise StaleOrBroken(f"APOD image {url!r} is not renderable: {reason}")


def from_feed(still_path: Path, still_url: str) -> dict:
    from urllib.request import Request, urlopen

    with urlopen(Request(FEED, headers={"User-Agent": "tanmay-starslab-profile-readme"}), timeout=40) as resp:
        entries = parse_feed(resp.read())
    if not entries:
        raise StaleOrBroken("the APOD feed has no entries")
    newest = entries[0]
    if newest["kind"] == "video":
        video_still(newest["video"], still_path)
        newest["image"] = still_url
    elif newest["kind"] == "other":
        # No image we can show for today's entry: show the newest one we can,
        # under its own date and title (never relabelled as today's).
        newest = next(e for e in entries if e["kind"] in ("image", "youtube"))
    if newest["kind"] in ("image", "youtube"):
        newest["image"] = ensure_renderable(
            newest["image"], still_path, still_url, fallback_url=newest.get("source_image")
        )
    newest.pop("source_image", None)
    return plausible(newest)


def from_api(still_path: Path | None = None, still_url: str | None = None) -> dict:
    from urllib.request import Request, urlopen

    key = os.environ.get("NASA_API_KEY") or "DEMO_KEY"
    with urlopen(Request(API.format(key=key), headers={"User-Agent": "tanmay-starslab-profile-readme"}), timeout=40) as resp:
        a = json.loads(resp.read())
    image = a.get("url") if a.get("media_type") == "image" else a.get("thumbnail_url")
    image = image or ""
    if image and still_path and still_url:
        candidate = display_image_url(image) if image.startswith(NASA_DAM_PREFIX) else image
        image = ensure_renderable(candidate, still_path, still_url, fallback_url=image)
    return plausible({
        "date": a["date"], "title": a["title"].strip(), "image": image,
        "link": "https://science.nasa.gov/apod/", "kind": a.get("media_type", "image"), "alt": a["title"].strip(),
    })


def fetch(still_path: Path, still_url: str) -> dict:
    """Today's entry from the feed, with the API as a fallback. Raises if both fail."""
    try:
        return from_feed(still_path, still_url)
    except Exception as exc:  # noqa: BLE001
        print(f"::warning title=APOD feed failed::{exc!r}; trying the APOD API", file=sys.stderr)
    return from_api(still_path, still_url)


def newest_entry() -> dict:
    """The newest entry NASA has published, for the watchdog's end-to-end check."""
    from urllib.request import Request, urlopen

    with urlopen(Request(FEED, headers={"User-Agent": "tanmay-starslab-profile-watchdog"}), timeout=40) as resp:
        entries = parse_feed(resp.read())
    if not entries:
        raise StaleOrBroken("the APOD feed has no entries")
    return entries[0]
