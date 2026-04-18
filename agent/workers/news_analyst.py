"""
News Intelligence Agent — Real-time sports news scraper + analyzer.

Sources:
  - Google News RSS (any team/sport)
  - ESPN Cricinfo (cricket)
  - BBC Sport (football/general)
  - Sportskeeda (IPL/PSL/cricket)
  - UFC/MMA official news

Detects:
  - Player injuries / suspensions
  - Team lineup changes
  - New player additions / replacements
  - Coach changes
  - Weather/pitch conditions
  - Expert analyst opinions from major sports channels

Impact scoring:
  HIGH   → key player injured/suspended → swing 15-25% probability
  MEDIUM → rotation/minor change → swing 5-10%
  LOW    → minor news → swing 0-5%
"""

import sys
import re
import json
import httpx
from pathlib import Path
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg
from llm_client import reason_json

# ── Logger: show INFO+ in terminal, DEBUG goes to file only ──────────────────
logger.remove()                           # remove default handler
logger.add(sys.stderr, level="WARNING")  # terminal: only warnings + errors
try:
    _log_dir = Path(_cfg.get("logging", {}).get("dir", "logs"))
    _log_dir.mkdir(parents=True, exist_ok=True)
    logger.add(str(_log_dir / "news_analyst.log"), level="DEBUG",
               rotation="10 MB", retention="7 days")
except Exception:
    pass  # If log dir unavailable, silently skip file logging

# ── Dead-URL cache — probe once per process, skip forever if unreachable ──────
_dead_urls: set[str] = set()

def _probe_url(url: str, timeout: int = 3) -> bool:
    """Return True if URL is reachable. Caches failures in _dead_urls."""
    if url in _dead_urls:
        return False
    try:
        r = httpx.head(url, timeout=timeout, follow_redirects=True)
        return r.status_code < 500
    except Exception:
        _dead_urls.add(url)
        logger.debug(f"RSS source unreachable — blacklisted for this session: {url[:60]}")
        return False

# ── News Sources ─────────────────────────────────────────────────────────────

GOOGLE_NEWS_RSS  = "https://news.google.com/rss/search?q={query}&hl=en&gl=US&ceid=US:en"

# ── Intelligence query templates — each fires a separate Google News search ──
INTEL_QUERIES = {
    "injuries":    "{team} injury update ruled out doubtful",
    "suspensions": "{team} suspended banned card",
    "lineup":      "{team} confirmed lineup starting XI team news",
    "form":        "{team} recent form last 5 matches results",
    "key_players": "{team} key player performance goals assists",
    "venue":       "{team} home away record ground advantage",
    "h2h":         "{team} {opponent} head to head record history",
    "coach":       "{team} manager coach tactics press conference",
}

SOURCES = {
    "cricket": [
        "https://www.espncricinfo.com/rss/content/story/feeds/0.xml",
        "https://www.sportskeeda.com/feed",
        "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms",
    ],
    "football": [
        "https://www.bbc.co.uk/sport/football/rss.xml",
        "https://www.skysports.com/rss/12040",
    ],
    "basketball": [
        "https://www.espn.com/espn/rss/nba/news",
        "https://www.espn.com/espn/rss/nba/news",
    ],
    "baseball": [
        "https://www.espn.com/espn/rss/mlb/news",
        "https://feeds.feedburner.com/espn/mlb",
    ],
    "hockey": [
        "https://www.espn.com/espn/rss/nhl/news",
    ],
    "mma": [
        "https://www.ufc.com/rss/news",
        "https://mmajunkie.usatoday.com/feed",
    ],
    "boxing": [
        "https://www.espn.com/espn/rss/boxing/news",
    ],
    "tennis": [
        "https://www.atptour.com/en/media/rss-feed/xml-feed",
        "https://www.wtatennis.com/feed",
    ],
    "rugby": [
        "https://www.bbc.co.uk/sport/rugby-league/rss.xml",
        "https://www.nrl.com/rss/news/",
    ],
    "aussierules": [
        "https://www.afl.com.au/rss/news",
    ],
    "americanfootball": [
        "https://www.espn.com/espn/rss/nfl/news",
    ],
    "general": [
        "https://www.espn.com/espn/rss/news",
    ]
}


def _probe_all_sources() -> None:
    """
    Called once at import time. Probes every RSS URL with a 3-second timeout.
    Unreachable URLs are added to _dead_urls immediately so they are never
    retried during the actual scan — saving several seconds per team.
    """
    all_urls = {url for urls in SOURCES.values() for url in urls}
    reachable, dead = 0, 0
    for url in all_urls:
        try:
            r = httpx.head(url, timeout=3, follow_redirects=True)
            if r.status_code >= 500:
                raise httpx.HTTPStatusError("server error", request=None, response=r)
            reachable += 1
        except Exception:
            _dead_urls.add(url)
            dead += 1
            logger.debug(f"RSS pre-probe failed — blacklisted: {url[:60]}")

    if dead:
        logger.debug(f"RSS probe complete: {reachable} reachable, {dead} blacklisted for this session")


# Run probe on module import (runs exactly once per process)
_probe_all_sources()

# ── Articles to IGNORE — fantasy/prediction noise ────────────────────────────
NOISE_PATTERNS = [
    "dream11", "fantasy cricket", "fantasy tips", "my11circle",
    "who will win today", "match prediction", "ipl fantasy",
    "bet tips", "fantasy team", "dream team", "playing 11 prediction",
    "top picks", "best picks", "free bet", "accumulator tips",
]

# ── Keyword banks — each maps to a news category ─────────────────────────────
INJURY_KEYWORDS = [
    "injured", "injury", "ruled out", "suspended", "banned",
    "withdrawn", "pulled out", "concussion", "fracture", "hamstring",
    "surgery", "sidelined", "unavailable", "doubtful", "late fitness test",
    "defensive crisis", "star ruled out", "out for", "misses out",
    "limped off", "knock", "strain", "tear", "ACL", "ligament",
]

SUSPENSION_KEYWORDS = [
    "suspended", "banned", "red card", "accumulated yellows",
    "serving suspension", "cup-tied", "ineligible",
]

FORM_KEYWORDS = [
    "winning streak", "unbeaten", "losing streak", "poor form",
    "form slump", "struggling", "last 5", "last five", "recent results",
    "on a run", "without a win", "consecutive", "momentum",
    "clean sheet", "goals scored", "goals conceded",
]

LINEUP_KEYWORDS = [
    "lineup", "starting xi", "confirmed team", "team news", "predicted xi",
    "rotation", "rested", "debut", "bench", "squad", "formation",
    "playing from the start", "dropped", "recalled",
]

KEY_PLAYER_KEYWORDS = [
    "captain", "star player", "top scorer", "goal machine",
    "in form", "hat-trick", "man of the match", "key man",
    "playmaker", "striker", "goalkeeper", "defender",
    "assist", "goal", "brace", "performance",
]

VENUE_KEYWORDS = [
    "home record", "away record", "home advantage", "fortress",
    "ground", "stadium", "pitch", "surface", "turf", "altitude",
    "travel", "fans", "crowd", "atmosphere",
]

H2H_KEYWORDS = [
    "head to head", "h2h", "rivalry", "never beaten", "dominates",
    "historically", "last meeting", "previous encounter",
    "past record", "unbeaten against",
]

POSITIVE_KEYWORDS = [
    "returns", "fit", "recovered", "back in", "available",
    "in form", "confident", "dominant", "winning streak",
    "unbeaten", "strong form", "sharp", "excellent form",
    "back to fitness", "declared fit",
]

COACH_KEYWORDS = [
    "manager says", "coach confirms", "press conference",
    "tactical", "formation change", "strategy", "approach",
    "motivated", "confidence boost", "prepared",
]

# Combined high-impact = injuries + suspensions
HIGH_IMPACT_KEYWORDS  = INJURY_KEYWORDS + SUSPENSION_KEYWORDS
MEDIUM_IMPACT_KEYWORDS = FORM_KEYWORDS + LINEUP_KEYWORDS + KEY_PLAYER_KEYWORDS + COACH_KEYWORDS

ANALYST_CHANNELS = [
    "espn", "sky sports", "bbc sport", "cricbuzz", "sportskeeda",
    "cricinfo", "fox sports", "star sports", "willow tv",
    "geo super", "ary sports", "ten sports"
]


def fetch_rss(url: str, timeout: int = 5) -> list[dict]:
    """
    Fetch and parse an RSS feed. Returns list of articles.
    Skips URLs that already failed this session (dead-URL cache).
    """
    # Fast-skip known dead URLs — no network call at all
    if url in _dead_urls:
        return []

    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; BettingAgent/1.0)"}
        r = httpx.get(url, headers=headers, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "lxml-xml")
        items = []
        for item in soup.find_all("item")[:20]:  # Max 20 articles
            title   = item.find("title")
            desc    = item.find("description")
            pubdate = item.find("pubDate")
            link    = item.find("link")
            items.append({
                "title":     title.text.strip()   if title   else "",
                "desc":      desc.text.strip()    if desc    else "",
                "published": pubdate.text.strip() if pubdate else "",
                "link":      link.text.strip()    if link    else "",
            })
        return items
    except httpx.ConnectError:
        # DNS failure / unreachable — blacklist immediately, no retries
        _dead_urls.add(url)
        logger.debug(f"RSS source unreachable (blacklisted): {url[:60]}")
        return []
    except httpx.TimeoutException:
        _dead_urls.add(url)
        logger.debug(f"RSS source timed out (blacklisted): {url[:60]}")
        return []
    except Exception as e:
        # Other errors (4xx, parse errors) — log but don't blacklist permanently
        logger.debug(f"RSS fetch skipped ({url[:50]}): {type(e).__name__}")
        return []


def fetch_google_news(team_name: str, sport: str = "") -> list[dict]:
    """Fetch Google News RSS for a specific team (general query)."""
    query    = f"{team_name} {sport} team news".replace(" ", "+")
    url      = GOOGLE_NEWS_RSS.format(query=query)
    articles = fetch_rss(url)
    logger.debug(f"Google News: {len(articles)} articles for '{team_name}'")
    return articles


def _google_query(query: str) -> list[dict]:
    """Fire a targeted Google News search and return articles."""
    url = GOOGLE_NEWS_RSS.format(query=query.replace(" ", "+"))
    return fetch_rss(url, timeout=6)


def build_team_intelligence(team: str, opponent: str, sport: str,
                             hours: int = 72) -> dict:
    """
    Deep team intelligence scan — fires 8 targeted Google News queries
    per team to collect everything that impacts match outcome:

      injuries, suspensions, lineup, form, key players,
      venue record, H2H history, coach/manager news

    Returns a structured dict with categorised intelligence.
    """
    intel: dict[str, list[str]] = {
        "injuries":    [],
        "suspensions": [],
        "lineup":      [],
        "form":        [],
        "key_players": [],
        "venue":       [],
        "h2h":         [],
        "coach":       [],
        "other":       [],
    }
    seen_titles: set[str] = set()

    def _add(category: str, articles: list[dict]):
        for art in articles:
            if _is_noise(art):
                continue
            title = art["title"].strip()
            key   = title[:55].lower()
            if key in seen_titles or len(title) < 10:
                continue
            if not is_recent(art.get("published", ""), hours):
                continue
            # Relevance check — must mention the team
            text = (title + " " + art.get("desc", "")).lower()
            team_lower = team.lower()
            team_words = [w for w in team_lower.split()
                          if len(w) > 3 and w not in {
                              "united", "city", "rangers", "rovers", "athletic",
                              "sporting", "sport", "club", "fc", "sc", "ac",
                              "real", "super", "kings", "giants", "stars", "warriors",
                          }]
            if not (team_lower in text or any(w in text for w in team_words)):
                continue
            seen_titles.add(key)
            intel[category].append(title)

    # ── Fire targeted searches ────────────────────────────────────────────────
    for category, template in INTEL_QUERIES.items():
        query = template.format(team=team, opponent=opponent)
        arts  = _google_query(query)
        _add(category, arts)

    # ── Also pull from sport-specific RSS ────────────────────────────────────
    sport_cat = _map_sport_category(sport)
    for rss_url in SOURCES.get(sport_cat, []):
        arts = fetch_rss(rss_url)
        for art in arts:
            text = (art["title"] + " " + art.get("desc", "")).lower()
            t    = art["title"].strip()
            key  = t[:55].lower()
            if key in seen_titles or len(t) < 10:
                continue
            team_lower = team.lower()
            if team_lower not in text:
                continue
            if not is_recent(art.get("published", ""), hours):
                continue
            seen_titles.add(key)
            # Categorise by keyword match
            t_lower = t.lower()
            if any(kw in t_lower for kw in INJURY_KEYWORDS):
                intel["injuries"].append(t)
            elif any(kw in t_lower for kw in SUSPENSION_KEYWORDS):
                intel["suspensions"].append(t)
            elif any(kw in t_lower for kw in FORM_KEYWORDS):
                intel["form"].append(t)
            elif any(kw in t_lower for kw in LINEUP_KEYWORDS):
                intel["lineup"].append(t)
            elif any(kw in t_lower for kw in KEY_PLAYER_KEYWORDS):
                intel["key_players"].append(t)
            elif any(kw in t_lower for kw in VENUE_KEYWORDS):
                intel["venue"].append(t)
            else:
                intel["other"].append(t)

    # ── Deduplicate & cap each category ──────────────────────────────────────
    for cat in intel:
        intel[cat] = intel[cat][:5]

    total = sum(len(v) for v in intel.values())
    logger.debug(f"Team intelligence for {team}: {total} signals across {len([k for k,v in intel.items() if v])} categories")
    return intel


def format_team_intel(team: str, intel: dict) -> list[str]:
    """
    Format team intelligence dict into display lines.
    Returns list of strings ready to print.
    """
    ICONS = {
        "injuries":    ("🤕", "INJURIES / ABSENCES"),
        "suspensions": ("🚫", "SUSPENSIONS"),
        "lineup":      ("📋", "LINEUP / TEAM NEWS"),
        "form":        ("📈", "RECENT FORM"),
        "key_players": ("⭐", "KEY PLAYERS"),
        "venue":       ("🏟️", "VENUE / GROUND FACTOR"),
        "h2h":         ("⚔️", "HEAD TO HEAD"),
        "coach":       ("🧑‍💼", "COACH / MANAGER NEWS"),
        "other":       ("📰", "OTHER NEWS"),
    }
    lines = []
    found_anything = False
    for category, items in intel.items():
        if not items:
            continue
        found_anything = True
        icon, label = ICONS.get(category, ("📌", category.upper()))
        lines.append(f"    {icon} {label}:")
        for item in items[:3]:
            trimmed = item[:80] + ("…" if len(item) > 80 else "")
            lines.append(f"       • {trimmed}")
    if not found_anything:
        lines.append("    ✅ No significant news found")
    return lines


def is_recent(pub_date_str: str, hours: int = 48) -> bool:
    """Check if article is within last N hours."""
    if not pub_date_str:
        return True  # Assume recent if no date
    try:
        # Try common RSS date formats
        for fmt in [
            "%a, %d %b %Y %H:%M:%S %z",
            "%a, %d %b %Y %H:%M:%S GMT",
            "%Y-%m-%dT%H:%M:%SZ",
        ]:
            try:
                pub = datetime.strptime(pub_date_str.strip(), fmt)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
                cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
                return pub >= cutoff
            except ValueError:
                continue
    except Exception:
        pass
    return True  # Default: include if can't parse


def extract_news_for_team(team_name: str, sport: str, hours: int = 48) -> list[dict]:
    """
    Collect all recent news articles about a specific team.
    Combines Google News + sport-specific RSS feeds.
    """
    all_articles = []

    # 1. Google News (most comprehensive)
    google_arts = fetch_google_news(team_name, sport)
    all_articles.extend(google_arts)

    # 2. Sport-specific RSS
    sport_cat = _map_sport_category(sport)
    for rss_url in SOURCES.get(sport_cat, []):
        arts = fetch_rss(rss_url)
        # Filter to only team-relevant articles
        team_lower = team_name.lower()
        relevant = [
            a for a in arts
            if team_lower in a["title"].lower() or team_lower in a["desc"].lower()
        ]
        all_articles.extend(relevant)

    # Filter to recent only
    recent = [a for a in all_articles if is_recent(a["published"], hours)]

    # Filter: must actually mention the team name (catches false positives from Google)
    team_lower = team_name.lower()
    # Generic words that appear in many team names — avoid false positives
    GENERIC_WORDS = {"united", "city", "rangers", "rovers", "wanderers", "athletic",
                     "sport", "sporting", "club", "fc", "sc", "ac", "real", "super",
                     "kings", "giants", "stars", "warriors", "bulls"}
    # Use most distinctive part: prefer full name match, fall back to longest unique word
    team_words = [w for w in team_lower.split() if len(w) > 3 and w not in GENERIC_WORDS]
    if not team_words:
        # No distinctive word — use full team name as phrase
        team_words = [team_lower]
    relevant = []
    for a in recent:
        text = (a["title"] + " " + a.get("desc", "")).lower()
        # Must contain full team name OR the most distinctive word
        if team_lower in text or any(w in text for w in team_words):
            relevant.append(a)

    # Deduplicate by title
    seen   = set()
    unique = []
    for a in relevant:
        key = a["title"][:60].lower()
        if key not in seen:
            seen.add(key)
            unique.append(a)

    logger.debug(f"News for {team_name}: {len(unique)} recent unique articles")
    return unique[:15]  # Max 15 articles per team


def _is_noise(article: dict) -> bool:
    """Returns True if article is fantasy/prediction noise — not real news."""
    text = (article["title"] + " " + article.get("desc", "")).lower()
    return any(pat in text for pat in NOISE_PATTERNS)


def score_article_impact(article: dict) -> dict:
    """
    Score a single article's impact on match outcome.
    Returns impact level and detected signals.
    """
    # Ignore fantasy/prediction noise articles
    if _is_noise(article):
        return {
            "title":        article["title"],
            "impact":       "LOW",
            "prob_swing":   0.0,
            "keywords":     [],
            "positive":     False,
            "from_analyst": False,
            "source":       article.get("link", "")[:80],
        }

    text = (article["title"] + " " + article["desc"]).lower()

    high_hits    = [kw for kw in HIGH_IMPACT_KEYWORDS   if kw in text]
    medium_hits  = [kw for kw in MEDIUM_IMPACT_KEYWORDS if kw in text]
    positive_hits= [kw for kw in POSITIVE_KEYWORDS      if kw in text]
    analyst_hits = [ch for ch in ANALYST_CHANNELS        if ch in text]

    if high_hits:
        impact = "HIGH"
        prob_swing = -0.15  # Assume negative unless positive context
        if positive_hits:
            prob_swing = +0.10  # Player returning = boost
    elif medium_hits:
        impact = "MEDIUM"
        prob_swing = -0.07
        if positive_hits:
            prob_swing = +0.05
    else:
        impact = "LOW"
        prob_swing = 0.0

    return {
        "title":        article["title"],
        "impact":       impact,
        "prob_swing":   prob_swing,
        "keywords":     high_hits + medium_hits,
        "positive":     bool(positive_hits),
        "from_analyst": bool(analyst_hits),
        "source":       article.get("link", "")[:80],
    }


def analyze_news_impact(
    home_team: str,
    away_team: str,
    sport: str,
    hours: int = 48
) -> dict:
    """
    Main function — fetches news for both teams,
    scores impact, uses Qwen3 for final assessment.

    Returns:
    {
      "home_news_summary": str,
      "away_news_summary": str,
      "home_prob_adjustment": float,   # -0.20 to +0.15
      "away_prob_adjustment": float,
      "key_alerts": [str],
      "overall_risk": "HIGH"/"MEDIUM"/"LOW",
      "recommendation_modifier": str,
      "raw_articles": {...}
    }
    """
    logger.info(f"News analysis: {home_team} vs {away_team} ({sport})")

    # Fetch news for both teams
    home_articles = extract_news_for_team(home_team, sport, hours)
    away_articles = extract_news_for_team(away_team, sport, hours)

    # Score each article
    home_scored = [score_article_impact(a) for a in home_articles]
    away_scored = [score_article_impact(a) for a in away_articles]

    # High impact alerts
    home_alerts = [s for s in home_scored if s["impact"] in ["HIGH", "MEDIUM"]]
    away_alerts = [s for s in away_scored if s["impact"] in ["HIGH", "MEDIUM"]]

    # Net probability adjustment (sum of swings, capped)
    home_adj = max(-0.25, min(0.15, sum(s["prob_swing"] for s in home_scored)))
    away_adj = max(-0.25, min(0.15, sum(s["prob_swing"] for s in away_scored)))

    # If no real news found — use mock for testing
    if not home_articles and not away_articles:
        logger.warning("No news found — using minimal assessment")
        return _minimal_news_result(home_team, away_team)

    # Build context for Qwen3
    home_headlines = [a["title"] for a in home_articles[:8]]
    away_headlines = [a["title"] for a in away_articles[:8]]

    context = {
        "home_team":       home_team,
        "away_team":       away_team,
        "sport":           sport,
        "home_headlines":  home_headlines,
        "away_headlines":  away_headlines,
        "home_high_alerts": [s["title"] for s in home_alerts if s["impact"] == "HIGH"],
        "away_high_alerts": [s["title"] for s in away_alerts if s["impact"] == "HIGH"],
        "home_prob_adjustment_raw": round(home_adj, 3),
        "away_prob_adjustment_raw": round(away_adj, 3),
    }

    prompt = """
    Analyze the following real-time sports news for an upcoming match.

    Your job:
    1. Identify the most impactful news (injuries, suspensions, key player returns)
    2. Assess how this shifts the win probability for each team
    3. Flag any external factors that statistical models would miss
    4. Give an overall risk level for betting on this match

    Return JSON:
    {
      "home_news_summary": "2-3 sentence summary of key home team news",
      "away_news_summary": "2-3 sentence summary of key away team news",
      "home_prob_adjustment": float between -0.25 and +0.15,
      "away_prob_adjustment": float between -0.25 and +0.15,
      "key_alerts": ["alert1", "alert2"],
      "overall_risk": "HIGH" or "MEDIUM" or "LOW",
      "recommendation_modifier": "INCREASE_CONFIDENCE" or "DECREASE_CONFIDENCE" or "BLOCK_BET" or "NEUTRAL",
      "reasoning": "Why these adjustments were made"
    }
    """

    try:
        result = reason_json(prompt, context)
        result["raw_home_articles"] = len(home_articles)
        result["raw_away_articles"] = len(away_articles)
        result["home_high_alerts"]  = [s["title"] for s in home_alerts]
        result["away_high_alerts"]  = [s["title"] for s in away_alerts]
        logger.info(
            f"News impact: home_adj={result.get('home_prob_adjustment',0):+.2f} "
            f"away_adj={result.get('away_prob_adjustment',0):+.2f} "
            f"risk={result.get('overall_risk','?')}"
        )
        return result
    except Exception as e:
        logger.error(f"News LLM analysis failed: {e}")
        return _minimal_news_result(home_team, away_team)


def _map_sport_category(sport_key: str) -> str:
    """Map any sport API key to its RSS news category."""
    k = sport_key.lower()
    if any(x in k for x in ["cricket", "ipl", "psl", "t20", "odi"]):
        return "cricket"
    if any(x in k for x in ["soccer", "football", "epl", "liga", "bundesliga",
                              "serie", "ligue", "eredivisie", "libertadores",
                              "champions", "europa", "mls", "fa_cup"]):
        return "football"
    if any(x in k for x in ["basketball", "nba", "euroleague", "wnba"]):
        return "basketball"
    if any(x in k for x in ["baseball", "mlb", "kbo", "npb"]):
        return "baseball"
    if any(x in k for x in ["icehockey", "nhl", "hockey"]):
        return "hockey"
    if any(x in k for x in ["mma", "ufc"]):
        return "mma"
    if "boxing" in k:
        return "boxing"
    if any(x in k for x in ["tennis", "atp", "wta"]):
        return "tennis"
    if any(x in k for x in ["rugby", "nrl"]):
        return "rugby"
    if any(x in k for x in ["afl", "aussierules"]):
        return "aussierules"
    if any(x in k for x in ["americanfootball", "nfl", "ufl", "ncaaf"]):
        return "americanfootball"
    return "general"


def _minimal_news_result(home: str, away: str) -> dict:
    """Return neutral result when no news is available."""
    return {
        "home_news_summary":    f"No significant recent news found for {home}.",
        "away_news_summary":    f"No significant recent news found for {away}.",
        "home_prob_adjustment": 0.0,
        "away_prob_adjustment": 0.0,
        "key_alerts":           [],
        "overall_risk":         "LOW",
        "recommendation_modifier": "NEUTRAL",
        "reasoning":            "No news impact detected — rely on statistical analysis.",
        "raw_home_articles":    0,
        "raw_away_articles":    0,
    }
