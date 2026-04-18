"""
Odds Fetcher — The Odds API v4 integration.
Fetches live market odds across all sports, finds value bets via Kelly Criterion.

Network policy:
  - Real API always. Mock data is NEVER used in production.
  - DNS / timeout errors → retry up to 3 times with backoff.
  - If all retries fail → return [] (skip the sport cleanly).
"""
import os
import sys
import time
import httpx
from pathlib import Path
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg

BASE_URL = "https://api.the-odds-api.com/v4"
API_KEY  = os.getenv("ODDS_API_KEY", _cfg.get("odds_api", {}).get("key", ""))

# ── Supported sports grouped by category ──────────────────────────────────────
SPORTS_CATALOG = {
    "cricket": [
        "cricket_ipl",
        "cricket_psl",
        "cricket_international_t20",
        "cricket_odi",
    ],
    "football": [
        "soccer_epl",
        "soccer_uefa_champs_league",
        "soccer_spain_la_liga",
        "soccer_germany_bundesliga",
        "soccer_italy_serie_a",
        "soccer_france_ligue_one",
    ],
    "basketball": [
        "basketball_nba",
        "basketball_euroleague",
    ],
    "tennis": [
        "tennis_atp_barcelona_open",
        "tennis_atp_munich",
        "tennis_wta_stuttgart_open",
    ],
    "mma": ["mma_mixed_martial_arts"],
    "baseball": ["baseball_mlb", "baseball_kbo"],
    "rugby":    ["rugbyleague_nrl"],
    "icehockey":["icehockey_nhl"],
}


def _api_get(url: str, params: dict, timeout: int = 15,
             retries: int = 3) -> httpx.Response:
    """
    GET with automatic retry on transient network errors.
    Raises the last exception if all retries are exhausted.
    Retryable: DNS failure (getaddrinfo), connection timeout, connection reset.
    Not retried: HTTP 4xx (bad key, quota) — fail immediately.
    """
    RETRYABLE = (
        httpx.ConnectError,       # getaddrinfo / refused
        httpx.TimeoutException,   # connect or read timeout
        httpx.RemoteProtocolError,# connection reset
    )
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            r = httpx.get(url, params=params, timeout=timeout)
            r.raise_for_status()
            return r
        except RETRYABLE as e:
            last_exc = e
            wait = 2 ** attempt          # 2s, 4s, 8s
            logger.warning(
                f"Network error (attempt {attempt}/{retries}): {e} — "
                f"retrying in {wait}s..."
            )
            time.sleep(wait)
        except httpx.HTTPStatusError as e:
            # 4xx = bad key / quota exceeded — no point retrying
            raise
        except Exception as e:
            raise
    raise last_exc


def get_active_sports() -> list[dict]:
    """Return all currently in-season sports from the API."""
    try:
        r = _api_get(
            f"{BASE_URL}/sports/",
            params={"apiKey": API_KEY},
        )
        return [s for s in r.json() if s.get("active")]
    except Exception as e:
        logger.error(f"get_active_sports failed after retries: {e}")
        return []


def get_match_odds(sport_key: str, region: str = "uk") -> list[dict]:
    """
    Fetch upcoming match odds for a given sport.
    Returns list of match dicts with bookmaker odds.
    Never returns mock data — returns [] if the API is unreachable.
    """
    try:
        r = _api_get(
            f"{BASE_URL}/sports/{sport_key}/odds/",
            params={
                "apiKey":     API_KEY,
                "regions":    region,
                "markets":    "h2h",
                "oddsFormat": "decimal",
            },
        )
        remaining = r.headers.get("x-requests-remaining", "?")
        logger.debug(f"Odds fetched: {sport_key} | credits left: {remaining}")
        return r.json()
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 401:
            logger.error(f"ODDS_API_KEY invalid or missing — check .env")
        elif e.response.status_code == 422:
            logger.debug(f"{sport_key} not available in this region — skip")
        else:
            logger.error(f"get_match_odds({sport_key}) HTTP {e.response.status_code}: {e}")
        return []
    except Exception as e:
        logger.error(f"get_match_odds({sport_key}) failed after retries: {e}")
        return []


def get_best_odds(match: dict) -> dict:
    """
    From a match object, extract the best (highest) odds
    available across all bookmakers for each outcome.
    """
    best = {}
    for bookmaker in match.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            if market["key"] != "h2h":
                continue
            for outcome in market.get("outcomes", []):
                name  = outcome["name"]
                price = outcome["price"]
                if name not in best or price > best[name]["odds"]:
                    best[name] = {
                        "odds":       price,
                        "bookmaker":  bookmaker["title"],
                    }
    return best


def get_consensus_odds(match: dict) -> dict:
    """
    Average odds across all bookmakers — used as market consensus probability.
    """
    totals  = {}
    counts  = {}
    for bookmaker in match.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            if market["key"] != "h2h":
                continue
            for outcome in market.get("outcomes", []):
                name  = outcome["name"]
                price = outcome["price"]
                totals[name]  = totals.get(name, 0) + price
                counts[name]  = counts.get(name, 0) + 1
    return {
        name: round(totals[name] / counts[name], 3)
        for name in totals
        if counts[name] > 0
    }


def implied_probability(decimal_odds: float) -> float:
    """Convert decimal odds to implied probability (removes vig)."""
    if decimal_odds <= 1:
        return 1.0
    return round(1 / decimal_odds, 4)


def is_value_bet(our_prob: float, market_odds: float, min_edge: float = 0.05) -> bool:
    """
    Value bet = our estimated probability > implied probability + edge threshold.
    min_edge default 5% — only bet when we have meaningful edge.
    """
    implied = implied_probability(market_odds)
    return our_prob > (implied + min_edge)


def kelly_stake(our_prob: float, decimal_odds: float,
                bankroll: float = 100.0, fraction: float = 0.25) -> float:
    """
    Fractional Kelly Criterion stake sizing.
    fraction=0.25 = Quarter Kelly (conservative, reduces variance).
    """
    b = decimal_odds - 1          # net odds
    q = 1 - our_prob              # probability of losing
    kelly = (b * our_prob - q) / b
    if kelly <= 0:
        return 0.0
    max_stake = _cfg.get("safety", {}).get("max_stake", 10)
    raw_stake = round(bankroll * kelly * fraction, 2)
    return min(raw_stake, max_stake)


def build_value_candidates(match: dict, our_probs: dict) -> list[dict]:
    """
    Given a match and our estimated probabilities per team,
    return list of value bet candidates sorted by edge (best first).
    """
    best_odds  = get_best_odds(match)
    candidates = []

    for team, prob in our_probs.items():
        if team not in best_odds:
            continue
        odds       = best_odds[team]["odds"]
        bookmaker  = best_odds[team]["bookmaker"]
        implied    = implied_probability(odds)
        edge       = round(prob - implied, 4)
        is_value   = edge >= 0.05

        candidates.append({
            "bet_type":        team,
            "odds":            odds,
            "bookmaker":       bookmaker,
            "estimated_prob":  prob,
            "implied_prob":    implied,
            "edge":            edge,
            "is_value":        is_value,
            "suggested_stake": kelly_stake(prob, odds) if is_value else 0.0,
            "line_signal":     _line_signal(match, team),
            "reasoning":       f"Edge {edge:+.1%} | Our prob {prob:.0%} vs implied {implied:.0%}",
        })

    return sorted(candidates, key=lambda x: x["edge"], reverse=True)


def _line_signal(match: dict, team: str) -> str:
    """Detect if sharp money is moving odds (line movement signal)."""
    prices = []
    for bm in match.get("bookmakers", []):
        for mkt in bm.get("markets", []):
            if mkt["key"] != "h2h":
                continue
            for outcome in mkt.get("outcomes", []):
                if outcome["name"] == team:
                    prices.append(outcome["price"])

    if len(prices) < 3:
        return "neutral"
    spread = max(prices) - min(prices)
    if spread > 0.20:
        return "sharp"     # big disagreement = sharp money somewhere
    elif spread > 0.10:
        return "moderate"
    return "neutral"


def _mock_odds_for_tests(sport_key: str) -> list[dict]:
    """
    ONLY for unit tests — never called in production.
    Import explicitly in test scripts:
      from tools.odds_fetcher import _mock_odds_for_tests
    """
    return [{
        "id":           "mock_001",
        "sport_key":    sport_key,
        "home_team":    "Team A",
        "away_team":    "Team B",
        "commence_time":"2026-04-19T10:00:00Z",
        "bookmakers": [{
            "title": "MockBook",
            "key":   "mockbook",
            "markets": [{
                "key": "h2h",
                "outcomes": [
                    {"name": "Team A", "price": 1.90},
                    {"name": "Team B", "price": 1.95},
                ]
            }]
        }]
    }]
