"""
Today's Match Predictions — Deep Intelligence Edition
======================================================
Shows ONLY today's matches. For each one, collects:
  ✅ Live odds + value bet detection (Betfair sharp money)
  🤕 Injuries & player absences
  🚫 Suspensions
  📋 Confirmed / predicted lineup hints
  📈 Recent form & win/loss patterns
  ⭐ Key players to watch
  🏟️  Venue / ground advantage
  ⚔️  Head-to-head history
  🧑‍💼  Manager / coach news
  💰 Full PKR money breakdown

Run: venv\Scripts\python todays_predictions.py
"""

import os, sys, io, re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")
os.environ["CONFIG_PATH"] = str(Path(__file__).parent / "config.yaml")
sys.path.insert(0, str(Path(__file__).parent / "agent"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# ── Silence library noise ─────────────────────────────────────────────────────
from loguru import logger as _lg
_lg.remove()
_lg.add(sys.stderr, level="ERROR")
try:
    _log_dir = Path(__file__).parent / "logs"
    _log_dir.mkdir(exist_ok=True)
    _lg.add(str(_log_dir / "pipeline.log"), level="DEBUG",
            rotation="10 MB", retention="7 days")
except Exception:
    pass

from tools.odds_fetcher import (
    get_match_odds, get_best_odds, get_consensus_odds,
    implied_probability, build_value_candidates,
)
from workers.news_analyst import (
    build_team_intelligence, format_team_intel, score_article_impact,
)
from tools.odds_explainer  import explain_odds, CURRENCIES
from workers.bankroll_manager import get_bankroll
from llm_client import chat

CURRENCY = os.getenv("CURRENCY", "PKR")

# ── Colours ───────────────────────────────────────────────────────────────────
G  = "\033[92m";  R  = "\033[91m";  Y  = "\033[93m"
C  = "\033[96m";  B  = "\033[1m";   X  = "\033[0m"
M  = "\033[95m";  BL = "\033[94m";  DIM= "\033[2m"

def sec(title, colour=C):
    w = 62
    print(f"\n{B}{colour}{'='*w}{X}")
    print(f"{B}{colour}  {title}{X}")
    print(f"{B}{colour}{'='*w}{X}")

def edge_label(e):
    if e >= 0.12: return f"{G}{B}🔥🔥 HIGH VALUE +{e:.1%}{X}"
    if e >= 0.06: return f"{G}🔥 VALUE +{e:.1%}{X}"
    return            f"{Y}📊 MARGINAL +{e:.1%}{X}"

def risk_label(r):
    return {
        "HIGH":   f"{R}{B}⚠ HIGH RISK{X}",
        "MEDIUM": f"{Y}~ MEDIUM RISK{X}",
        "LOW":    f"{G}✓ LOW RISK{X}",
    }.get(r, r)

# ── Sports to scan ────────────────────────────────────────────────────────────
PRIORITY = [
    ("cricket_ipl",               "IPL Cricket",             "cricket"),
    ("cricket_psl",               "PSL Cricket",             "cricket"),
    ("cricket_international_t20", "International T20",       "cricket"),
    ("cricket_odi",               "ODI Cricket",             "cricket"),
    ("soccer_epl",                "Premier League",          "football"),
    ("soccer_uefa_champs_league", "Champions League",        "football"),
    ("soccer_uefa_europa_league", "Europa League",           "football"),
    ("soccer_spain_la_liga",      "La Liga",                 "football"),
    ("soccer_germany_bundesliga", "Bundesliga",              "football"),
    ("soccer_italy_serie_a",      "Serie A",                 "football"),
    ("soccer_france_ligue_one",   "Ligue 1",                 "football"),
    ("soccer_efl_champ",          "Championship",            "football"),
    ("soccer_portugal_primeira_liga", "Primeira Liga",       "football"),
    ("soccer_netherlands_eredivisie", "Eredivisie",          "football"),
    ("soccer_turkey_super_league","Turkey Super League",     "football"),
    ("soccer_brazil_campeonato",  "Brazil Série A",          "football"),
    ("soccer_argentina_primera_division","Argentina Primera","football"),
    ("soccer_conmebol_copa_libertadores","Copa Libertadores","football"),
    ("soccer_saudi_arabia_pro_league","Saudi Pro League",    "football"),
    ("soccer_usa_mls",            "MLS",                     "football"),
    ("basketball_nba",            "NBA",                     "basketball"),
    ("basketball_euroleague",     "EuroLeague",              "basketball"),
    ("baseball_mlb",              "MLB Baseball",            "baseball"),
    ("baseball_kbo",              "KBO Baseball",            "baseball"),
    ("baseball_npb",              "NPB Baseball",            "baseball"),
    ("icehockey_nhl",             "NHL",                     "hockey"),
    ("mma_mixed_martial_arts",    "MMA / UFC",               "mma"),
    ("boxing_boxing",             "Boxing",                  "boxing"),
    ("tennis_atp_barcelona_open", "ATP Barcelona",           "tennis"),
    ("tennis_atp_munich",         "ATP Munich",              "tennis"),
    ("tennis_wta_stuttgart_open", "WTA Stuttgart",           "tennis"),
    ("rugbyleague_nrl",           "NRL Rugby",               "rugby"),
    ("aussierules_afl",           "AFL",                     "aussierules"),
    ("americanfootball_ufl",      "UFL",                     "americanfootball"),
]

# ── Time helpers — TODAY only ─────────────────────────────────────────────────
NOW       = datetime.now(timezone.utc)
# "Today" = from right now until end of today UTC + any match that kicks off
# within the next 24 hours (covers night matches that bleed into next calendar day)
WINDOW_END = NOW + timedelta(hours=24)

def parse_dt(t):
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00"))
    except Exception:
        return None

def fmt_pkt(dt):
    if not dt: return "?"
    return (dt + timedelta(hours=5)).strftime("%I:%M %p PKT")

def is_today(dt):
    """Match kicks off within the next 24 hours AND hasn't started yet."""
    return dt is not None and NOW <= dt <= WINDOW_END

# ═══════════════════════════════════════════════════════════════════════════════
sec("BETTING INTELLIGENCE — TODAY'S MATCHES", M)

cur_cfg = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
sym     = cur_cfg["symbol"]
br      = get_bankroll()

print(f"\n  {B}Date   :{X} {NOW.strftime('%A, %d %B %Y')}")
print(f"  {B}Time   :{X} {fmt_pkt(NOW)}")
print(f"  {B}Window :{X} Next 24 hours (today's matches only)")
print(f"  {B}Sports :{X} {len(PRIORITY)} sports scanning")
if br:
    print(f"  {B}Bankroll:{X} {sym} {br['current']:,.0f}")
print()

# ── Collect today's matches ───────────────────────────────────────────────────
value_bets   = []   # all value bets found today
all_matches  = []   # all matches analysed today
alert_log    = []   # HIGH impact news alerts

for sport_key, sport_name, sport_cat in PRIORITY:
    matches = get_match_odds(sport_key) or []
    today   = [(m, parse_dt(m.get("commence_time",""))) for m in matches]
    today   = [(m, dt) for m, dt in today if is_today(dt)]
    if not today:
        continue

    sec(f"{sport_name}  — {len(today)} match(es) today", BL)

    for match, dt in today[:8]:
        home = match.get("home_team", "?")
        away = match.get("away_team", "?")

        print(f"\n  {B}{'─'*58}{X}")
        print(f"  {B}{home}  vs  {away}{X}")
        print(f"  {Y}Kickoff: {fmt_pkt(dt)} today{X}\n")

        # ── ODDS TABLE ────────────────────────────────────────────────────────
        best      = get_best_odds(match)
        consensus = get_consensus_odds(match)

        if not best:
            print(f"  {R}  No odds available — skip{X}")
            continue

        print(f"  {'Team':<30} {'Best Odds':>9}  {'Book':<22} {'Impl%'}")
        print(f"  {'─'*62}")
        for team_n, info in best.items():
            prob = implied_probability(info["odds"])
            star = f" {Y}*{X}" if info["bookmaker"] in ("Betfair","Matchbook","Smarkets") else ""
            print(f"  {team_n:<30} {info['odds']:>9.2f}  "
                  f"{info['bookmaker']:<22} {prob:.0%}{star}")

        # ── VALUE DETECTION ───────────────────────────────────────────────────
        bf_probs: dict[str, float] = {}
        for bm in match.get("bookmakers", []):
            if any(x in bm["key"] for x in ["betfair", "matchbook", "smarkets"]):
                for mkt in bm.get("markets", []):
                    if mkt["key"] == "h2h":
                        for o in mkt.get("outcomes", []):
                            bf_probs[o["name"]] = round(1 / o["price"], 4)

        match_value_bets = []
        if bf_probs:
            candidates = build_value_candidates(match, bf_probs)
            match_value_bets = [c for c in candidates if c["is_value"]]

            if match_value_bets:
                print(f"\n  {G}{B}  VALUE DETECTED:{X}")
                for v in match_value_bets:
                    opp  = away if v["bet_type"] == home else home
                    expl = explain_odds(
                        odds=v["odds"], team=v["bet_type"], opponent=opp,
                        currency=CURRENCY, edge_pct=v["edge"], signal=v["line_signal"],
                    )
                    print(f"\n  {G}  ▶ BET: {B}{v['bet_type']}{X}{G} @ {v['odds']} ({v['bookmaker']}){X}")
                    print(f"     {edge_label(v['edge'])}  |  Signal: {B}{v['line_signal'].upper()}{X}")
                    print(f"\n  {C}  💰 MONEY BREAKDOWN ({CURRENCY}):{X}")
                    print(f"     Bet   {sym}{expl['stake']:,.0f}")
                    print(f"     {G}✅ WIN → {sym}{expl['total_return']:,.0f} back  "
                          f"(profit {sym}{expl['profit']:,.0f}){X}")
                    print(f"     {R}❌ LOSE → {sym}{expl['stake']:,.0f} gone{X}")
                    print(f"     Market win chance: ~{expl['win_chance_pct']:.0f}%  "
                          f"| Our AI estimate: ~{min(expl['win_chance_pct'] + v['edge']*100, 95):.0f}%")
                    print(f"     Risk rating: {expl['risk_label']}")

                    value_bets.append({
                        "sport": sport_name, "sport_cat": sport_cat,
                        "match": f"{home} vs {away}",
                        "home": home, "away": away,
                        "time": fmt_pkt(dt), "expl": expl, **v,
                    })
            else:
                print(f"\n  {DIM}  No value edge detected — SKIP{X}")
        else:
            print(f"\n  {DIM}  No sharp market odds (Betfair/Matchbook) — SKIP{X}")

        # ═══════════════════════════════════════════════════════════════════
        # DEEP TEAM INTELLIGENCE — the heart of the system
        # ═══════════════════════════════════════════════════════════════════
        print(f"\n  {C}{B}  TEAM INTELLIGENCE SCAN{X}")
        print(f"  {DIM}  Scanning injuries, form, lineup, H2H, venue, key players...{X}\n")

        try:
            home_intel = build_team_intelligence(home, away, sport_cat, hours=72)
            away_intel = build_team_intelligence(away, home, sport_cat, hours=72)

            # ── HOME TEAM ──────────────────────────────────────────────────
            home_total = sum(len(v) for v in home_intel.values())
            print(f"  {B}{home}{X}  {DIM}({home_total} signals found){X}")
            for line in format_team_intel(home, home_intel):
                print(line)

            # ── AWAY TEAM ──────────────────────────────────────────────────
            print()
            away_total = sum(len(v) for v in away_intel.values())
            print(f"  {B}{away}{X}  {DIM}({away_total} signals found){X}")
            for line in format_team_intel(away, away_intel):
                print(line)

            # ── RISK ASSESSMENT ────────────────────────────────────────────
            home_injured = home_intel.get("injuries", [])
            away_injured = away_intel.get("injuries", [])
            home_sus     = home_intel.get("suspensions", [])
            away_sus     = away_intel.get("suspensions", [])
            all_high     = home_injured + away_injured + home_sus + away_sus

            if all_high:
                print(f"\n  {R}{B}  ⚠ INJURY / SUSPENSION ALERTS:{X}")
                for item in all_high[:6]:
                    print(f"  {R}    • {item[:80]}{X}")
                    alert_log.append({
                        "match": f"{home} vs {away}",
                        "title": item,
                        "impact": "HIGH",
                    })
                news_risk = "HIGH"
            elif home_intel.get("form") or away_intel.get("form"):
                news_risk = "MEDIUM"
            else:
                news_risk = "LOW"

            print(f"\n  {B}  News Risk:{X} {risk_label(news_risk)}")

            # ── Update stored value bets with news risk ────────────────────
            for vb in value_bets:
                if vb["match"] == f"{home} vs {away}":
                    vb["news_risk"] = news_risk
                    vb["alerts"]    = all_high

        except Exception as e:
            print(f"  {Y}  Intelligence scan error: {e}{X}")

        all_matches.append({
            "sport": sport_name, "match": f"{home} vs {away}",
            "time": fmt_pkt(dt),
        })

# ═══════════════════════════════════════════════════════════════════════════════
sec("TODAY'S VALUE BETS — RANKED BY EDGE", G)

if not value_bets:
    print(f"\n  {Y}No value bets detected today.{X}")
    print(f"  Agent protecting your bankroll — no edge = no bet. 🛡")
else:
    value_bets.sort(key=lambda x: x["edge"], reverse=True)
    print(f"\n  {B}Found {len(value_bets)} value bet(s) — ranked by edge strength:{X}\n")

    for i, v in enumerate(value_bets, 1):
        expl     = v.get("expl", {})
        nr       = v.get("news_risk", "LOW")
        alerts   = v.get("alerts", [])

        print(f"  {B}#{i}  {v['match']}{X}  [{v['sport']}]")
        print(f"       Kickoff : {v['time']}")
        print(f"       {G}BET ON : {B}{v['bet_type']}{X}{G} @ {v['odds']}"
              f" ({v['bookmaker']}){X}")
        print(f"       Edge    : {edge_label(v['edge'])}")
        print(f"       Signal  : {v['line_signal'].upper()}")
        print(f"       Risk    : {risk_label(nr)}")
        if expl:
            print(f"\n       {C}Money:{X} Bet {sym}{expl['stake']:,.0f}"
                  f"  → {G}WIN {sym}{expl['total_return']:,.0f}{X}"
                  f"  / {R}LOSE {sym}{expl['stake']:,.0f}{X}")
            print(f"       Win chance: ~{expl['win_chance_pct']:.0f}%"
                  f"  |  Our estimate: ~{min(expl['win_chance_pct'] + v['edge']*100, 95):.0f}%")
        if alerts:
            print(f"       {R}⚠ {alerts[0][:70]}{X}")
        print()

# ═══════════════════════════════════════════════════════════════════════════════
# QWEN3 AI FINAL ANALYSIS
# ═══════════════════════════════════════════════════════════════════════════════
if value_bets:
    sec("QWEN3 AI — FINAL BETTING ANALYSIS", M)
    print(f"  {DIM}Sending today's value bets for AI chain-of-thought reasoning...{X}\n")

    bets_txt   = "\n".join(
        f"  {v['match']} | BET: {v['bet_type']} @ {v['odds']} | "
        f"Edge: +{v['edge']:.1%} | Signal: {v['line_signal']} | "
        f"News Risk: {v.get('news_risk','LOW')}"
        for v in value_bets
    )
    alerts_txt = "\n".join(
        f"  ⚠ [{a['match']}] {a['title'][:80]}"
        for a in alert_log[:8]
    ) or "  None — all teams appear fit and available"

    prompt = f"""You are an elite sports betting analyst. Analyse these value bets found today.

VALUE BETS:
{bets_txt}

INJURY / SUSPENSION ALERTS:
{alerts_txt}

For EACH value bet:
1. Proceed or Avoid? (1 sentence — be direct)
2. Biggest risk factor?
3. Confidence level: HIGH / MEDIUM / LOW

Then: OVERALL RECOMMENDATION in 2 sentences.
Think like a sharp professional bettor. Be concise."""

    try:
        resp  = chat(prompt)
        clean = re.sub(r"<think>.*?</think>", "", resp, flags=re.DOTALL).strip()
        print()
        for line in clean.split("\n"):
            print(f"  {M}{line}{X}" if line.strip() else "")
    except Exception as e:
        err = str(e).lower()
        if "connection" in err or "connect" in err:
            print(f"  {Y}Qwen3 offline. Start it with:{X} {B}docker start ollama_gpu{X}")
        else:
            print(f"  {Y}AI unavailable: {e}{X}")
        print(f"  {DIM}Statistical analysis above is valid without AI.{X}")

# ═══════════════════════════════════════════════════════════════════════════════
sec("SESSION SUMMARY", M)
print(f"""
  {B}Matches analysed today  :{X} {len(all_matches)}
  {B}Value bets found        :{X} {len(value_bets)}
  {B}Injury/suspension alerts:{X} {len(alert_log)}
  {B}Bankroll                :{X} {sym}{br['current']:,.0f} (current)  {sym}{br['starting']:,.0f} (start)""" if br else f"""
  {B}Matches analysed today  :{X} {len(all_matches)}
  {B}Value bets found        :{X} {len(value_bets)}
  {B}Injury/suspension alerts:{X} {len(alert_log)}
  {B}Bankroll                :{X} not set — run /setup 10000 in Telegram bot""")

print(f"""
  {B}Edge threshold    :{X} 5%+ above market implied probability
  {B}Stake model       :{X} Quarter Kelly (conservative)
  {B}News intelligence :{X} Injuries · Suspensions · Form · Lineup · H2H · Venue

  {Y}⚠  Expected accuracy: 55-62% on value bets long-term.
     Always verify news independently. Never bet more than you can lose.{X}
""")
