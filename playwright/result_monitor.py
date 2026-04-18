"""
Result Monitor — Polls pending bets for WIN/LOSS outcome.
Runs on a schedule. When result confirmed:
  1. Calls /outcome on the agent API
  2. If LOSS → agent triggers punishment memory automatically

Polling strategy:
  - Check every 5 minutes for bets placed in last 24h with PENDING outcome
  - SofaScore API to get final score
  - Compare against bet_type to determine WIN/LOSS
"""
import time
import httpx
import sqlite3
import yaml
import os
from datetime import datetime, timedelta
from loguru import logger
from apscheduler.schedulers.background import BlockingScheduler

with open("/app/config.yaml") as f:
    _cfg = yaml.safe_load(f)

AGENT_URL = os.getenv("AGENT_URL", "http://betting-agent:8000")
DB_PATH = _cfg["memory"]["blacklist_db"]
SOFASCORE_BASE = _cfg["scraper"]["sofascore_url"]

client = httpx.Client(timeout=15)


def get_pending_bets() -> list[dict]:
    """Fetch bets with PENDING outcome from the last 24h."""
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cutoff = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        rows = conn.execute(
            """SELECT * FROM bet_history
               WHERE outcome='PENDING' AND decision='BET'
               AND timestamp > ?""",
            (cutoff,)
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.error(f"Pending bets fetch error: {e}")
        return []


def get_match_result(game: str) -> dict | None:
    """
    Query SofaScore for the final result of a game.
    game format: "Arsenal vs Chelsea"
    Returns: {home_score: int, away_score: int, status: str}
    """
    try:
        parts = game.split(" vs ")
        if len(parts) != 2:
            return None
        home, away = parts[0].strip(), parts[1].strip()

        # Search for the event
        url = f"{SOFASCORE_BASE}/search/multi/?q={home.replace(' ', '%20')}"
        resp = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
        data = resp.json()

        events = data.get("events", {}).get("results", [])
        for event in events:
            e = event.get("entity", {})
            home_t = e.get("homeTeam", {}).get("name", "").lower()
            away_t = e.get("awayTeam", {}).get("name", "").lower()
            if home.lower() in home_t and away.lower() in away_t:
                status = e.get("status", {}).get("type", "")
                if status == "finished":
                    return {
                        "home_score": e.get("homeScore", {}).get("current", 0),
                        "away_score": e.get("awayScore", {}).get("current", 0),
                        "status": "finished",
                        "total_goals": (
                            e.get("homeScore", {}).get("current", 0) +
                            e.get("awayScore", {}).get("current", 0)
                        )
                    }
        return None
    except Exception as e:
        logger.warning(f"Result fetch error for '{game}': {e}")
        return None


def determine_outcome(bet_type: str, result: dict) -> str | None:
    """
    Determine WIN or LOSS based on bet type and match result.
    Returns None if can't determine.
    """
    hs = result.get("home_score", 0)
    as_ = result.get("away_score", 0)
    total = result.get("total_goals", hs + as_)

    outcome_map = {
        "home_win":   "WIN" if hs > as_ else "LOSS",
        "away_win":   "WIN" if as_ > hs else "LOSS",
        "draw":       "WIN" if hs == as_ else "LOSS",
        "over_2_5":   "WIN" if total > 2.5 else "LOSS",
        "under_2_5":  "WIN" if total < 2.5 else "LOSS",
        "over_1_5":   "WIN" if total > 1.5 else "LOSS",
        "under_1_5":  "WIN" if total < 1.5 else "LOSS",
        "btts_yes":   "WIN" if hs > 0 and as_ > 0 else "LOSS",
        "btts_no":    "WIN" if not (hs > 0 and as_ > 0) else "LOSS",
    }
    return outcome_map.get(bet_type)


def submit_outcome(bet: dict, outcome: str):
    """Send outcome to agent API which handles punishment memory."""
    try:
        resp = client.post(
            f"{AGENT_URL}/outcome",
            json={
                "bet_id": bet["id"],
                "outcome": outcome,
                "stake": bet["stake"],
                "odds": bet["odds"],
                "game_type": "football",
                "bet_type": bet["bet_type"],
                "stats": {},
            }
        )
        resp.raise_for_status()
        logger.info(f"Outcome submitted: bet #{bet['id']} = {outcome}")
    except Exception as e:
        logger.error(f"Outcome submit failed: {e}")


def poll_results():
    """Main polling function — check all pending bets."""
    pending = get_pending_bets()
    if not pending:
        logger.debug("No pending bets to check")
        return

    logger.info(f"Checking {len(pending)} pending bets...")

    for bet in pending:
        result = get_match_result(bet["game"])
        if not result:
            logger.debug(f"Result not yet available for: {bet['game']}")
            continue

        outcome = determine_outcome(bet["bet_type"], result)
        if not outcome:
            logger.warning(f"Cannot determine outcome for bet type: {bet['bet_type']}")
            continue

        submit_outcome(bet, outcome)
        time.sleep(1)  # Rate limiting


if __name__ == "__main__":
    logger.info("Result monitor started")

    # Run immediately on startup
    poll_results()

    # Then schedule every 5 minutes
    scheduler = BlockingScheduler()
    scheduler.add_job(poll_results, trigger="interval", minutes=5, id="result_poll")

    logger.info("Polling every 5 minutes...")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Result monitor stopped")
