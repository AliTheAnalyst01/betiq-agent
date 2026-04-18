"""
Coordinator — LangGraph stateful multi-agent orchestrator.
Graph flow:
  START
    → fetch_stats      (Stats Analyst)
    → fetch_odds       (Odds Fetcher)
    → analyze_odds     (Odds Analyzer)       ← parallel with fetch_stats logically
    → reason           (Reasoner)
    → guard            (Pattern Guard)
    → permission_gate  (Safety checks)
    → execute / skip
  END

State persists across nodes via TypedDict.
"""
import os
import sys
import hashlib
import json
from pathlib import Path
from typing import TypedDict, Literal
from datetime import date

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_loader import CFG as _cfg
from langgraph.graph import StateGraph, END
from loguru import logger

from workers import stats_analyst, odds_analyzer, reasoner, pattern_guard
from tools.odds_fetcher import get_match_odds
from memory.context_store import (
    log_decision, get_daily_loss, get_daily_bet_count,
    add_to_blacklist
)

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
MAX_STAKE = float(os.getenv("MAX_STAKE", _cfg["safety"]["max_stake_per_bet"]))
CONFIDENCE_THRESHOLD = int(os.getenv("CONFIDENCE_THRESHOLD", _cfg["safety"]["confidence_threshold"]))
MAX_DAILY_LOSS = _cfg["safety"]["max_daily_loss"]
MAX_BETS_PER_DAY = _cfg["safety"]["max_bets_per_day"]


# ── State Schema ──────────────────────────────────────────────────────────────

class BetState(TypedDict):
    # Input
    home: str
    away: str
    game_type: str

    # Worker outputs
    stats: dict
    odds: dict
    candidates: list
    recommendation: dict
    guard_result: dict

    # Gate decision
    final_decision: Literal["BET", "SKIP", "BLOCKED", "SAFETY_STOP"]
    decision_reason: str
    bet_id: int | None

    # Meta
    dry_run: bool
    error: str | None


# ── Node Functions ────────────────────────────────────────────────────────────

def node_fetch_stats(state: BetState) -> BetState:
    logger.info(f"[NODE] fetch_stats: {state['home']} vs {state['away']}")
    try:
        stats = stats_analyst.analyze(state["home"], state["away"], state["game_type"])
        return {**state, "stats": stats}
    except Exception as e:
        logger.error(f"fetch_stats error: {e}")
        return {**state, "stats": {}, "error": str(e)}


def node_fetch_odds(state: BetState) -> BetState:
    logger.info("[NODE] fetch_odds")
    try:
        all_odds = get_match_odds()
        # Find odds for this specific match
        match_odds = next(
            (o for o in all_odds
             if state["home"].lower() in o["home"].lower()
             or state["away"].lower() in o["away"].lower()),
            None
        )
        if not match_odds:
            logger.warning(f"No odds found for {state['home']} vs {state['away']}, using empty")
            match_odds = {}
        return {**state, "odds": match_odds}
    except Exception as e:
        logger.error(f"fetch_odds error: {e}")
        return {**state, "odds": {}, "error": str(e)}


def node_analyze_odds(state: BetState) -> BetState:
    logger.info("[NODE] analyze_odds")
    if not state.get("odds") or not state.get("stats"):
        return {**state, "candidates": []}
    try:
        candidates = odds_analyzer.analyze(state["odds"], state["stats"])
        return {**state, "candidates": candidates}
    except Exception as e:
        logger.error(f"analyze_odds error: {e}")
        return {**state, "candidates": [], "error": str(e)}


def node_reason(state: BetState) -> BetState:
    logger.info("[NODE] reason")
    try:
        rec = reasoner.analyze(state.get("stats", {}), state.get("candidates", []))
        return {**state, "recommendation": rec}
    except Exception as e:
        logger.error(f"reason error: {e}")
        return {**state, "recommendation": {"recommendation": "SKIP", "confidence": 0}, "error": str(e)}


def node_pattern_guard(state: BetState) -> BetState:
    logger.info("[NODE] pattern_guard")
    rec = state.get("recommendation", {})
    if rec.get("recommendation") != "BET":
        return {**state, "guard_result": {"blocked": False, "reason": "Not a BET recommendation"}}

    try:
        conditions = {
            "home_form": state.get("stats", {}).get("home_form", {}).get("form", ""),
            "away_form": state.get("stats", {}).get("away_form", {}).get("form", ""),
            "odds": rec.get("odds", 0),
            "home_strength": state.get("stats", {}).get("home_strength", 0),
            "away_strength": state.get("stats", {}).get("away_strength", 0),
        }
        guard = pattern_guard.check(
            game_type=state["game_type"],
            bet_type=rec.get("bet_type", ""),
            current_conditions=conditions,
            stats=state.get("stats", {}),
        )
        return {**state, "guard_result": guard}
    except Exception as e:
        logger.error(f"pattern_guard error: {e}")
        return {**state, "guard_result": {"blocked": True, "reason": f"Guard error: {e}"}}


def node_permission_gate(state: BetState) -> BetState:
    """
    Hard safety checks — no LLM involved, pure rule-based.
    These CANNOT be overridden by the agent.
    """
    logger.info("[NODE] permission_gate")
    rec = state.get("recommendation", {})
    guard = state.get("guard_result", {})

    # 1. Pattern blocked
    if guard.get("blocked"):
        return {**state, "final_decision": "BLOCKED",
                "decision_reason": f"Pattern guard: {guard.get('reason', '')}"}

    # 2. Reasoner said SKIP
    if rec.get("recommendation") != "BET":
        return {**state, "final_decision": "SKIP",
                "decision_reason": rec.get("skip_reason") or rec.get("reason", "Reasoner chose SKIP")}

    # 3. Confidence too low
    confidence = rec.get("confidence", 0)
    if confidence < CONFIDENCE_THRESHOLD:
        return {**state, "final_decision": "SKIP",
                "decision_reason": f"Confidence {confidence}% < threshold {CONFIDENCE_THRESHOLD}%"}

    # 4. Odds out of range
    odds = rec.get("odds", 0)
    if not (_cfg["safety"]["min_odds"] <= odds <= _cfg["safety"]["max_odds"]):
        return {**state, "final_decision": "SKIP",
                "decision_reason": f"Odds {odds} outside allowed range"}

    # 5. Stake exceeds max
    stake = min(rec.get("stake", 1.0), MAX_STAKE)
    if stake <= 0:
        return {**state, "final_decision": "SKIP",
                "decision_reason": "Stake calculation resulted in 0"}

    # 6. Daily loss limit
    daily_loss = get_daily_loss()
    if daily_loss <= -MAX_DAILY_LOSS:
        return {**state, "final_decision": "SAFETY_STOP",
                "decision_reason": f"Daily loss limit reached: {daily_loss}"}

    # 7. Daily bet count limit
    bet_count = get_daily_bet_count()
    if bet_count >= MAX_BETS_PER_DAY:
        return {**state, "final_decision": "SAFETY_STOP",
                "decision_reason": f"Daily bet limit reached: {bet_count}/{MAX_BETS_PER_DAY}"}

    # All checks passed
    rec["stake"] = stake  # apply capped stake
    return {**state, "recommendation": rec, "final_decision": "BET",
            "decision_reason": f"All safety checks passed. Confidence: {confidence}%"}


def node_execute(state: BetState) -> BetState:
    """Log the decision and signal playwright runner."""
    rec = state.get("recommendation", {})
    decision = state.get("final_decision", "SKIP")

    # Generate pattern hash for future blacklisting
    pattern_hash = hashlib.md5(
        json.dumps({
            "game_type": state["game_type"],
            "bet_type": rec.get("bet_type", ""),
            "home_form": state.get("stats", {}).get("home_form", {}).get("form", ""),
            "away_form": state.get("stats", {}).get("away_form", {}).get("form", ""),
        }, sort_keys=True).encode()
    ).hexdigest()

    bet_id = log_decision(
        game=f"{state['home']} vs {state['away']}",
        bet_type=rec.get("bet_type") or "NONE",
        odds=rec.get("odds") or 0.0,
        stake=rec.get("stake") or 0.0,
        confidence=rec.get("confidence", 0),
        decision=decision,
        dry_run=state.get("dry_run", True),
        pattern_hash=pattern_hash,
    )

    if decision == "BET":
        mode = "[DRY RUN]" if state.get("dry_run") else "[LIVE]"
        logger.info(
            f"{mode} BET PLACED: {state['home']} vs {state['away']} | "
            f"{rec['bet_type']} @ {rec['odds']} | "
            f"Stake: {rec['stake']} | Confidence: {rec['confidence']}%"
        )
    else:
        logger.info(f"Decision: {decision} | {state.get('decision_reason', '')}")

    return {**state, "bet_id": bet_id}


# ── Conditional routing ───────────────────────────────────────────────────────

def route_after_gate(state: BetState) -> str:
    return state.get("final_decision", "SKIP")


# ── Build Graph ───────────────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    g = StateGraph(BetState)

    g.add_node("fetch_stats", node_fetch_stats)
    g.add_node("fetch_odds", node_fetch_odds)
    g.add_node("analyze_odds", node_analyze_odds)
    g.add_node("reason", node_reason)
    g.add_node("pattern_guard", node_pattern_guard)
    g.add_node("permission_gate", node_permission_gate)
    g.add_node("execute", node_execute)

    g.set_entry_point("fetch_stats")
    g.add_edge("fetch_stats", "fetch_odds")
    g.add_edge("fetch_odds", "analyze_odds")
    g.add_edge("analyze_odds", "reason")
    g.add_edge("reason", "pattern_guard")
    g.add_edge("pattern_guard", "permission_gate")

    g.add_conditional_edges(
        "permission_gate",
        route_after_gate,
        {
            "BET": "execute",
            "SKIP": "execute",
            "BLOCKED": "execute",
            "SAFETY_STOP": "execute",
        }
    )
    g.add_edge("execute", END)

    return g.compile()


# Singleton compiled graph
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def run_analysis(home: str, away: str, game_type: str = "football") -> dict:
    """
    Main entry point. Returns final state dict.
    """
    initial_state: BetState = {
        "home": home,
        "away": away,
        "game_type": game_type,
        "stats": {},
        "odds": {},
        "candidates": [],
        "recommendation": {},
        "guard_result": {},
        "final_decision": "SKIP",
        "decision_reason": "",
        "bet_id": None,
        "dry_run": DRY_RUN,
        "error": None,
    }

    logger.info(f"=== Starting analysis: {home} vs {away} ===")
    final = get_graph().invoke(initial_state)
    logger.info(f"=== Analysis complete: {final['final_decision']} ===")
    return final


def record_outcome(bet_id: int, outcome: str, stake: float, odds: float,
                   game_type: str, bet_type: str, stats: dict):
    """
    Called by result_monitor. If LOSS, triggers punishment memory.
    """
    from memory.context_store import update_outcome

    if outcome == "WIN":
        pnl = stake * (odds - 1)
    else:
        pnl = -stake

    update_outcome(bet_id, outcome, pnl)

    if outcome == "LOSS":
        _punish(game_type, bet_type, stats)


def _punish(game_type: str, bet_type: str, stats: dict):
    """Extract loss pattern and write to blacklist."""
    conditions = {
        "home_form": stats.get("home_form", {}).get("form", ""),
        "away_form": stats.get("away_form", {}).get("form", ""),
        "home_strength": stats.get("home_strength", 0),
        "away_strength": stats.get("away_strength", 0),
    }
    reason = f"Lost bet: {bet_type} with home_form={conditions['home_form']} away_form={conditions['away_form']}"
    add_to_blacklist(game_type, bet_type, conditions, reason)
    logger.warning(f"PUNISHMENT MEMORY UPDATED: {game_type}/{bet_type} blacklisted")
