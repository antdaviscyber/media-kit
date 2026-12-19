"""
Refreshes data/metrics.json from the Metricool API.

Secret needed (GitHub Actions secret, or an environment variable locally):
  METRICOOL_TOKEN   Metricool > Account settings > API

The user and brand IDs are not secret, so they default to the values below.

Everything is calculated from Metricool (window = the 60 days ending yesterday, UK time):
  Instagram: followers, reel views, reels published, average views and reach per
             reel, engagement rate, likes, comments, shares, saves, top five
             reels, audience gender, age and countries.
  TikTok:    followers, views, posts published, average views per post,
             engagement rate, likes, comments, shares, net new followers,
             top five videos.
  Facebook:  page followers (timelines, metric fbFollowers), plus reel views,
             reels published and average views per reel (reels/facebook).
             Optional and non-blocking: followers and reels are looked up
             separately, so one can refresh even if the other fails.
  LinkedIn:  followers (personal profile). Optional: if Metricool does not return it,
             the last good figure is kept and the rest of the refresh carries on.
  Growth:    the Instagram growth chart and the "+36K" headline.

Totals count posts PUBLISHED inside the window, because that is how Metricool
reports them. Instagram's and TikTok's own dashboards count views that happened
inside the window on any post, so they read higher when an older post keeps
getting views.

Engagement is worked out per post: Instagram divides interactions by each reel's
reach, TikTok divides by views. Both read lower than a rate over unique viewers.

Figures Metricool cannot supply (TikTok unique and new viewers, For You share,
TikTok audience, non-follower share, reposts) are removed from metrics.json
rather than left to go stale. The podcast block is a fixed record of a show
that has finished, so it is left as written.

If any Instagram or TikTok call fails the script exits with an error and
metrics.json is untouched, so the page never shows half-updated numbers.
"""
import json
import os
import re
import sys
import datetime as dt
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

TOKEN = os.environ.get("METRICOOL_TOKEN")
USER_ID = os.environ.get("METRICOOL_USER_ID", "5018589")
BLOG_ID = os.environ.get("METRICOOL_BLOG_ID", "6516035")
BASE = "https://app.metricool.com/api/v2/analytics"
TZ_NAME = "Europe/London"
DAYS = 60

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "metrics.json")

COUNTRIES = {
    "GB": "United Kingdom", "US": "United States", "AU": "Australia", "CA": "Canada",
    "IE": "Ireland", "DE": "Germany", "FR": "France", "IN": "India", "NZ": "New Zealand",
    "NL": "Netherlands", "ES": "Spain", "IT": "Italy", "SE": "Sweden", "NO": "Norway",
    "DK": "Denmark", "FI": "Finland", "BE": "Belgium", "CH": "Switzerland", "PT": "Portugal",
    "ZA": "South Africa", "BR": "Brazil", "SG": "Singapore", "AE": "United Arab Emirates",
    "PL": "Poland", "IL": "Israel", "KE": "Kenya", "NG": "Nigeria", "PK": "Pakistan",
    "PH": "Philippines", "MY": "Malaysia", "JP": "Japan", "MX": "Mexico", "AT": "Austria",
}


def api(path, **params):
    """GET one analytics endpoint and return the decoded JSON."""
    if not TOKEN:
        raise RuntimeError("METRICOOL_TOKEN is not set")
    query = {"userId": USER_ID, "blogId": BLOG_ID, **params}
    url = f"{BASE}/{path}?{urllib.parse.urlencode(query)}"
    req = urllib.request.Request(url, headers={
        "X-Mc-Auth": TOKEN,
        "Accept": "application/json",
        "User-Agent": "media-kit-metrics/1.0",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def rows(payload):
    """Metricool wraps lists as {"data": [...]}."""
    return payload.get("data", []) if isinstance(payload, dict) else payload


def total(items, key):
    return sum(float(i.get(key) or 0) for i in items)


def latest_and_earliest(timeline):
    """Return (earliest, latest) values from a timelines response, by timestamp."""
    pts = []
    for series in rows(timeline):
        for p in series.get("values", []):
            when = dt.datetime.strptime(p["dateTime"], "%Y-%m-%dT%H:%M:%S%z")
            pts.append((when, float(p["value"])))
    if not pts:
        raise RuntimeError("timeline came back empty")
    pts.sort()
    return pts[0][1], pts[-1][1]


def clean_caption(text):
    text = re.sub(r"[#@]\w+", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def shorten(text, limit):
    text = text.strip().rstrip(".")
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;: ") + "..."


def title_and_desc(raw):
    sentences = re.split(r"(?<=[.!?])\s+", clean_caption(raw))
    sentences = [s for s in sentences if s]
    title = shorten(sentences[0], 70) if sentences else "Untitled"
    desc = shorten(sentences[1], 120) if len(sentences) > 1 else ""
    return title, desc


def top_videos(items, date_of, text_of, views_of, n=5):
    best = sorted(items, key=views_of, reverse=True)[:n]
    out = []
    for item in best:
        title, desc = title_and_desc(text_of(item))
        out.append({
            "title": title,
            "desc": desc,
            "views": int(views_of(item)),
            "date": date_of(item),
        })
    return out


def kfmt(v):
    if v < 100000:
        return f"{v / 1000:.1f}".rstrip("0").rstrip(".") + "K"
    return f"{round(v / 1000)}K"


def main(path=PATH):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    now = dt.datetime.now(ZoneInfo(TZ_NAME))
    today = now.date()
    end = today - dt.timedelta(days=1)
    start = end - dt.timedelta(days=DAYS - 1)
    frm, to = f"{start.isoformat()}T00:00:00", f"{end.isoformat()}T23:59:59"
    label = f"{start.day} {start:%B} to {end.day} {end:%B %Y}"
    window = {"start": start.isoformat(), "end": end.isoformat(), "days": DAYS, "label": label}

    # ---- Instagram ----
    reels = rows(api("reels/instagram", **{"from": frm, "to": to}))
    if not reels:
        raise
