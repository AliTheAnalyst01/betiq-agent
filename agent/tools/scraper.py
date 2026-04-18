"""
Scraper — Fetches live game data from free public sources.
Uses SofaScore public API + FlashScore HTML parsing.
No API key required.
"""
import time
import sys
import httpx
from pathlib import Path
from bs4 import BeautifulSoup
from loguru import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg

SOFASCORE_BASE = _cfg["scraper"]["sofascore_url"]
DELAY = _cfg["scraper"]["request_delay_seconds"]
TIMEOUT = _cfg["scraper"]["timeout_seconds"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/html",
}


def _get(url: str) -> dict | str:
    """Polite HTTP GET with delay."""
    time.sleep(DELAY)
    resp = httpx.get(url, headers=HEADERS, timeout=TIMEOUT, follow_redirects=True)
    resp.raise_for_status()
    ct = resp.headers.get("content-type", "")
    if "json" in ct:
        return resp.json()
    return resp.text


def get_todays_football_matches() -> list[dict]:
    """
    Fetch today's football events from SofaScore public API.
    Returns list of {id, home, away, time, tournament}.
    """
    try:
        from datetime import date
        today = date.today().isoformat()
        url = f"{SOFASCORE_BASE}/sport/football/scheduled-events/{today}"
        data = _get(url)
        events = data.get("events", [])
        result = []
        for e in events:
            result.append({
                "id": e.get("id"),
                "home": e.get("homeTeam", {}).get("name", "Unknown"),
                "away": e.get("awayTeam", {}).get("name", "Unknown"),
                "tournament": e.get("tournament", {}).get("name", "Unknown"),
                "status": e.get("status", {}).get("description", "Not started"),
                "start_time": e.get("startTimestamp"),
            })
        logger.info(f"Fetched {len(result)} football matches for {today}")
        return result
    except Exception as e:
        logger.error(f"Scraper error: {e}")
        return []


def get_team_form(team_name: str, num_games: int = 5) -> dict:
    """
    Search for team and return recent form.
    Returns: {team, form: [W/D/L], goals_scored, goals_conceded, avg_odds}
    """
    try:
        # Search team
        url = f"{SOFASCORE_BASE}/search/multi/?q={team_name.replace(' ', '%20')}"
        data = _get(url)
        teams = data.get("teams", {}).get("results", [])
        if not teams:
            logger.warning(f"Team not found: {team_name}")
            return {}

        team_id = teams[0]["entity"]["id"]

        # Fetch last N events
        url = f"{SOFASCORE_BASE}/team/{team_id}/events/last/0"
        data = _get(url)
        events = data.get("events", [])[:num_games]

        form = []
        goals_scored = 0
        goals_conceded = 0

        for event in events:
            home_id = event.get("homeTeam", {}).get("id")
            home_score = event.get("homeScore", {}).get("current", 0)
            away_score = event.get("awayScore", {}).get("current", 0)

            if home_id == team_id:
                gs, gc = home_score, away_score
            else:
                gs, gc = away_score, home_score

            goals_scored += gs
            goals_conceded += gc

            if gs > gc:
                form.append("W")
            elif gs == gc:
                form.append("D")
            else:
                form.append("L")

        return {
            "team": team_name,
            "form": "".join(form),
            "goals_scored_last5": goals_scored,
            "goals_conceded_last5": goals_conceded,
            "avg_goals_per_game": round(goals_scored / max(len(form), 1), 2),
        }
    except Exception as e:
        logger.error(f"Form fetch error for {team_name}: {e}")
        return {"team": team_name, "form": "UNKNOWN", "error": str(e)}


def get_head_to_head(home_team_id: int, away_team_id: int) -> list[dict]:
    """Return last 5 H2H results between two teams."""
    try:
        url = f"{SOFASCORE_BASE}/event/{home_team_id}/h2h/{away_team_id}"
        data = _get(url)
        events = data.get("events", [])[:5]
        results = []
        for e in events:
            results.append({
                "home": e.get("homeTeam", {}).get("name"),
                "away": e.get("awayTeam", {}).get("name"),
                "score": f"{e.get('homeScore',{}).get('current',0)}-{e.get('awayScore',{}).get('current',0)}",
                "date": e.get("startTimestamp"),
            })
        return results
    except Exception as e:
        logger.error(f"H2H fetch error: {e}")
        return []
