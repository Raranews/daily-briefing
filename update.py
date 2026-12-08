#!/usr/bin/env python3
"""
Daily Briefing updater.

  python3 update.py fetch   -> downloads today's headlines and newest videos
                               into data/fetched.json, and lists the videos
                               that still need a summary.
  python3 update.py build   -> writes everything into the FEED object in
                               index.html (headlines + videos + summaries).

Summaries live in data/summaries.json, keyed by YouTube video id:
  { "VIDEO_ID": { "headline": "...", "summary": "para 1\n\npara 2 ...",
                  "basis": "description" | "transcript" } }
Each morning Claude reads data/fetched.json, writes summaries for any new
videos into that file, then runs `build`.

Only uses Python's standard library, so nothing extra needs installing.
"""
import json, re, sys, html, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
INDEX = ROOT / "index.html"
FETCHED = DATA / "fetched.json"
SUMMARIES = DATA / "summaries.json"

UA = {"User-Agent": "Mozilla/5.0 (Macintosh) DailyBriefing/1.0"}

# ---------------------------------------------------------------- sources
WESTERN = [
    # BBC and DW: their official RSS feeds, in the outlets' own top-story order.
    {"name": "BBC News", "site": "https://www.bbc.com/news",
     "kind": "rss", "url": "https://feeds.bbci.co.uk/news/rss.xml"},
    # CNN stopped updating its RSS feeds in 2024, so we use CNN's official
    # Google-News sitemap instead (its newest news articles).
    {"name": "CNN", "site": "https://www.cnn.com",
     "kind": "cnn_sitemap", "url": "https://www.cnn.com/sitemap/news.xml"},
    # The Guardian: its world news section, newest first (its front-page
    # feed is mostly features and lifestyle pieces).
    {"name": "The Guardian", "site": "https://www.theguardian.com/international",
     "kind": "rss", "url": "https://www.theguardian.com/world/rss", "sort": True},
    # Fox News: its newest stories across all sections.
    {"name": "Fox News", "site": "https://www.foxnews.com",
     "kind": "rss", "url": "https://moxie.foxnews.com/google-publisher/latest.xml", "sort": True},
    {"name": "DW", "site": "https://www.dw.com/en",
     "kind": "rss", "url": "https://rss.dw.com/rdf/rss-en-top"},
]

BRICS = [
    {"name": "TASS", "country": "Russia", "site": "https://tass.com",
     "kind": "rss", "url": "https://tass.com/rss/v2.xml", "sort": True},
    # RT's own feed links to its mirror site rt-english.com (rt.com is
    # blocked in some countries).
    {"name": "RT", "country": "Russia", "site": "https://www.rt.com",
     "kind": "rss", "url": "https://www.rt.com/rss/news/", "sort": True},
    # Press TV: presstv.ir has an expired security certificate and itself
    # redirects to www.presstv.co.uk, so we use that address.
    {"name": "Press TV", "country": "Iran", "site": "https://www.presstv.co.uk",
     "kind": "rss", "url": "https://www.presstv.co.uk/rss.xml"},
    # CGTN's feed is not in date order and can lag a day behind its website.
    {"name": "CGTN", "country": "China", "site": "https://www.cgtn.com",
     "kind": "rss", "url": "https://www.cgtn.com/subscribe/rss/section/world.xml", "sort": True},
    {"name": "The Hindu", "country": "India", "site": "https://www.thehindu.com",
     "kind": "rss", "url": "https://www.thehindu.com/news/feeder/default.rss", "sort": True},
    {"name": "Agência Brasil", "country": "Brazil", "site": "https://agenciabrasil.ebc.com.br/en",
     "kind": "rss", "url": "https://agenciabrasil.ebc.com.br/en/rss/ultimasnoticias/feed.xml", "sort": True},
]

# Every channel: each full video or stream that went out in the last 24 hours,
# under its original YouTube title, with a five-paragraph summary written from
# the video's transcript. Channels with fewer than 3 new videos are topped up
# with their most recent older full episodes, so each shows at least 3.
FORMAT = {"mode": "last24h", "headline": "original", "transcript": True}
CHANNELS = [dict(c, **FORMAT) for c in [
    {"name": "Judging Freedom",  "slug": "judging-freedom",  "id": "UCDkEYb-TXJVWLvOokshtlsw"},
    {"name": "Double Down News", "slug": "double-down-news", "id": "UCeRYN0tYBQVrC2cKsxJjdow"},
    {"name": "Glenn Diesen",     "slug": "glenn-diesen",     "id": "UCZFCDIHTe9HGxtIuVDpBz7g"},
    {"name": "Chris Hedges",     "slug": "chris-hedges",     "id": "UCEATT6H3U5lu20eKPuHVN8A"},
    {"name": "The Grayzone",     "slug": "the-grayzone",     "id": "UCEXR8pRTkE2vFeJePNe9UcQ"},
    {"name": "Tucker Carlson",   "slug": "tucker-carlson",   "id": "UCGttrUON87gWfU6dMWm1fcA"},
    {"name": "George Galloway",  "slug": "george-galloway",  "id": "UCf_HItERkRB3vnkWt2RSOLg"},
]]

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
    "rss1": "http://purl.org/rss/1.0/",
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
}


# ---------------------------------------------------------------- helpers
def get(url, method="GET"):
    req = urllib.request.Request(url, headers=UA, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_xml(data):
    """Parse a feed, dropping stray control characters that some outlets
    accidentally include and that would otherwise make the feed unreadable."""
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", data))


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def item_date(it):
    from email.utils import parsedate_to_datetime
    raw = it.findtext("pubDate") or ""
    try:
        d = parsedate_to_datetime(raw)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def rss_headlines(url, n=3, sort=False):
    root = parse_xml(get(url))
    items = root.findall(".//item") or root.findall(".//rss1:item", NS)
    if sort:  # for feeds that list by time rather than editors' top stories
        items = sorted(items, key=item_date, reverse=True)
    out = []
    for it in items:
        title = it.findtext("title") or it.findtext("rss1:title", namespaces=NS)
        link = it.findtext("link") or it.findtext("rss1:link", namespaces=NS)
        title, link = clean(title), clean(link)
        if not title or not link:
            continue
        # skip video/live/audio-only items so we keep real articles
        if re.search(r"/(videos?|av|live|audios?|sounds|sports?|opinion|commentisfree|"
                     r"outkick[^/]*|entertainment|lifestyle)/", link):
            continue
        # columns and opinion pieces carry the writer's name: "Title | Name"
        if re.search(r" \| [A-Z]", title):
            continue
        # items dated in the future are scheduled, not yet news
        if item_date(it) > datetime.now(timezone.utc):
            continue
        # drop tracking codes like ?at_medium=RSS from BBC/DW links
        link = link.split("?")[0]
        # Press TV's feed links to presstv.co.uk without "www", whose
        # certificate is broken; the www address works.
        link = link.replace("https://presstv.co.uk/", "https://www.presstv.co.uk/")
        out.append({"title": title, "url": link})
        if len(out) == n:
            break
    return out


def cnn_headlines(url, n=3):
    root = parse_xml(get(url))
    rows = []
    for u in root.findall("sm:url", NS):
        loc = clean(u.findtext("sm:loc", namespaces=NS))
        title = clean(u.findtext("news:news/news:title", namespaces=NS))
        date = u.findtext("news:news/news:publication_date", namespaces=NS) or ""
        # keep news articles only: skip shopping, videos, live blogs, gallery pages
        if not title or re.search(r"/(cnn-underscored|videos?|live-news|gallery|travel|style|sport|sports|entertainment)/", loc):
            continue
        rows.append((date, {"title": title, "url": loc}))
    rows.sort(key=lambda r: r[0], reverse=True)
    return [r[1] for r in rows[:n]]


MIN_MINUTES = 15   # full episodes only: clips, Shorts and trailers are shorter
VIDEOS_PER_CHANNEL = 3


def video_info(video_id):
    """(length in minutes, time it went out) from the video's public YouTube page.
    For a live stream the time is when the stream started, not when it was
    first scheduled. Upcoming premieres and streams still live count as 0 min."""
    page = get(f"https://www.youtube.com/watch?v={video_id}").decode("utf-8", "ignore")
    if '"isUpcoming":true' in page or '"isLiveNow":true' in page:
        return 0, None
    m = re.search(r'"lengthSeconds":"(\d+)"', page)
    t = (re.search(r'"startTimestamp":"([^"]+)"', page)
         or re.search(r'"uploadDate":"([^"]+)"', page))
    return (int(m.group(1)) / 60 if m else 0), (t.group(1) if t else None)


def channel_entries(channel_id):
    """Recent uploads from three YouTube lists for the channel, newest first:
    all uploads, full-length videos only, and past live streams. Each list
    holds only its latest 15 items, so combining them reaches further back
    on channels that post many short clips."""
    tail = channel_id[2:]
    urls = [f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}",
            f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{tail}",
            f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULV{tail}"]
    now = datetime.now(timezone.utc)
    seen = {}
    for u in urls:
        try:
            root = parse_xml(get(u))
        except Exception:
            continue  # a channel without live streams has no live list
        for e in root.findall("atom:entry", NS):
            vid = e.findtext("yt:videoId", namespaces=NS)
            try:
                when = datetime.fromisoformat(e.findtext("atom:published", namespaces=NS))
            except Exception:
                continue
            if vid in seen or when > now:  # duplicate, or scheduled for later
                continue
            seen[vid] = {
                "id": vid,
                "title": clean(e.findtext("atom:title", namespaces=NS)),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "date": when.isoformat(),
                "description": (e.findtext("media:group/media:description", namespaces=NS) or "").strip(),
            }
    return sorted(seen.values(), key=lambda v: v["date"], reverse=True)


def latest_videos(channel_id, n=VIDEOS_PER_CHANNEL, min_minutes=MIN_MINUTES):
    """The channel's n newest full-length videos (at least min_minutes long)."""
    out = []
    for v in channel_entries(channel_id)[:40]:
        minutes, aired = video_info(v["id"])
        if minutes < min_minutes:
            continue
        v["minutes"] = round(minutes)
        if aired:
            v["date"] = aired
        out.append(v)
        if len(out) == n:
            break
    return out


def videos_last_24h(channel_id, hours=24, min_minutes=MIN_MINUTES):
    """Every full-length video or stream that went out in the last `hours`,
    newest first. Streams are often scheduled days ahead, so we check the
    actual start time rather than the date the stream was announced."""
    now = datetime.now(timezone.utc)
    cutoff = now.timestamp() - hours * 3600
    out = []
    for v in channel_entries(channel_id):
        if datetime.fromisoformat(v["date"]).timestamp() < cutoff - 7 * 86400:
            break  # announced more than a week before the window: too old
        minutes, aired = video_info(v["id"])
        if minutes < min_minutes or not aired:
            continue
        when = datetime.fromisoformat(aired.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when.timestamp() < cutoff:
            continue
        v["minutes"], v["date"] = round(minutes), when.isoformat()
        out.append(v)
    return sorted(out, key=lambda v: v["date"], reverse=True)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


# ---------------------------------------------------------------- commands
def fetch():
    DATA.mkdir(exist_ok=True)
    out = {"fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "western": [], "brics": [], "videos": [], "errors": []}
    for key, outlets in (("western", WESTERN), ("brics", BRICS)):
        for s in outlets:
            try:
                hs = (rss_headlines(s["url"], sort=s.get("sort", False)) if s["kind"] == "rss"
                      else cnn_headlines(s["url"]))
            except Exception as ex:
                hs = []
                out["errors"].append(f"{s['name']}: {ex}")
            row = {"name": s["name"], "site": s["site"], "headlines": hs}
            if s.get("country"):
                row["country"] = s["country"]
            out[key].append(row)
    for c in CHANNELS:
        try:
            if c.get("mode") == "last24h":
                vs = videos_last_24h(c["id"])
                for v in vs:
                    v["new"] = True
                if len(vs) < VIDEOS_PER_CHANNEL:
                    # top up to 3 with the most recent older episodes
                    have = {v["id"] for v in vs}
                    older = [v for v in latest_videos(c["id"], n=VIDEOS_PER_CHANNEL + len(vs))
                             if v["id"] not in have]
                    vs += older[:VIDEOS_PER_CHANNEL - len(vs)]
                if not any(v.get("new") for v in vs):
                    out["errors"].append(f"{c['name']}: nothing new in the last 24 hours; showing the latest episodes")
            else:
                vs = latest_videos(c["id"])
                if len(vs) < VIDEOS_PER_CHANNEL:
                    out["errors"].append(f"{c['name']}: only {len(vs)} full-length videos found")
        except Exception as ex:
            vs = []
            out["errors"].append(f"{c['name']}: {ex}")
        row = {"name": c["name"], "slug": c["slug"], "videos": vs}
        for k in ("headline", "transcript"):
            if c.get(k):
                row[k] = c[k]
        out["videos"].append(row)
    FETCHED.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    done = load_json(SUMMARIES, {})
    print(f"Saved {FETCHED.relative_to(ROOT)}")
    for w in out["western"] + out["brics"]:
        print(f"  {w['name']}: {len(w['headlines'])} headlines")
    # a transcript channel needs a summary written from the transcript, even if
    # an older description-based one exists
    need = [(c, v) for c in out["videos"] for v in c["videos"]
            if v["id"] not in done
            or (c.get("transcript") and done[v["id"]].get("basis") != "transcript")]
    print(f"Videos needing a summary: {len(need)}")
    for c, v in need:
        how = "FROM TRANSCRIPT, 5 paragraphs" if c.get("transcript") else "from description"
        print(f"  {c['name']}: {v['id']}  ({v['minutes']} min)  [{how}]  {v['title']}")
    for e in out["errors"]:
        print("  ERROR", e)


def build():
    f = load_json(FETCHED, None)
    if f is None:
        sys.exit("Run `python3 update.py fetch` first.")
    summaries = load_json(SUMMARIES, {})
    indie = []
    for c in f["videos"]:
        videos = []
        for vid in c.get("videos", []):
            s = summaries.get(vid["id"], {})
            videos.append({
                "id": vid["id"],
                "title": vid["title"] if c.get("headline") == "original"
                         else (s.get("headline") or vid["title"]),
                "originalTitle": vid["title"],
                "date": vid["date"],
                "minutes": vid.get("minutes"),
                "new": bool(vid.get("new")),
                "url": vid["url"],
                "summary": s.get("summary", ""),
                "basis": s.get("basis", ""),
            })
        indie.append({"name": c["name"], "slug": c["slug"], "videos": videos})

    feed = {
        "updated": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sections": [
            {"id": "west", "title": "Western Mainstream Media",
             "note": "3 headlines per outlet", "sources": f["western"]},
            {"id": "brics", "title": "BRICS Mainstream Media",
             "note": "Latest 3 headlines per outlet", "sources": f.get("brics", [])},
            {"id": "indie", "title": "Independent Media",
             "note": "Full episodes only, no clips", "sources": indie},
        ],
    }
    js = json.dumps(feed, ensure_ascii=False, indent=2).replace("</", "<\\/")
    page = INDEX.read_text(encoding="utf-8")
    new, n = re.subn(r"/\*FEED-START\*/.*?/\*FEED-END\*/",
                     lambda m: f"/*FEED-START*/\nconst FEED = {js};\n/*FEED-END*/",
                     page, flags=re.S)
    if n != 1:
        sys.exit("Could not find the FEED markers in index.html.")
    INDEX.write_text(new, encoding="utf-8")
    missing = sorted({c["name"] for c in indie for v in c["videos"] if not v["summary"]})
    print("index.html updated." + (f" Missing summaries: {', '.join(missing)}" if missing else ""))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"fetch": fetch, "build": build}.get(cmd, lambda: sys.exit(__doc__))()
