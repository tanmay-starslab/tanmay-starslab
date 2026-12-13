"""Refresh the live data of the profile: the activity figure, NASA's picture
(fetched into data/cache/apod.json; daily.py puts it in the README), the
sky badges (tonight's moon, sunset in Tempe, planets in tonight's sky, the next
meteor shower).

Each source is fetched independently. A source that fails keeps its last
good data from data/cache/, so one flaky API never blanks a section.

    GITHUB_TOKEN=... python scripts/refresh.py
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import sys
import urllib.request

import apod
import readme
from svgkit import ROOT, C, Fonts, document, esc, write

USER = "tanmay-starslab"
CACHE = ROOT / "data" / "cache"
GENERATED = ROOT / "assets" / "generated"
UA = "tanmay-starslab-profile-readme (+https://github.com/tanmay-starslab)"
THIN = " "


# --------------------------------------------------------------------------- fetching


def http(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def cached(name: str, fetch):
    """Run fetch(); on success store the result, on failure fall back to the stored copy."""
    path = CACHE / f"{name}.json"
    try:
        value = fetch()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return value
    except Exception as exc:  # noqa: BLE001 - any failure means "use the cache"
        # An Actions annotation, so a fallback shows up on the run page instead of passing silently.
        print(f"::warning title={name} fetch failed::{exc!r}; using cached data", file=sys.stderr)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return None


GITHUB_QUERY = """
query($login: String!) {
  user(login: $login) {
    pullRequests { totalCount }
    repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) { totalCount }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_github() -> dict:
    token = os.environ.get("STATS_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("no STATS_TOKEN or GITHUB_TOKEN in the environment")
    body = json.dumps({"query": GITHUB_QUERY, "variables": {"login": USER}}).encode()
    out = json.loads(http(
        "https://api.github.com/graphql",
        data=body,
        headers={"Authorization": f"bearer {token}", "Content-Type": "application/json"},
    ))
    if out.get("errors"):
        raise RuntimeError(out["errors"])
    user = out["data"]["user"]
    calendar = user["contributionsCollection"]["contributionCalendar"]
    return {
        "pull_requests": user["pullRequests"]["totalCount"],
        "repo_count": user["repositories"]["totalCount"],
        "total_contributions": calendar["totalContributions"],
        "days": [[d["date"], d["contributionCount"]] for w in calendar["weeks"] for d in w["contributionDays"]],
    }


APOD_STILL = GENERATED / "apod-still.jpg"


def fetch_apod() -> dict:
    """Today's entry from NASA's APOD feed (see apod.py); video days get a still frame."""
    return apod.fetch(APOD_STILL, "assets/generated/apod-still.jpg")


# --------------------------------------------------------------------------- the activity figure


def num(n: int) -> str:
    """SI-style digit grouping with a thin space: 3 151."""
    return f"{n:,}".replace(",", THIN)


def stats_figure(gh: dict) -> str:
    """Rolling-digit counters over a weekly activity line that draws itself."""
    fonts = Fonts()
    W, H, size = 1200, 228, 60
    days = gh["days"]
    active = sum(1 for _, c in days if c > 0)
    weeks = [sum(c for _, c in days[i : i + 7]) for i in range(0, len(days), 7)]
    counters = [
        (gh["total_contributions"], "contributions this year"),
        (active, "active days"),
        (gh["pull_requests"], "pull requests"),
        (gh["repo_count"], "public repositories"),
    ]
    cycle = 16.0
    css = [
        f"@keyframes draw{{0%{{stroke-dashoffset:1000}}22%{{stroke-dashoffset:0}}100%{{stroke-dashoffset:0}}}}"
        f".line{{stroke-dasharray:1000;animation:draw {cycle}s cubic-bezier(.3,.6,.3,1) infinite}}"
        f"@keyframes area{{0%,8%{{opacity:0}}26%,100%{{opacity:1}}}}.area{{animation:area {cycle}s ease-out infinite}}"
        "@keyframes peak{0%,100%{transform:scale(1);opacity:.9}50%{transform:scale(1.8);opacity:.25}}"
        ".peak{transform-box:fill-box;transform-origin:center;animation:peak 2s ease-in-out infinite}"
    ]
    defs = [
        f'<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{C.sky_top}"/>'
        f'<stop offset="1" stop-color="{C.sky}"/></linearGradient>'
        f'<linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{C.violet}" stop-opacity=".45"/>'
        f'<stop offset="1" stop-color="{C.violet}" stop-opacity="0"/></linearGradient>'
        f'<linearGradient id="stroke" x1="0" x2="1"><stop offset="0" stop-color="{C.violet}"/>'
        f'<stop offset="1" stop-color="{C.gold}"/></linearGradient>'
    ]
    parts = []
    digit_w = fonts.width("rm", "0", size)
    col = 0
    for i, (value, label) in enumerate(counters):
        cx, base = 150 + 300 * i, 84
        text = num(value)
        x = cx - fonts.width("rm", text, size) / 2
        for ch in text:
            if not ch.isdigit():
                fonts.use("rm", ch)
                x += fonts.width("rm", ch, size)
                continue
            d = int(ch)
            final = (20 + d) * size
            defs.append(f'<clipPath id="c{col}"><rect x="{x - 2:.1f}" y="{base - size * 0.82:.1f}" '
                        f'width="{digit_w + 4:.1f}" height="{size * 1.04:.1f}"/></clipPath>')
            stack = "".join(
                fonts.text(x, base + k * size, str(k % 10), "rm", size, C.ink) for k in range(30)
            )
            delay = 0.25 + 0.09 * col
            css.append(
                f"@keyframes r{col}{{0%,{delay / cycle * 100:.2f}%{{transform:translateY(0)}}"
                f"{(delay + 2.2) / cycle * 100:.2f}%,100%{{transform:translateY(-{final}px)}}}}"
            )
            parts.append(
                f'<g clip-path="url(#c{col})"><g style="transform:translateY(-{final}px);'
                f'animation:r{col} {cycle}s cubic-bezier(.2,.75,.25,1) infinite">{stack}</g></g>'
            )
            x += digit_w
            col += 1
        parts.append(fonts.text(cx, base + 36, label, "it", 20, C.muted, "middle"))

    # Weekly contributions, drawn like a spectrum.
    x0, x1, y0, y1 = 70, 1130, 140, 206
    top = max(weeks) or 1
    pts = [(x0 + (x1 - x0) * i / (len(weeks) - 1), y1 - (y1 - y0) * v / top) for i, v in enumerate(weeks)]
    d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f}" + "".join(
        f" C{(ax + bx) / 2:.1f},{ay:.1f} {(ax + bx) / 2:.1f},{by:.1f} {bx:.1f},{by:.1f}"
        for (ax, ay), (bx, by) in zip(pts, pts[1:])
    )
    pk = max(range(len(weeks)), key=lambda i: weeks[i])
    parts.append(f'<line x1="{x0}" y1="{y1}" x2="{x1}" y2="{y1}" stroke="{C.faint}"/>')
    parts.append(f'<path class="area" d="{d} L{x1},{y1} L{x0},{y1} Z" fill="url(#fill)"/>')
    parts.append(f'<path class="line" d="{d}" pathLength="1000" fill="none" stroke="url(#stroke)" stroke-width="2.4" stroke-linejoin="round"/>')
    parts.append(f'<circle class="peak" cx="{pts[pk][0]:.1f}" cy="{pts[pk][1]:.1f}" r="6" fill="{C.gold}"/>')
    parts.append(f'<circle cx="{pts[pk][0]:.1f}" cy="{pts[pk][1]:.1f}" r="3.5" fill="#FFFFFF"/>')

    body = (f'<defs>{"".join(defs)}</defs><rect width="{W}" height="{H}" rx="22" fill="url(#bg)"/>' + "".join(parts))
    title = ", ".join(f"{num(v)} {label}" for v, label in counters)
    return document(W, H, body, fonts, "".join(css), title=f"GitHub activity: {title}")


# --------------------------------------------------------------------------- sky badges

TEMPE = (33.4255, -111.9400)
MST = dt.timezone(dt.timedelta(hours=-7), "MST")  # Arizona keeps standard time all year
SYNODIC = 29.530588853
NEW_MOON_JD = 2451550.1  # 2000-01-06 18:14 UTC


def julian_day(t: dt.datetime) -> float:
    return t.timestamp() / 86400.0 + 2440587.5


def moon_tonight(day: dt.date) -> tuple[float, float, str]:
    """Phase (0 = new, 0.5 = full), illuminated fraction and name at 9 p.m. in Tempe.

    A mean synodic month is good to about half a day, plenty for a name.
    """
    t = dt.datetime.combine(day, dt.time(21, 0), MST)
    phase = ((julian_day(t) - NEW_MOON_JD) / SYNODIC) % 1.0
    lit = (1 - math.cos(2 * math.pi * phase)) / 2
    names = [(0.034, "new moon"), (0.216, "waxing crescent"), (0.284, "first quarter"), (0.466, "waxing gibbous"),
             (0.534, "full moon"), (0.716, "waning gibbous"), (0.784, "last quarter"), (0.966, "waning crescent"),
             (1.001, "new moon")]
    return phase, lit, next(name for limit, name in names if phase < limit)


def sunset(day: dt.date, lat: float, lon: float) -> dt.datetime:
    """Sunset from the standard sunrise equation (good to within a few minutes)."""
    jd = julian_day(dt.datetime.combine(day, dt.time(12, 0), MST))
    n = round(jd - 2451545.0 + 0.0008)
    j_star = n - lon / 360.0
    m = math.radians((357.5291 + 0.98560028 * j_star) % 360)
    c = 1.9148 * math.sin(m) + 0.0200 * math.sin(2 * m) + 0.0003 * math.sin(3 * m)
    lam = math.radians((math.degrees(m) + c + 180 + 102.9372) % 360)
    transit = 2451545.0 + j_star + 0.0053 * math.sin(m) - 0.0069 * math.sin(2 * lam)
    dec = math.asin(math.sin(lam) * math.sin(math.radians(23.4397)))
    phi = math.radians(lat)
    cos_w = (math.sin(math.radians(-0.833)) - math.sin(phi) * math.sin(dec)) / (math.cos(phi) * math.cos(dec))
    j_set = transit + math.degrees(math.acos(max(-1.0, min(1.0, cos_w)))) / 360.0
    return dt.datetime.fromtimestamp((j_set - 2440587.5) * 86400, dt.timezone.utc).astimezone(MST)


def badge(label: str, value: str, color: str, dark_text: bool, icon: str = "", title: str = "") -> str:
    """A flat-square badge drawn to sit beside the shields.io ones in the same row."""
    char = 6.7  # Verdana at 11 px, as shields.io uses
    icon_w = 16 if icon else 0
    lw = round(len(label) * char + 12)
    vw = round(len(value) * char + 12 + icon_w)
    text = "#16161A" if dark_text else "#FFFFFF"
    body = (
        f'<rect width="{lw}" height="20" fill="#16161A"/><rect x="{lw}" width="{vw}" height="20" fill="{color}"/>'
        f'<g font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11" text-rendering="geometricPrecision">'
        f'<text x="{lw / 2:.1f}" y="14" text-anchor="middle" fill="#FFFFFF">{esc(label)}</text>'
        f'<text x="{lw + icon_w + (vw - icon_w) / 2:.1f}" y="14" text-anchor="middle" fill="{text}">{esc(value)}</text></g>'
        + (f'<g transform="translate({lw + 11} 10)">{icon}</g>' if icon else "")
    )
    return document(lw + vw, 20, body, None, "", title=title or f"{label}: {value}")


def moon_icon(phase: float) -> str:
    """A 12 px moon with the terminator drawn as an ellipse."""
    r = 5.5
    k = math.cos(2 * math.pi * phase)  # 1 at new moon, -1 at full
    waxing = phase < 0.5
    # The lit limb is on the right while waxing, on the left while waning.
    limb = f"M0,{-r} A{r},{r} 0 0 {1 if waxing else 0} 0,{r}"
    term = f"A{abs(k) * r:.2f},{r} 0 0 {(0 if waxing else 1) if k > 0 else (1 if waxing else 0)} 0,{-r} Z"
    return (f'<circle r="{r}" fill="#3A3A44"/><path d="{limb} {term}" fill="#FFF6DD"/>'
            f'<circle r="{r}" fill="none" stroke="#16161A" stroke-width=".6"/>')


def refresh_badge(day: dt.date) -> str:
    """The date of the last refresh. It reaches the README only when the whole run succeeds and
    pushes, so a stale date means the refresh is failing. (The shields.io workflow badge it
    replaces timed out behind GitHub's image proxy and showed as a broken image.)"""
    return badge("daily refresh", f"✓ {day:%b} {day.day}", "#5FD6C4", True,
                 title=f"Profile last refreshed on {day:%-d %B %Y}")


def sky_badges(day: dt.date) -> dict[str, str]:
    phase, lit, name = moon_tonight(day)
    sun = sunset(day, *TEMPE)
    clock = sun.strftime("%I:%M %p").lstrip("0").lower()
    return {
        "moon.svg": badge("moon tonight", f"{name} {round(lit * 100)}%", "#E6B566", True, moon_icon(phase)),
        "sunset.svg": badge("Tempe sunset", clock, "#F08BA6", True, title=f"Sunset in Tempe, Arizona: {clock}"),
    }


# --------------------------------------------------------------------------- planets tonight

# Keplerian elements and their rates per Julian century (a au, e, I, L, long. of perihelion,
# long. of node; degrees, J2000 ecliptic) from JPL's "Approximate Positions of the Planets",
# Table 1, valid 1800-2050. Good to well under a degree, plenty for "is it up".
ELEMENTS = {
    "Mercury": ((0.38709927, 0.20563593, 7.00497902, 252.25032350, 77.45779628, 48.33076593),
                (0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081)),
    "Venus": ((0.72333566, 0.00677672, 3.39467605, 181.97909950, 131.60246718, 76.67984255),
              (0.00000390, -0.00004107, -0.00078890, 58517.81538729, 0.00268329, -0.27769418)),
    "Earth": ((1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0.0),
              (0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0.0)),
    "Mars": ((1.52371034, 0.09339410, 1.84969142, -4.55343205, -23.94362959, 49.55953891),
             (0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343)),
    "Jupiter": ((5.20288700, 0.04838624, 1.30439695, 34.39644051, 14.72847983, 100.47390909),
                (-0.00011607, -0.00013253, -0.00183714, 3034.74612775, 0.21252668, 0.20469106)),
    "Saturn": ((9.53667594, 0.05386179, 2.48599187, 49.95424423, 92.59887831, 113.66242448),
               (-0.00125060, -0.00050991, 0.00193609, 1222.49362201, -0.41897216, -0.28867794)),
}
NAKED_EYE = ("Mercury", "Venus", "Mars", "Jupiter", "Saturn")
OBLIQUITY = math.radians(23.43928)


def heliocentric(planet: str, jd: float) -> tuple[float, float, float]:
    """Heliocentric J2000 ecliptic position in au."""
    base, rate = ELEMENTS[planet]
    T = (jd - 2451545.0) / 36525
    a, e, inc, L, peri, node = (b + r * T for b, r in zip(base, rate))
    M = math.radians((L - peri + 180) % 360 - 180)
    E = M + e * math.sin(M)
    for _ in range(8):
        E -= (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
    xp, yp = a * (math.cos(E) - e), a * math.sqrt(1 - e * e) * math.sin(E)
    w, O, i = math.radians(peri - node), math.radians(node), math.radians(inc)
    cw, sw, cO, sO, ci, si = math.cos(w), math.sin(w), math.cos(O), math.sin(O), math.cos(i), math.sin(i)
    return ((cw * cO - sw * sO * ci) * xp + (-sw * cO - cw * sO * ci) * yp,
            (cw * sO + sw * cO * ci) * xp + (-sw * sO + cw * cO * ci) * yp,
            sw * si * xp + cw * si * yp)


def altitude(planet: str, t: dt.datetime, lat: float, lon: float) -> float:
    """Altitude in degrees of a planet (or "Sun") above the horizon at (lat, lon)."""
    jd = julian_day(t)
    earth = heliocentric("Earth", jd)
    body = (0.0, 0.0, 0.0) if planet == "Sun" else heliocentric(planet, jd)
    x, y, z = (b - e for b, e in zip(body, earth))
    y, z = y * math.cos(OBLIQUITY) - z * math.sin(OBLIQUITY), y * math.sin(OBLIQUITY) + z * math.cos(OBLIQUITY)
    ra, dec = math.atan2(y, x), math.atan2(z, math.hypot(x, y))
    lst = math.radians((280.46061837 + 360.98564736629 * (jd - 2451545.0) + lon) % 360)
    phi = math.radians(lat)
    return math.degrees(math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(lst - ra)))


def planets_tonight(day: dt.date, lat: float = TEMPE[0], lon: float = TEMPE[1]) -> list[str]:
    """Naked-eye planets at least 10 degrees up in a dark-enough sky (sun 6 degrees down)
    at some point between dusk and midnight."""
    t = sunset(day, lat, lon)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), MST)
    seen = set()
    while t <= end:
        if altitude("Sun", t, lat, lon) < -6:
            seen.update(p for p in NAKED_EYE if altitude(p, t, lat, lon) >= 10)
        t += dt.timedelta(minutes=10)
    return [p for p in NAKED_EYE if p in seen]


def planets_badge(day: dt.date) -> str:
    up = planets_tonight(day)
    return badge("planets tonight", " · ".join(up) if up else "none up", "#8B7BF5", False,
                 title=("Planets visible from Tempe this evening: " + ", ".join(up)) if up
                 else "No bright planets are up in Tempe's evening sky tonight")


# --------------------------------------------------------------------------- meteor showers

# Peak dates (they shift by a day at most from year to year) and the zenithal hourly
# rate under a perfectly dark sky, from the International Meteor Organization's calendar.
SHOWERS = [
    ((1, 3), "Quadrantids", 80), ((4, 22), "Lyrids", 18), ((5, 6), "Eta Aquariids", 50),
    ((7, 30), "Delta Aquariids", 25), ((8, 12), "Perseids", 100), ((10, 21), "Orionids", 20),
    ((11, 17), "Leonids", 15), ((12, 14), "Geminids", 150), ((12, 22), "Ursids", 10),
]


def next_shower(day: dt.date) -> tuple[str, int, dt.date]:
    """(name, hourly rate, peak date) of the next shower peaking today or later."""
    upcoming = [(name, rate, dt.date(day.year + k, mo, d))
                for k in (0, 1) for (mo, d), name, rate in SHOWERS if dt.date(day.year + k, mo, d) >= day]
    return min(upcoming, key=lambda shower: shower[2])


def meteor_badge(day: dt.date) -> str:
    name, rate, peak = next_shower(day)
    days = (peak - day).days
    when = "peak tonight" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
    return badge("next meteor shower", f"{name} {when}", "#ECE8F7", True,
                 title=f"The {name} peak on {peak:%-d %B}, up to about {rate} meteors an hour under a dark sky")


# --------------------------------------------------------------------------- featured repositories

FEATURED_REPOS = [
    ("halosight", "Cross-scale astrophysical gas studio (ISM, CGM, ICM, IGM) with native Rust/HDF5 + WebGL2."),
    ("cgm-atlas", "Interactive 3D multi-simulation galaxy & CGM atlas with 12-ion Voigt sightlines."),
    ("astro-resource", "Line Atlas: source-cited field guide to astrophysical spectroscopy and 184-page book."),
    ("cgm-absorption-movie", "Publication-grade movies of quasar absorption probing simulated CGM halos."),
]

LANG_COLORS = {
    "Python": "#8B7BF5",
    "Rust": "#E6B566",
    "TeX": "#5FD6C4",
    "JavaScript": "#F6D9A6",
    "TypeScript": "#7AA8FF",
    "HTML": "#F08BA6",
}


def fetch_featured() -> list[dict]:
    """Fetch live stars and language metadata for the curated flagship repos."""
    token = os.environ.get("STATS_TOKEN") or os.environ.get("GITHUB_TOKEN")
    headers = {"Authorization": f"bearer {token}"} if token else None
    out = []
    for name, fallback_desc in FEATURED_REPOS:
        data = json.loads(http(f"https://api.github.com/repos/{USER}/{name}", headers=headers))
        out.append({
            "name": name,
            "description": fallback_desc,
            "language": data.get("language") or "",
            "stars": int(data.get("stargazers_count") or 0),
            "url": data.get("html_url") or f"https://github.com/{USER}/{name}",
        })
    return out


def _wrap_text(fonts: Fonts, face: str, text: str, size: float, max_width: float, max_lines: int = 2) -> list[str]:
    words = text.split()
    lines, cur = [], ""
    for i, word in enumerate(words):
        trial = f"{cur} {word}".strip()
        if not cur or fonts.width(face, trial, size) <= max_width:
            cur = trial
            continue
        if len(lines) == max_lines - 1:
            cur = f"{cur} " + " ".join(words[i:])
            break
        lines.append(cur)
        cur = word
    if cur:
        lines.append(cur)
    if lines and fonts.width(face, lines[-1], size) > max_width:
        last = lines[-1]
        while last and fonts.width(face, last + "…", size) > max_width:
            last = last[:-1].rstrip()
        lines[-1] = last + "…"
    return lines


def featured_figure(repos: list[dict]) -> str:
    """2×2 card grid of flagship open-source and research repositories."""
    fonts = Fonts()
    W, H = 1200, 268
    pad_x, pad_y, gap = 16, 16, 18
    cw = (W - 2 * pad_x - gap) / 2
    ch = (H - 2 * pad_y - gap) / 2
    cards = []
    for i, repo in enumerate(repos[:4]):
        col, row = i % 2, i // 2
        x = pad_x + col * (cw + gap)
        y = pad_y + row * (ch + gap)
        lang = repo.get("language") or ""
        dot = LANG_COLORS.get(lang, C.muted)
        stars = int(repo.get("stars") or 0)
        meta = f"★ {stars}" if stars else ""
        cards.append(
            f'<rect class="card" x="{x:.1f}" y="{y:.1f}" width="{cw:.1f}" height="{ch:.1f}" rx="16" '
            f'fill="{C.panel}" stroke="{C.edge}" stroke-width="1.2"/>'
        )
        cards.append(fonts.text(x + 24, y + 38, repo["name"], "tt", 21, C.violet_hi))
        if lang:
            lx = x + cw - 24
            lw = fonts.width("rm", lang, 16)
            cards.append(fonts.text(lx, y + 37, lang, "rm", 16, C.muted, "end"))
            cards.append(f'<circle cx="{lx - lw - 12:.1f}" cy="{y + 32:.1f}" r="4.5" fill="{dot}"/>')
            if meta:
                cards.append(fonts.text(lx - lw - 28, y + 37, meta, "rm", 15, C.gold, "end"))
        elif meta:
            cards.append(fonts.text(x + cw - 24, y + 37, meta, "rm", 15, C.gold, "end"))
        lines = _wrap_text(fonts, "rm", repo.get("description", ""), 18, cw - 48, max_lines=2)
        for li, line in enumerate(lines):
            cards.append(fonts.text(x + 24, y + 70 + li * 25, line, "rm", 18, C.ink))
    css = "@media (prefers-color-scheme: light){.outer{stroke:#D4D4DC}.card{stroke:#2A2A34}}"
    body = (
        f'<defs><linearGradient id="fbg" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{C.sky_top}"/><stop offset="1" stop-color="{C.sky}"/></linearGradient></defs>'
        f'<rect class="outer" x="0.6" y="0.6" width="{W - 1.2:.1f}" height="{H - 1.2:.1f}" rx="22" '
        f'fill="url(#fbg)" stroke="{C.edge}" stroke-width="1.2"/>'
        + "".join(cards)
    )
    title = "Featured repositories: " + ", ".join(r["name"] for r in repos[:4])
    return document(W, H, body, fonts, css, title=title)


def featured_block(repos: list[dict]) -> str:
    links = " · ".join(
        f'<a href="{esc(r["url"])}"><code>{esc(r["name"])}</code></a>' for r in repos[:4]
    )
    alt = "Featured repositories: " + ", ".join(r["name"] for r in repos[:4])
    return (
        f'<img src="assets/generated/featured.svg" width="100%" alt="{esc(alt)}">\n'
        f'<p align="center"><sub>{links}</sub></p>'
    )


def main() -> int:
    gh = cached("github", fetch_github)
    sky = cached("apod", fetch_apod)
    featured = cached("featured", fetch_featured)
    if gh:
        write(GENERATED / "stats.svg", stats_figure(gh))
    if featured:
        write(GENERATED / "featured.svg", featured_figure(featured))
        readme.update({"FEATURED": featured_block(featured)})
    for name, svg in sky_badges(dt.datetime.now(MST).date()).items():
        write(GENERATED / name, svg)
    today = dt.datetime.now(MST).date()
    write(GENERATED / "refresh.svg", refresh_badge(today))
    write(GENERATED / "planets.svg", planets_badge(today))
    write(GENERATED / "meteors.svg", meteor_badge(today))
    # The README's sky block is written by daily.py, which also draws the day's art.
    print(f"APOD: {sky and sky.get('date')} {sky and sky.get('title')!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
