"""
Reasoner Worker — Chain-of-thought final analysis via Qwen3.
Takes stats + top candidate bets, produces a final recommendation.
Input:  stats dict + list of candidate bets
Output: {recommendation, bet_type, odds, confidence, reasoning}
"""
from llm_client import reason_json
from loguru import logger


def analyze(stats: dict, candidates: list[dict]) -> dict:
    """
    Deep chain-of-thought reasoning on the best candidate bets.
    Returns single best recommendation or SKIP.
    """
    if not candidates:
        logger.info("Reasoner: no candidates, recommending SKIP")
        return {"recommendation": "SKIP", "reason": "No value bets identified", "confidence": 0}

    # Only consider top 3 value bets
    top_candidates = [c for c in candidates if c["is_value"]][:3]
    if not top_candidates:
        return {"recommendation": "SKIP", "reason": "No positive edge candidates", "confidence": 0}

    logger.info(f"Reasoner evaluating {len(top_candidates)} candidates")

    prompt = f"""
You are making a final betting decision. Think step by step (chain of thought).

GAME STATS:
- Home strength: {stats.get('home_strength', '?')}/10
- Away strength: {stats.get('away_strength', '?')}/10
- Home form: {stats.get('home_form', {}).get('form', '?')}
- Away form: {stats.get('away_form', {}).get('form', '?')}
- Expected goals home: {stats.get('expected_goals_home', '?')}
- Expected goals away: {stats.get('expected_goals_away', '?')}
- Key insights: {stats.get('key_insights', [])}

TOP CANDIDATE BETS:
{top_candidates}

THINK THROUGH:
1. Which candidate has the strongest edge AND most reliable stats backing it?
2. Are there any hidden risks (injuries, weather, motivation)?
3. Does the team form strongly support this bet?
4. What could go wrong?

Then return JSON:
{{
  "recommendation": "BET" or "SKIP",
  "bet_type": "<chosen bet type or null if SKIP>",
  "odds": <chosen odds or null>,
  "confidence": <0-100 integer>,
  "stake": <suggested stake amount>,
  "chain_of_thought": "<your step-by-step reasoning>",
  "risk_factors": ["<risk1>", "<risk2>"],
  "skip_reason": "<only if SKIP>"
}}
"""
    try:
        result = reason_json(prompt, {"stats": stats, "candidates": top_candidates})
        logger.info(
            f"Reasoner decision: {result.get('recommendation')} "
            f"confidence={result.get('confidence')}%"
        )
        return result
    except Exception as e:
        logger.error(f"Reasoner error: {e}")
        return {"recommendation": "SKIP", "reason": f"Reasoner error: {e}", "confidence": 0}
