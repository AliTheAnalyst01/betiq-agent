"""
Pattern Guard Worker — Checks recommendation against punishment memory.
If a blacklisted pattern matches, it BLOCKS the bet — no override possible.

Matching strategy:
  1. Exact match: same game_type + bet_type in blacklist
  2. Semantic match: ask LLM if current conditions match blacklisted conditions
"""
import json
from memory.context_store import check_pattern_blacklisted
from llm_client import reason_json
from loguru import logger


def check(
    game_type: str,
    bet_type: str,
    current_conditions: dict,
    stats: dict,
) -> dict:
    """
    Returns:
      {"blocked": True/False, "reason": str, "matched_pattern": dict | None}
    """
    blacklisted = check_pattern_blacklisted(game_type, bet_type)

    if not blacklisted:
        logger.debug(f"Pattern guard: no blacklist entries for {game_type}/{bet_type}")
        return {"blocked": False, "reason": "", "matched_pattern": None}

    logger.info(f"Pattern guard: checking {len(blacklisted)} blacklist entries")

    # Use LLM for semantic similarity check
    prompt = f"""
You are a pattern guard. Determine if the CURRENT bet conditions match any BLACKLISTED patterns.

CURRENT CONDITIONS:
{json.dumps(current_conditions, indent=2)}

CURRENT STATS:
{json.dumps(stats, indent=2)}

BLACKLISTED PATTERNS (these lost before):
{json.dumps(blacklisted, indent=2)}

Analyze each blacklisted pattern and decide if current conditions are similar enough to block this bet.
Consider: bet type, team form quality, odds range, game context.

Return JSON:
{{
  "match_found": true or false,
  "matched_pattern_id": <id or null>,
  "similarity_score": <0-100>,
  "reasoning": "<why this is or isn't a match>",
  "block_recommendation": true or false
}}

Be conservative: if similarity > 60%, recommend blocking.
"""
    try:
        result = reason_json(prompt, {"blacklist": blacklisted, "current": current_conditions})

        blocked = result.get("block_recommendation", False)
        matched_id = result.get("matched_pattern_id")
        matched = next((b for b in blacklisted if b["id"] == matched_id), None)

        if blocked:
            logger.warning(
                f"PATTERN BLOCKED: {bet_type} | similarity={result.get('similarity_score')}% "
                f"| {result.get('reasoning', '')[:100]}"
            )
        else:
            logger.info(f"Pattern guard: CLEAR — {result.get('reasoning', '')[:80]}")

        return {
            "blocked": blocked,
            "reason": result.get("reasoning", ""),
            "similarity_score": result.get("similarity_score", 0),
            "matched_pattern": matched,
        }
    except Exception as e:
        logger.error(f"Pattern guard error: {e} — defaulting to BLOCK for safety")
        return {"blocked": True, "reason": f"Guard error: {e}", "matched_pattern": None}
