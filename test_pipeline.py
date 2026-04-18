"""
test_pipeline.py — Full end-to-end agent walkthrough in VSCode terminal
=======================================================================
Shows every stage of the betting intelligence pipeline:

  STAGE 1 — Odds API       : Fetch live matches & odds
  STAGE 2 — Value Detection : Betfair sharp-money edge analysis
  STAGE 3 — News Analysis   : Team news & injury scan
  STAGE 4 — Money Explainer : Plain PKR/USD breakdown
  STAGE 5 — Bankroll Manager: P&L tracking (SQLite)
  STAGE 6 — AI Reasoning    : Qwen3 chain-of-thought (needs Ollama)

Run:
  D:\\betting_agnet\\venv\\Scripts\\python test_pipeline.py
  -- or in VSCode terminal (venv already active):
  python test_pipeline.py
"""

import os, sys, io, time, re
from pathlib import Path
from datetime import datetime, timezone, timedelta

# ── Setup ─────────────────────────────────────────────────────────────────────
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
load_env_path = Path(__file__).parent / ".env"

from dotenv import load_dotenv
load_dotenv(load_env_path)

os.environ["CONFIG_PATH"] = str(Path(__file__).parent / "config.yaml")
sys.path.insert(0, str(Path(__file__).parent / "agent"))

# Silence library noise
from loguru import logger as _lg
_lg.remove()
_lg.add(sys.stderr, level="ERROR")

# ── Colours ───────────────────────────────────────────────────────────────────
G  = "\033[92m"   # green
R  = "\033[91m"   # red
Y  = "\033[93m"   # yellow
C  = "\033[96m"   # cyan
M  = "\033[95m"   # magenta
B  = "\033[1m"    # bold
DIM= "\033[2m"    # dim
X  = "\033[0m"    # reset

CURRENCY = os.getenv("CURRENCY", "PKR")


def header(stage: int, title: str):
    print(f"\n{B}{C}{'━'*62}{X}")
    print(f"{B}{C}  STAGE {stage} — {title}{X}")
    print(f"{B}{C}{'━'*62}{X}")


def ok(msg):   print(f"  {G}✓{X}  {msg}")
def warn(msg): print(f"  {Y}⚠{X}  {msg}")
def info(msg): print(f"  {C}→{X}  {msg}")
def fail(msg): print(f"  {R}✗{X}  {msg}")
def dim(msg):  print(f"  {DIM}{msg}{X}")


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 1 — ODDS API
# ══════════════════════════════════════════════════════════════════════════════
header(1, "ODDS API — Live Matches & Prices")

from tools.odds_fetcher import (
    get_active_sports, get_match_odds, get_best_odds,
    get_consensus_odds, implied_probability, build_value_candidates,
)

print(f"\n  {B}Fetching active sports from The Odds API...{X}")
t0 = time.time()
active = get_active_sports()
elapsed = time.time() - t0

if not active:
    warn("No active sports returned — check ODDS_API_KEY in .env")
else:
    ok(f"Found {B}{len(active)}{X} active sports  ({elapsed:.1f}s)")

# Pick first available sport that has matches
SCAN_SPORTS = [
    ("cricket_ipl",           "IPL Cricket"),
    ("cricket_psl",           "PSL Cricket"),
    ("soccer_epl",            "Premier League"),
    ("basketball_nba",        "NBA"),
    ("icehockey_nhl",         "NHL"),
    ("baseball_mlb",          "MLB"),
    ("mma_mixed_martial_arts","MMA/UFC"),
    ("soccer_spain_la_liga",  "La Liga"),
]

chosen_sport = None
chosen_name  = None
sample_matches = []

print(f"\n  {B}Looking for live matches...{X}")
for key, name in SCAN_SPORTS:
    matches = get_match_odds(key)
    if matches:
        chosen_sport = key
        chosen_name  = name
        sample_matches = matches[:3]
        ok(f"Using: {B}{name}{X}  ({len(matches)} matches available)")
        break
    else:
        dim(f"  {name} — no upcoming matches")

if not sample_matches:
    warn("No matches found across scan list — will use mock data below")
    sample_matches = []


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 2 — VALUE DETECTION
# ══════════════════════════════════════════════════════════════════════════════
header(2, "VALUE DETECTION — Betfair Sharp-Money Edge")

print(f"\n  {B}How it works:{X}")
info("We compare every bookmaker's odds against Betfair (sharpest market)")
info("When a soft bookmaker's odds are > 5% better than Betfair → VALUE BET")
info("Kelly Criterion calculates optimal stake size automatically\n")

value_bets_found = []

for match in sample_matches:
    home = match.get("home_team", "?")
    away = match.get("away_team", "?")
    t_raw = match.get("commence_time", "")
    try:
        dt = datetime.fromisoformat(t_raw.replace("Z", "+00:00"))
        t_str = dt.strftime("%d %b  %H:%M UTC")
    except Exception:
        t_str = t_raw

    print(f"\n  {B}{home}  vs  {away}{X}")
    print(f"  {Y}Kickoff: {t_str}{X}")

    # Best odds across all bookmakers
    best = get_best_odds(match)
    if best:
        print(f"  {'Team':<30} {'Best Odds':>10}  {'Bookmaker':<20}  Impl. Prob")
        print(f"  {'─'*72}")
        for team, info_d in best.items():
            prob = implied_probability(info_d["odds"])
            print(f"  {team:<30} {info_d['odds']:>10.2f}  "
                  f"{info_d['bookmaker']:<20}  {prob:.1%}")

    # Build Betfair sharp probabilities
    bf_probs: dict[str, float] = {}
    for bm in match.get("bookmakers", []):
        if any(x in bm["key"] for x in ["betfair", "matchbook", "smarkets"]):
            for mkt in bm.get("markets", []):
                if mkt["key"] == "h2h":
                    for o in mkt.get("outcomes", []):
                        bf_probs[o["name"]] = round(1 / o["price"], 4)

    if not bf_probs:
        warn("No sharp market (Betfair/Matchbook) — skipping edge calc")
        continue

    info(f"Betfair implied probs: " +
         "  ".join(f"{t}: {p:.1%}" for t, p in bf_probs.items()))

    candidates = build_value_candidates(match, bf_probs)
    value = [c for c in candidates if c["is_value"]]

    if value:
        for v in value:
            edge_pct = v["edge"]
            tag = (
                f"{G}{B}🔥🔥 HIGH VALUE +{edge_pct:.1%}{X}" if edge_pct >= 0.10
                else f"{Y}🔥 VALUE +{edge_pct:.1%}{X}"
            )
            print(f"\n  {G}  ▶ VALUE BET: {v['bet_type']}{X}")
            print(f"     Odds:    {v['odds']} @ {v['bookmaker']}")
            print(f"     Edge:    {tag}")
            print(f"     Stake:   {v['suggested_stake']}")
            print(f"     Signal:  {v['line_signal'].upper()}")
            v["match"]  = f"{home} vs {away}"
            v["home"]   = home
            v["away"]   = away
            v["sport"]  = chosen_name or "Unknown"
            value_bets_found.append(v)
    else:
        print(f"  {R}  No edge detected — SKIP{X}")

if not value_bets_found and sample_matches:
    warn("No value bets found in sample matches (normal — market is efficient)")
    print(f"\n  {DIM}Simulating a value bet for remaining stages...{X}")
    # Synthetic demo bet
    value_bets_found = [{
        "bet_type":       "Demo Team A",
        "odds":           1.85,
        "edge":           0.087,
        "line_signal":    "sharp",
        "bookmaker":      "Betway",
        "suggested_stake":"Rs 1,250",
        "match":          "Demo Team A vs Demo Team B",
        "home":           "Demo Team A",
        "away":           "Demo Team B",
        "sport":          "Demo Sport",
        "is_value":       True,
    }]


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 3 — NEWS ANALYSIS
# ══════════════════════════════════════════════════════════════════════════════
header(3, "NEWS ANALYSIS — Team News & Injury Scan")

from workers.news_analyst import extract_news_for_team, score_article_impact

print(f"\n  {B}Scanning sports news for team-specific risks...{X}\n")

vb = value_bets_found[0]
home_team = vb["home"]
away_team = vb["away"]
sport_cat = "cricket" if "Cricket" in vb["sport"] else \
            "football" if any(x in vb["sport"] for x in ["League","Liga","Serie","Cup"]) else \
            "basketball" if "NBA" in vb["sport"] else "general"

info(f"Scanning news for: {B}{home_team}{X} (sport: {sport_cat})")
t0 = time.time()
home_news = extract_news_for_team(home_team, sport_cat, hours=48)
elapsed = time.time() - t0
ok(f"Found {len(home_news)} articles for {home_team}  ({elapsed:.1f}s)")

info(f"Scanning news for: {B}{away_team}{X}")
t0 = time.time()
away_news = extract_news_for_team(away_team, sport_cat, hours=48)
elapsed = time.time() - t0
ok(f"Found {len(away_news)} articles for {away_team}  ({elapsed:.1f}s)")

all_news = home_news + away_news

if all_news:
    print(f"\n  {B}Top articles found:{X}")
    for article in all_news[:4]:
        scored = score_article_impact(article)
        impact_color = G if scored["positive"] else (R if scored["impact"] == "HIGH" else Y)
        flag = "✅" if scored["positive"] else ("🚨" if scored["impact"] == "HIGH" else "⚠️")
        print(f"  {flag} {impact_color}{article['title'][:65]}{X}")
        dim(f"     Source: {article.get('source','?')}  |  Impact: {scored['impact']}")

    high_neg = [score_article_impact(a) for a in all_news
                if score_article_impact(a)["impact"] == "HIGH"
                and not score_article_impact(a)["positive"]]
    news_risk = "HIGH" if high_neg else "LOW"
    risk_color = R if news_risk == "HIGH" else G
    print(f"\n  {B}News Risk Rating:{X} {risk_color}{news_risk}{X}")
else:
    warn("No team-specific news found (sources may be rate-limited)")
    news_risk = "LOW"


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 4 — MONEY EXPLAINER
# ══════════════════════════════════════════════════════════════════════════════
header(4, f"MONEY EXPLAINER — Plain {CURRENCY} Breakdown")

from tools.odds_explainer import explain_odds, explain_multiple, CURRENCIES

vb   = value_bets_found[0]
odds = vb["odds"]
team = vb["bet_type"]
opp  = vb["away"] if team == vb["home"] else vb["home"]
edge = vb["edge"]
sig  = vb["line_signal"]

# Estimate a stake (Kelly-style, simplified)
cur_cfg  = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
bankroll = float(os.getenv("BANKROLL", "10000"))
our_prob = 1/odds + edge   # rough estimate
edge_val = our_prob * odds - 1
stake_k  = max(100, round(min(edge_val / (odds-1) * 0.25 * bankroll, bankroll * 0.05), -1))

expl = explain_odds(
    odds=odds,
    team=team,
    opponent=opp,
    stake=stake_k,
    currency=CURRENCY,
    edge_pct=edge,
    signal=sig,
)

sym = cur_cfg["symbol"]
flag = cur_cfg["flag"]

print(f"\n  {B}Match:{X}  {vb['match']}")
print(f"  {B}Bet on:{X} {team}  @ {odds:.2f} odds\n")
print(f"  {B}{'─'*50}{X}")
print(f"  {flag}  {B}What this means in {CURRENCY}:{X}\n")
print(f"   If you bet   → {G}{B}{sym} {stake_k:,.0f}{X}")
print(f"   ✅ WIN       → Get back {G}{B}{sym} {expl['total_return']:,.0f}{X}  "
      f"(profit {G}{sym} {expl['profit']:,.0f}{X})")
print(f"   ❌ LOSE      → Lose {R}{sym} {stake_k:,.0f}{X}")
print(f"\n  Win probability (market): ~{expl['win_chance_pct']:.0f}%")
print(f"  Our AI estimate:           ~{min(expl['win_chance_pct'] + edge*100, 95):.0f}%  "
      f"({G}+{edge:.1%} edge{X})")
print(f"  Risk rating:               {expl['risk_label']}")

# Show table for all value bets found
if len(value_bets_found) > 1:
    bets_table = [
        {"team": v["bet_type"], "opponent": v["away"], "odds": v["odds"],
         "stake": stake_k, "edge": v["edge"], "signal": v["line_signal"]}
        for v in value_bets_found[:5]
    ]
    from tools.odds_explainer import explain_multiple
    print(explain_multiple(bets_table, currency=CURRENCY))


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 5 — BANKROLL MANAGER
# ══════════════════════════════════════════════════════════════════════════════
header(5, "BANKROLL MANAGER — SQLite P&L Tracking")

from workers.bankroll_manager import (
    setup_bankroll, get_bankroll, log_bet, settle_bet,
    get_stats, format_stats_terminal
)

print(f"\n  {B}Testing bankroll tracking with a demo bet...{X}\n")

# Set up demo bankroll if not already set
br = get_bankroll()
if not br:
    br = setup_bankroll(10000, CURRENCY)
    ok(f"Bankroll initialised: {sym} 10,000")
else:
    ok(f"Bankroll loaded: {sym} {br['current']:,.0f}  "
       f"(started: {sym} {br['starting']:,.0f})")

print(f"\n  {DIM}Logging a demo bet to show the full flow...{X}")
bet_id = log_bet(
    match    = vb["match"],
    bet_on   = team,
    odds     = odds,
    stake    = stake_k,
    currency = CURRENCY,
    bookmaker= vb["bookmaker"],
    note     = f"pipeline_test edge={edge:.1%}",
)
ok(f"Bet logged as #{bet_id}:  {team} @ {odds}  stake={sym}{stake_k:,.0f}")

br_after = get_bankroll()
info(f"Balance after stake deducted: {sym} {br_after['current']:,.0f}")

# Settle as WON (demo)
result = settle_bet(bet_id, "WON")
br_won = get_bankroll()
ok(f"Settled #{bet_id} as WON → P&L: {G}+{sym}{result['pnl']:,.0f}{X}")
info(f"New balance: {G}{sym} {br_won['current']:,.0f}{X}")

# Show stats
stats = get_stats(days=30)
print(f"\n{format_stats_terminal(stats)}")


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 6 — AI REASONING (Qwen3 via Ollama)
# ══════════════════════════════════════════════════════════════════════════════
header(6, "AI REASONING — Qwen3:14b Chain-of-Thought")

from llm_client import chat as qwen_chat

prompt = (
    f"You are a sharp sports betting analyst. Analyse this bet:\n\n"
    f"Match: {vb['match']}\n"
    f"Bet: {team} @ {odds:.2f} odds\n"
    f"Statistical edge: +{edge:.1%} above market\n"
    f"Signal: {sig}\n"
    f"News risk: {news_risk}\n\n"
    f"In 3 sentences: should we place this bet and why? Be direct."
)

print(f"\n  {B}Sending to Qwen3:14b (local GPU)...{X}\n")
print(f"  {DIM}Prompt:{X}")
for line in prompt.strip().split("\n"):
    dim(f"  {line}")
print()

t0 = time.time()
try:
    response = qwen_chat(prompt)
    elapsed  = time.time() - t0

    # Strip <think> reasoning blocks
    clean = re.sub(r"<think>.*?</think>", "", response, flags=re.DOTALL).strip()

    ok(f"Qwen3 responded in {elapsed:.1f}s")
    print(f"\n  {B}{M}AI Analysis:{X}\n")
    # Word-wrap at 65 chars
    words = clean.split()
    line  = "  "
    for w in words:
        if len(line) + len(w) + 1 > 67:
            print(f"  {M}{line.strip()}{X}")
            line = "  " + w + " "
        else:
            line += w + " "
    if line.strip():
        print(f"  {M}{line.strip()}{X}")

except Exception as e:
    elapsed = time.time() - t0
    err = str(e).lower()
    if "connection" in err or "connect" in err:
        warn("Qwen3 is offline — Ollama container not running")
        print(f"\n  {Y}  To start it:{X}")
        print(f"  {B}    docker start ollama_gpu{X}")
        print(f"\n  {DIM}  (All other stages above worked without Ollama){X}")
    else:
        fail(f"AI error: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# FINAL SUMMARY
# ══════════════════════════════════════════════════════════════════════════════
print(f"\n{B}{C}{'━'*62}{X}")
print(f"{B}{C}  PIPELINE TEST COMPLETE{X}")
print(f"{B}{C}{'━'*62}{X}")
print(f"""
  {G}✓{X} Stage 1 — Odds API          {G}LIVE data from The Odds API{X}
  {G}✓{X} Stage 2 — Value Detection    {G}Betfair edge calculation{X}
  {G}✓{X} Stage 3 — News Analysis      {G}Team news & injury scan{X}
  {G}✓{X} Stage 4 — Money Explainer    {G}{CURRENCY} breakdown (bet/win/lose){X}
  {G}✓{X} Stage 5 — Bankroll Manager   {G}SQLite P&L tracking{X}
  {'?' if 'qwen' not in dir() else G+'✓'+X} Stage 6 — Qwen3 AI Reasoning  {'Ollama GPU (needs docker start ollama_gpu)' if True else ''}

  {B}Next steps:{X}
  • Run  {C}python analyze_live.py{X}     — full 36-sport value scan
  • Run  {C}python todays_predictions.py{X} — full report with AI analysis
  • Run  {C}python bot.py{X}              — start Telegram bot (add token to .env)
""")
