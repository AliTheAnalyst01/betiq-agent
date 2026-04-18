"""
Odds Analyzer Worker — Identifies value bets from market odds.
Input:  raw odds dict + stats
Output: list of candidate bets with value assessment
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg
from tools.odds_fetcher import is_value_bet, kelly_stake
from llm_client import reason_json
from loguru import logger

MIN_ODDS = _cfg["safety"]["min_odds"]
MAX_ODDS = _cfg["safety"]["max_odds"]
MAX_STAKE = _cfg["safety"]["max_stake_per_bet"]
BANKROLL = 200.0  # TODO: make this configurable / track dynamically


def analyze(odds: dict, stats: dict) -> list[dict]:
    """
    Given market odds and team stats, return ranked list of candidate bets.
    Each candidate: {bet_type, odds, estimated_prob, is_value, suggested_stake, reasoning}
    """
    logger.info(f"Odds analysis for {odds.get('home')} vs {odds.get('away')}")

    # Build candidate list
    candidates_raw = {
        "home_win": odds.get("home_win", 0),
        "draw": odds.get("draw", 0),
        "away_win": odds.get("away_win", 0),
        "over_2_5": odds.get("over_2_5", 0),
        "under_2_5": odds.get("under_2_5", 0),
    }

    # Filter by odds range
    valid = {k: v for k, v in candidates_raw.items() if MIN_ODDS <= v <= MAX_ODDS}

    if not valid:
        logger.warning("No odds in valid range")
        return []

    # Ask LLM to estimate true probabilities
    prompt = f"""
Given these market odds and team stats, estimate the TRUE probability for each bet type.
Consider team form, strength, and expected goals.

Market odds: {valid}
Team stats summary: {stats}

Return JSON:
{{
  "probabilities": {{
    "<bet_type>": <0.0-1.0 float>,
    ...
  }},
  "line_move_signal": "<sharp|soft|neutral>",
  "reasoning": "<brief explanation>"
}}
Only include bet types from: {list(valid.keys())}
"""
    try:
        result = reason_json(prompt, {"odds": valid, "stats": stats})
        probs = result.get("probabilities", {})
    except Exception as e:
        logger.error(f"Odds analyzer LLM error: {e}")
        return []

    candidates = []
    for bet_type, market_odds in valid.items():
        true_prob = probs.get(bet_type, 0)
        if true_prob == 0:
            continue

        value = is_value_bet(true_prob, market_odds)
        stake = kelly_stake(true_prob, market_odds, BANKROLL) if value else 0.0

        candidates.append({
            "bet_type": bet_type,
            "odds": market_odds,
            "estimated_prob": round(true_prob, 3),
            "implied_prob": round(1 / market_odds, 3),
            "edge": round(true_prob - (1 / market_odds), 3),
            "is_value": value,
            "suggested_stake": round(min(stake, MAX_STAKE), 2),
            "line_signal": result.get("line_move_signal", "neutral"),
            "reasoning": result.get("reasoning", ""),
        })

    # Sort by edge descending — best value bets first
    candidates.sort(key=lambda x: x["edge"], reverse=True)
    logger.info(f"Found {len([c for c in candidates if c['is_value']])} value bets")
    return candidates
