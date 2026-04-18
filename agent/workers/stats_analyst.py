"""
Stats Analyst Worker — Fetches and structures game data.
Input:  {home, away, game_type}
Output: enriched stats dict ready for reasoner
"""
from tools.scraper import get_team_form, get_head_to_head
from llm_client import reason_json
from loguru import logger


def analyze(home: str, away: str, game_type: str = "football") -> dict:
    """
    Fetch form + H2H, then use LLM to produce a structured stats summary.
    Returns normalized stats dict.
    """
    logger.info(f"Stats analysis: {home} vs {away}")

    home_form = get_team_form(home)
    away_form = get_team_form(away)

    raw_stats = {
        "home_team": home,
        "away_team": away,
        "home_form": home_form,
        "away_form": away_form,
    }

    prompt = f"""
Analyze these football stats and return a structured summary:

Home team ({home}): {home_form}
Away team ({away}): {away_form}

Return JSON with:
{{
  "home_strength": <1-10 score>,
  "away_strength": <1-10 score>,
  "home_form_score": <1-10>,
  "away_form_score": <1-10>,
  "expected_goals_home": <float>,
  "expected_goals_away": <float>,
  "key_insights": ["<insight1>", "<insight2>"],
  "match_competitiveness": "<one-sided|balanced|unpredictable>"
}}
"""
    try:
        enriched = reason_json(prompt, raw_stats)
        enriched.update(raw_stats)
        return enriched
    except Exception as e:
        logger.error(f"Stats analyst LLM error: {e}")
        return raw_stats
