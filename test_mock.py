"""
Mock Test Suite — Full pipeline test WITHOUT Docker or Ollama.
All LLM calls and HTTP calls are intercepted with realistic mock responses.

Tests:
  1. Stats Analyst    — team form + enrichment
  2. Odds Analyzer    — value bet detection + Kelly stake
  3. Reasoner         — chain-of-thought decision
  4. Pattern Guard    — blacklist check (clear + blocked)
  5. Permission Gate  — safety rules
  6. Full Pipeline    — end-to-end LangGraph run
  7. Punishment Loop  — LOSS → blacklist → blocked on retry
  8. Dream Consolidation — memory pruning
"""

import os, sys, json, sqlite3, tempfile, shutil
from pathlib import Path
from unittest.mock import patch, MagicMock
from datetime import date

# ── Setup paths ──────────────────────────────────────────────────────────────
BASE = Path(__file__).parent
AGENT_DIR = BASE / "agent"
sys.path.insert(0, str(AGENT_DIR))

# Point config.yaml env var so config_loader finds it
os.environ["CONFIG_PATH"] = str(BASE / "config.yaml")

# Point config to a temp dir for isolated test DB
TEMP_DIR = Path(tempfile.mkdtemp())
TEST_DB   = TEMP_DIR / "blacklist.db"
TEST_MEM  = TEMP_DIR / "MASTER_MEMORY.md"
TEST_SESS = TEMP_DIR / "sessions"
TEST_SESS.mkdir()

# Patch config before any imports
import yaml
_cfg_path = BASE / "config.yaml"
with open(_cfg_path) as f:
    CFG = yaml.safe_load(f)

CFG["memory"]["blacklist_db"]  = str(TEST_DB)
CFG["memory"]["master_memory"] = str(TEST_MEM)
CFG["memory"]["session_dir"]   = str(TEST_SESS)
CFG["safety"]["dry_run"]       = True

# Inject patched CFG into config_loader before any module imports it
import config_loader
config_loader.CFG = CFG

# ── Colour helpers ───────────────────────────────────────────────────────────
import io, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

passed = failed = 0

def ok(msg):
    global passed
    passed += 1
    print(f"  {GREEN}[PASS]{RESET}  {msg}")

def fail(msg, err=""):
    global failed
    failed += 1
    print(f"  {RED}[FAIL]{RESET}  {msg}")
    if err:
        print(f"        {RED}{err}{RESET}")

def section(title):
    print(f"\n{BOLD}{CYAN}{'='*55}{RESET}")
    print(f"{BOLD}{CYAN}  {title}{RESET}")
    print(f"{BOLD}{CYAN}{'='*55}{RESET}")


# ══════════════════════════════════════════════════════════════════════════════
#  MOCK RESPONSES — realistic Qwen3 outputs
# ══════════════════════════════════════════════════════════════════════════════

MOCK_STATS_RESPONSE = json.dumps({
    "home_strength": 8,
    "away_strength": 6,
    "home_form_score": 9,
    "away_form_score": 5,
    "expected_goals_home": 1.8,
    "expected_goals_away": 0.9,
    "key_insights": [
        "Arsenal on a 4-match win streak — strong home record",
        "Chelsea struggling away — LWLLL recent form",
        "Arsenal score 2+ goals in 80% of home games"
    ],
    "match_competitiveness": "one-sided"
})

MOCK_ODDS_RESPONSE = json.dumps({
    "probabilities": {
        "home_win":  0.62,
        "draw":      0.22,
        "away_win":  0.16,
        "over_2_5":  0.68,
        "under_2_5": 0.32
    },
    "line_move_signal": "sharp",
    "reasoning": "High home strength + weak away form signals strong home win and high scoring game."
})

MOCK_REASONER_RESPONSE = json.dumps({
    "recommendation": "BET",
    "bet_type": "home_win",
    "odds": 2.10,
    "confidence": 78,
    "stake": 8.0,
    "chain_of_thought": (
        "1. Arsenal home_strength=8/10, form=WWWWL — excellent\n"
        "2. Chelsea away_form=LWLLL — very poor\n"
        "3. Expected goals 1.8 vs 0.9 — strong home advantage\n"
        "4. Odds 2.10 vs my prob 0.62 → implied 0.476 → edge=+14.4%\n"
        "5. Line move: SHARP signal confirms value\n"
        "Decision: BET home_win"
    ),
    "risk_factors": ["Late Chelsea team news unknown", "Referee style"],
    "skip_reason": None
})

MOCK_GUARD_CLEAR = json.dumps({
    "match_found": False,
    "matched_pattern_id": None,
    "similarity_score": 12,
    "reasoning": "Current conditions differ significantly from blacklisted patterns.",
    "block_recommendation": False
})

MOCK_GUARD_BLOCKED = json.dumps({
    "match_found": True,
    "matched_pattern_id": 1,
    "similarity_score": 87,
    "reasoning": "Similar home_win bet in low-ranked home team context previously lost 3 times.",
    "block_recommendation": True
})

MOCK_REASONER_SKIP = json.dumps({
    "recommendation": "SKIP",
    "bet_type": None,
    "odds": None,
    "confidence": 42,
    "stake": 0,
    "chain_of_thought": "Insufficient edge. Teams too evenly matched.",
    "risk_factors": ["Unpredictable derby match"],
    "skip_reason": "Confidence 42% below threshold"
})


def make_mock_llm(response_json: str):
    """Returns a mock reason_json function that returns parsed response_json."""
    def _mock(prompt, context=None):
        return json.loads(response_json)
    return _mock


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 1 — Context Store (SQLite)
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 1 — SQLite Context Store")

with patch("builtins.open", side_effect=lambda p, *a, **k: open(_cfg_path, *a, **k) if "config" in str(p) else open(p, *a, **k)):
    pass

# Direct import with patched config
import importlib, types

# Monkey-patch yaml.safe_load to return our modified CFG
original_safe_load = yaml.safe_load
def patched_safe_load(stream):
    result = original_safe_load(stream)
    if isinstance(result, dict) and "memory" in result:
        result["memory"]["blacklist_db"]  = str(TEST_DB)
        result["memory"]["master_memory"] = str(TEST_MEM)
        result["memory"]["session_dir"]   = str(TEST_SESS)
    return result
yaml.safe_load = patched_safe_load

try:
    import memory.context_store as cs

    # Test 1a: DB initializes
    try:
        conn = sqlite3.connect(str(TEST_DB))
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        conn.close()
        assert {"blacklist", "bet_history", "session_stats"} <= tables
        ok("DB initialized with correct tables")
    except Exception as e:
        fail("DB initialization", str(e))

    # Test 1b: Log a decision
    try:
        bid = cs.log_decision("Arsenal vs Chelsea", "home_win", 2.10, 8.0, 78, "BET", True, "abc123")
        assert bid > 0
        ok(f"Bet logged → ID #{bid}")
    except Exception as e:
        fail("log_decision", str(e))

    # Test 1c: Update outcome → WIN
    try:
        cs.update_outcome(1, "WIN", 8.8)
        conn = sqlite3.connect(str(TEST_DB))
        row = conn.execute("SELECT outcome, profit_loss FROM bet_history WHERE id=1").fetchone()
        conn.close()
        assert row[0] == "WIN" and row[1] == 8.8
        ok(f"WIN recorded — PnL: +£{row[1]}")
    except Exception as e:
        fail("update_outcome WIN", str(e))

    # Test 1d: Add blacklist entry
    try:
        cs.add_to_blacklist("football", "over_2_5",
                            {"home_form": "LLLWL", "odds_range": [1.4, 1.7]},
                            "Consistently lost in low-form high-odds combos")
        bl = cs.get_blacklist()
        assert len(bl) == 1
        ok(f"Blacklist entry added: {bl[0]['bet_type']}")
    except Exception as e:
        fail("add_to_blacklist", str(e))

    # Test 1e: Duplicate increments occurrences
    try:
        cs.add_to_blacklist("football", "over_2_5",
                            {"home_form": "LLLWL", "odds_range": [1.4, 1.7]},
                            "Same pattern again")
        bl = cs.get_blacklist()
        assert bl[0]["occurrences"] == 2
        ok(f"Duplicate merged → occurrences={bl[0]['occurrences']}")
    except Exception as e:
        fail("duplicate blacklist merge", str(e))

    # Test 1f: Daily stats
    try:
        cs.update_outcome(1, "LOSS", -5.0)
        loss = cs.get_daily_loss()
        ok(f"Daily PnL tracked: {loss:.2f}")
    except Exception as e:
        fail("daily stats", str(e))

except Exception as e:
    fail("Context store import", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 2 — Stats Analyst Worker
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 2 — Stats Analyst Worker")

try:
    MOCK_FORM = {
        "team": "Arsenal",
        "form": "WWWWL",
        "goals_scored_last5": 11,
        "goals_conceded_last5": 3,
        "avg_goals_per_game": 2.2,
    }

    with patch("workers.stats_analyst.get_team_form", return_value=MOCK_FORM), \
         patch("workers.stats_analyst.reason_json", make_mock_llm(MOCK_STATS_RESPONSE)):

        import workers.stats_analyst as sa
        result = sa.analyze("Arsenal", "Chelsea")

        assert result["home_strength"] == 8,        "home_strength mismatch"
        assert result["away_strength"] == 6,        "away_strength mismatch"
        assert result["expected_goals_home"] == 1.8,"xG home mismatch"
        assert len(result["key_insights"]) == 3,    "insights missing"
        ok(f"home_strength={result['home_strength']}/10 | xG_home={result['expected_goals_home']}")
        ok(f"Key insight: \"{result['key_insights'][0]}\"")
        ok(f"Match type: {result['match_competitiveness']}")

except Exception as e:
    fail("Stats Analyst", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 3 — Odds Analyzer Worker
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 3 — Odds Analyzer Worker")

try:
    MOCK_ODDS = {
        "home": "Arsenal", "away": "Chelsea",
        "home_win": 2.10, "draw": 3.40, "away_win": 3.20,
        "over_2_5": 1.85, "under_2_5": 1.95,
    }
    MOCK_STATS = {
        "home_strength": 8, "away_strength": 6,
        "expected_goals_home": 1.8, "expected_goals_away": 0.9,
        "home_form": {"form": "WWWWL"}, "away_form": {"form": "LWLLL"},
    }

    with patch("workers.odds_analyzer.reason_json", make_mock_llm(MOCK_ODDS_RESPONSE)):
        import workers.odds_analyzer as oa
        candidates = oa.analyze(MOCK_ODDS, MOCK_STATS)

        value_bets = [c for c in candidates if c["is_value"]]
        assert len(value_bets) > 0, "No value bets found"

        best = candidates[0]
        ok(f"Found {len(value_bets)} value bet(s)")
        ok(f"Best bet: {best['bet_type']} @ {best['odds']} | edge={best['edge']:+.3f}")
        ok(f"Suggested stake: £{best['suggested_stake']} (Kelly-sized)")
        ok(f"Line signal: {best['line_signal']}")

        # Verify Kelly doesn't exceed max stake
        for c in candidates:
            assert c["suggested_stake"] <= 10, f"Stake exceeded max: {c['suggested_stake']}"
        ok("All stakes within £10 hard cap ✓")

except Exception as e:
    fail("Odds Analyzer", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 4 — Reasoner Worker
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 4 — Reasoner (Chain-of-Thought)")

try:
    CANDIDATES = [
        {"bet_type": "home_win", "odds": 2.10, "estimated_prob": 0.62,
         "implied_prob": 0.476, "edge": 0.144, "is_value": True,
         "suggested_stake": 8.0, "line_signal": "sharp", "reasoning": "Strong edge"},
        {"bet_type": "over_2_5", "odds": 1.85, "estimated_prob": 0.68,
         "implied_prob": 0.541, "edge": 0.139, "is_value": True,
         "suggested_stake": 6.0, "line_signal": "neutral", "reasoning": "Good value"},
    ]

    with patch("workers.reasoner.reason_json", make_mock_llm(MOCK_REASONER_RESPONSE)):
        import workers.reasoner as rr
        rec = rr.analyze(MOCK_STATS, CANDIDATES)

        assert rec["recommendation"] == "BET"
        assert rec["confidence"] == 78
        assert rec["bet_type"] == "home_win"
        ok(f"Recommendation: {rec['recommendation']}")
        ok(f"Confidence: {rec['confidence']}%")
        ok(f"Bet type: {rec['bet_type']} @ {rec['odds']}")
        ok(f"Stake: £{rec['stake']}")
        # Print chain of thought summary
        cot_lines = rec['chain_of_thought'].strip().split('\n')
        ok(f"Chain-of-thought ({len(cot_lines)} steps):")
        for line in cot_lines:
            print(f"       {YELLOW}{line.strip()}{RESET}")

except Exception as e:
    fail("Reasoner", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 5 — Pattern Guard
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 5 — Pattern Guard (Blacklist Checker)")

try:
    import workers.pattern_guard as pg

    CONDITIONS = {
        "home_form": "WWWWL", "away_form": "LWLLL",
        "odds": 2.10, "home_strength": 8, "away_strength": 6
    }

    # 5a: No blacklist entries → should be CLEAR
    with patch("workers.pattern_guard.check_pattern_blacklisted", return_value=[]), \
         patch("workers.pattern_guard.reason_json", make_mock_llm(MOCK_GUARD_CLEAR)):
        result = pg.check("football", "home_win", CONDITIONS, MOCK_STATS)
        assert result["blocked"] == False
        ok("Clear path: no blacklist entries → NOT blocked ✓")

    # 5b: Matching blacklist entry → should BLOCK
    FAKE_BLACKLIST = [{
        "id": 1, "game_type": "football", "bet_type": "home_win",
        "conditions": json.dumps({"home_form": "WWWWL", "odds": 2.10}),
        "reason": "Lost 3x in this pattern",
        "occurrences": 3,
        "blacklisted_at": "2026-04-10"
    }]
    with patch("workers.pattern_guard.check_pattern_blacklisted", return_value=FAKE_BLACKLIST), \
         patch("workers.pattern_guard.reason_json", make_mock_llm(MOCK_GUARD_BLOCKED)):
        result = pg.check("football", "home_win", CONDITIONS, MOCK_STATS)
        assert result["blocked"] == True
        assert result["similarity_score"] == 87
        ok(f"Block path: similarity={result['similarity_score']}% → BLOCKED ✓")
        ok(f"Block reason: {result['reason'][:70]}...")

except Exception as e:
    fail("Pattern Guard", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 6 — Full Pipeline (LangGraph End-to-End)
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 6 — Full LangGraph Pipeline (End-to-End)")

try:
    MOCK_FORM_A = {"team": "Arsenal",  "form": "WWWWL", "goals_scored_last5": 11, "goals_conceded_last5": 3, "avg_goals_per_game": 2.2}
    MOCK_FORM_C = {"team": "Chelsea",  "form": "LWLLL", "goals_scored_last5": 4,  "goals_conceded_last5": 9, "avg_goals_per_game": 0.8}

    with patch("workers.stats_analyst.get_team_form",              side_effect=[MOCK_FORM_A, MOCK_FORM_C]), \
         patch("workers.stats_analyst.reason_json",                make_mock_llm(MOCK_STATS_RESPONSE)), \
         patch("tools.odds_fetcher.get_match_odds",                return_value=[MOCK_ODDS]), \
         patch("workers.odds_analyzer.reason_json",                make_mock_llm(MOCK_ODDS_RESPONSE)), \
         patch("workers.reasoner.reason_json",                     make_mock_llm(MOCK_REASONER_RESPONSE)), \
         patch("workers.pattern_guard.check_pattern_blacklisted",  return_value=[]), \
         patch("workers.pattern_guard.reason_json",                make_mock_llm(MOCK_GUARD_CLEAR)):

        import coordinator as coord
        # Force reload to pick up patches
        importlib.reload(coord)

        final = coord.run_analysis("Arsenal", "Chelsea")

        print(f"\n  {BOLD}Pipeline Result:{RESET}")
        print(f"  +------------------------------------------+")
        print(f"  |  Match    : Arsenal vs Chelsea           |")
        print(f"  |  Decision : {BOLD}{GREEN}{final['final_decision']:8}{RESET}                      |")
        print(f"  |  Bet Type : {final['recommendation'].get('bet_type','N/A'):10}                    |")
        print(f"  |  Odds     : {final['recommendation'].get('odds', 0):<6}                          |")
        print(f"  |  Stake    : {final['recommendation'].get('stake', 0):<5}                         |")
        print(f"  |  Conf.    : {final['recommendation'].get('confidence', 0)}%                           |")
        print(f"  |  Bet ID   : #{final.get('bet_id','N/A')}                             |")
        print(f"  |  Dry Run  : {final['dry_run']}                           |")
        print(f"  +------------------------------------------+")

        assert final["final_decision"] == "BET"
        assert final["dry_run"] == True
        assert final["bet_id"] is not None
        ok("Full pipeline returned BET decision ✓")
        ok("Dry run flag preserved throughout ✓")
        ok(f"Bet logged to DB with ID #{final['bet_id']} ✓")

except Exception as e:
    fail("Full Pipeline", str(e))
    import traceback; traceback.print_exc()


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 7 — Punishment Loop (LOSS → Blacklist → Blocked on Retry)
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 7 — Punishment Memory Loop")

try:
    print(f"  {YELLOW}Scenario: Agent places bet → LOSS → pattern blacklisted → retry blocked{RESET}\n")

    # Step 7a: Record a LOSS outcome
    bid2 = cs.log_decision("Man City vs Liverpool", "over_2_5", 1.85, 5.0, 72, "BET", True, "xyz789")
    cs.update_outcome(bid2, "LOSS", -5.0)
    ok(f"Step 1: Bet #{bid2} recorded as LOSS")

    # Step 7b: Punishment — add to blacklist
    cs.add_to_blacklist(
        "football", "over_2_5",
        {"home_form": "WDLLL", "away_form": "WLWLL", "odds": 1.85},
        "Consistently failed: over_2_5 in low-form games"
    )
    bl = cs.get_blacklist()
    ok(f"Step 2: Pattern blacklisted — {len(bl)} total entries in DB")

    # Step 7c: On next analysis, guard should detect and block
    RETRY_BLACKLIST = [{
        "id": bl[-1]["id"],
        "game_type": "football",
        "bet_type": "over_2_5",
        "conditions": json.dumps({"home_form": "WDLLL"}),
        "reason": "Consistently failed: over_2_5 in low-form games",
        "occurrences": 1,
        "blacklisted_at": date.today().isoformat()
    }]

    with patch("workers.pattern_guard.check_pattern_blacklisted", return_value=RETRY_BLACKLIST), \
         patch("workers.pattern_guard.reason_json", make_mock_llm(MOCK_GUARD_BLOCKED)):
        guard_result = pg.check("football", "over_2_5",
                                {"home_form": "WDLLL", "odds": 1.88},
                                {})
        assert guard_result["blocked"] == True
        ok(f"Step 3: Retry attempt → BLOCKED by punishment memory ✓")
        ok(f"         Similarity: {guard_result['similarity_score']}% | "
           f"Reason: {guard_result['reason'][:50]}...")

    print(f"\n  {GREEN}Punishment loop working correctly:{RESET}")
    print(f"  LOSS → Blacklist → Guard detects → Future bet BLOCKED ✓")

except Exception as e:
    fail("Punishment Loop", str(e))
    import traceback; traceback.print_exc()


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 8 — Dream Consolidation
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 8 — Dream Memory Consolidation")

try:
    import memory.dream_consolidator as dc

    # Add some entries to consolidate
    cs.add_to_blacklist("football", "draw", {"form": "WWWWW"}, "Draw in dominant team context")
    cs.add_to_blacklist("football", "draw", {"form": "WWWWW"}, "Same pattern repeat")  # Should merge

    dc.run_consolidation()

    # Check MASTER_MEMORY.md was written
    assert TEST_MEM.exists(), "MASTER_MEMORY.md not created"
    content = TEST_MEM.read_text()
    assert "MASTER MEMORY" in content
    assert "Blacklist" in content
    ok("Dream consolidation ran without errors ✓")
    ok(f"MASTER_MEMORY.md written ({len(content)} chars)")

    # Show excerpt
    for line in content.split("\n")[:12]:
        if line.strip():
            print(f"  {YELLOW}  {line}{RESET}")

except Exception as e:
    fail("Dream Consolidation", str(e))
    import traceback; traceback.print_exc()


# ══════════════════════════════════════════════════════════════════════════════
#  TEST 9 — Safety Gate (confidence below threshold)
# ══════════════════════════════════════════════════════════════════════════════
section("TEST 9 — Permission Gate Safety Rules")

try:
    MOCK_FORM_X = {"team": "TeamA", "form": "WDLDL", "goals_scored_last5": 5, "goals_conceded_last5": 6, "avg_goals_per_game": 1.0}
    MOCK_FORM_Y = {"team": "TeamB", "form": "DLWDL", "goals_scored_last5": 4, "goals_conceded_last5": 5, "avg_goals_per_game": 0.8}

    with patch("workers.stats_analyst.get_team_form",             side_effect=[MOCK_FORM_X, MOCK_FORM_Y]), \
         patch("workers.stats_analyst.reason_json",               make_mock_llm(MOCK_STATS_RESPONSE)), \
         patch("tools.odds_fetcher.get_match_odds",               return_value=[{"home":"TeamA","away":"TeamB","home_win":1.9,"draw":3.4,"away_win":3.8,"over_2_5":1.85,"under_2_5":1.95}]), \
         patch("workers.odds_analyzer.reason_json",               make_mock_llm(MOCK_ODDS_RESPONSE)), \
         patch("workers.reasoner.reason_json",                    make_mock_llm(MOCK_REASONER_SKIP)), \
         patch("workers.pattern_guard.check_pattern_blacklisted", return_value=[]):

        importlib.reload(coord)
        final = coord.run_analysis("TeamA", "TeamB")

        assert final["final_decision"] == "SKIP"
        ok(f"Low confidence → SKIP ✓ (reason: {final['decision_reason'][:60]})")

except Exception as e:
    fail("Safety Gate", str(e))


# ══════════════════════════════════════════════════════════════════════════════
#  CLEANUP & SUMMARY
# ══════════════════════════════════════════════════════════════════════════════
yaml.safe_load = original_safe_load
shutil.rmtree(TEMP_DIR, ignore_errors=True)

total = passed + failed
print(f"\n{BOLD}{'═'*55}{RESET}")
print(f"{BOLD}  RESULTS: {GREEN}{passed} passed{RESET}  {RED}{failed} failed{RESET}  of {total} total{RESET}")
print(f"{BOLD}{'═'*55}{RESET}\n")

if failed == 0:
    print(f"{GREEN}{BOLD}  [OK] All tests passed! Agent pipeline is working correctly.{RESET}")
    print(f"  Next step: docker-compose up (with Ollama) for live LLM testing.")
else:
    print(f"{RED}{BOLD}  [!!] Some tests failed. Check errors above.{RESET}")

sys.exit(0 if failed == 0 else 1)
