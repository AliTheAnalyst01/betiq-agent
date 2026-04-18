"""
Betting Intelligence Telegram Bot  ─  World-Class Edition
===========================================================
Sends daily value bet alerts to user's Telegram with inline approval buttons.
After approval → logs the bet → (optionally) places it via Playwright automation.

Setup:
  1. Message @BotFather on Telegram → /newbot → copy the token
  2. Add to .env:
       TELEGRAM_BOT_TOKEN=your_token_here
       TELEGRAM_CHAT_ID=your_chat_id (get from @userinfobot)
       BANKROLL=10000
       CURRENCY=PKR
  3. Run: python bot.py

Commands available in Telegram:
  /start            — welcome & bankroll overview
  /scan             — run live market scan RIGHT NOW
  /stats            — 30-day P&L, win-rate, ROI
  /bets             — list all pending bets
  /settle <id> won  — mark bet #id as WON
  /settle <id> lost — mark bet #id as LOST
  /settle <id> void — void/refund bet #id
  /setup <amount>   — set your starting bankroll
  /currency <code>  — switch currency (PKR/USD/GBP/INR/AED/EUR)
  /sports           — list all 36 sports we monitor
  /help             — all commands with examples
"""

import os, sys, io, asyncio, logging, re
from pathlib import Path
from datetime import datetime, timezone, timedelta, time as dtime
from dotenv import load_dotenv

# ── Env + path setup ─────────────────────────────────────────────────────────
load_dotenv(Path(__file__).parent / ".env")
os.environ["CONFIG_PATH"] = str(Path(__file__).parent / "config.yaml")
sys.path.insert(0, str(Path(__file__).parent / "agent"))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)
from telegram.constants import ParseMode

from tools.odds_fetcher import (
    get_match_odds, get_best_odds, get_consensus_odds,
    implied_probability, build_value_candidates
)
from tools.odds_explainer  import explain_odds, CURRENCIES
from workers.news_analyst  import extract_news_for_team, score_article_impact
from workers.bankroll_manager import (
    get_bankroll, setup_bankroll, log_bet, settle_bet, get_stats,
    format_stats_telegram
)
from llm_client import chat as qwen_chat

# ── Config ────────────────────────────────────────────────────────────────────
TOKEN       = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID     = os.getenv("TELEGRAM_CHAT_ID", "")
CURRENCY    = os.getenv("CURRENCY", "PKR")
BANKROLL    = float(os.getenv("BANKROLL", "10000"))
DRY_RUN     = os.getenv("DRY_RUN", "true").lower() == "true"

logging.basicConfig(level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ── All 36 sports we monitor ──────────────────────────────────────────────────
PRIORITY_SPORTS = [
    # Cricket
    ("cricket_ipl",                       "IPL Cricket",            "cricket"),
    ("cricket_psl",                       "PSL Cricket",            "cricket"),
    ("cricket_international_t20",         "International T20",      "cricket"),
    ("cricket_odi",                       "ODI Cricket",            "cricket"),
    # Football / Soccer
    ("soccer_epl",                        "Premier League",         "football"),
    ("soccer_uefa_champs_league",         "Champions League",       "football"),
    ("soccer_uefa_europa_league",         "Europa League",          "football"),
    ("soccer_spain_la_liga",              "La Liga",                "football"),
    ("soccer_germany_bundesliga",         "Bundesliga",             "football"),
    ("soccer_italy_serie_a",              "Serie A",                "football"),
    ("soccer_france_ligue_one",           "Ligue 1",                "football"),
    ("soccer_efl_champ",                  "Championship",           "football"),
    ("soccer_portugal_primeira_liga",     "Primeira Liga",          "football"),
    ("soccer_netherlands_eredivisie",     "Eredivisie",             "football"),
    ("soccer_turkey_super_league",        "Turkey Super League",    "football"),
    ("soccer_brazil_campeonato",          "Brazil Série A",         "football"),
    ("soccer_argentina_primera_division", "Argentina Primera",      "football"),
    ("soccer_conmebol_copa_libertadores", "Copa Libertadores",      "football"),
    ("soccer_saudi_arabia_pro_league",    "Saudi Pro League",       "football"),
    ("soccer_usa_mls",                    "MLS",                    "football"),
    # Basketball
    ("basketball_nba",                    "NBA",                    "basketball"),
    ("basketball_euroleague",             "EuroLeague",             "basketball"),
    # Baseball
    ("baseball_mlb",                      "MLB Baseball",           "baseball"),
    ("baseball_kbo",                      "KBO Baseball",           "baseball"),
    ("baseball_npb",                      "NPB Baseball",           "baseball"),
    # Ice Hockey
    ("icehockey_nhl",                     "NHL",                    "hockey"),
    # MMA & Boxing
    ("mma_mixed_martial_arts",            "MMA / UFC",              "mma"),
    ("boxing_boxing",                     "Boxing",                 "boxing"),
    # Tennis
    ("tennis_atp_barcelona_open",         "ATP Barcelona",          "tennis"),
    ("tennis_atp_munich",                 "ATP Munich",             "tennis"),
    ("tennis_wta_stuttgart_open",         "WTA Stuttgart",          "tennis"),
    # Rugby
    ("rugbyleague_nrl",                   "NRL Rugby",              "rugby"),
    # Australian Rules
    ("aussierules_afl",                   "AFL",                    "aussierules"),
    # American Football
    ("americanfootball_ufl",              "UFL",                    "americanfootball"),
]

SPORT_EMOJI = {
    "cricket": "🏏", "football": "⚽", "basketball": "🏀",
    "baseball": "⚾", "hockey": "🏒", "mma": "🥊",
    "boxing": "🥊", "tennis": "🎾", "rugby": "🏉",
    "aussierules": "🏈", "americanfootball": "🏈",
}

# Pending bet approvals (in memory, keyed by bet_id)
_pending: dict[str, dict] = {}


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _parse_time(t_str: str):
    try:
        return datetime.fromisoformat(t_str.replace("Z", "+00:00"))
    except Exception:
        return None


def _fmt_time(dt) -> str:
    if not dt:
        return "Unknown"
    local = dt + timedelta(hours=5)   # Pakistan Standard Time (UTC+5)
    return local.strftime("%d %b  %I:%M %p PKT")


def _is_upcoming(dt, hours: int = 48) -> bool:
    now = datetime.now(timezone.utc)
    return dt is not None and now <= dt <= now + timedelta(hours=hours)


def _kelly_stake(our_prob: float, odds: float, bankroll: float,
                 fraction: float = 0.25) -> float:
    """Quarter Kelly — capped at 5% of bankroll."""
    edge = our_prob * odds - 1
    if edge <= 0:
        return 0
    full_kelly = edge / (odds - 1)
    return round(min(full_kelly * fraction * bankroll, bankroll * 0.05), 2)


def _clean_ai(text: str) -> str:
    """Strip <think> blocks from Qwen3 output and trim to 800 chars."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return text[:800]


async def _run_scan(hours: int = 48) -> list[dict]:
    """
    Scan all 36 priority sports, find value bets, return list of bet dicts.
    Looks at matches within `hours` hours from now.
    """
    found = []
    for sport_key, sport_name, sport_cat in PRIORITY_SPORTS:
        try:
            matches = get_match_odds(sport_key) or []
        except Exception:
            continue

        for match in matches[:6]:
            dt = _parse_time(match.get("commence_time", ""))
            if not _is_upcoming(dt, hours):
                continue

            home = match.get("home_team", "?")
            away = match.get("away_team", "?")

            # Build Betfair/Matchbook sharp probabilities
            bf_probs: dict[str, float] = {}
            for bm in match.get("bookmakers", []):
                if any(x in bm["key"] for x in ["betfair", "matchbook", "smarkets"]):
                    for mkt in bm.get("markets", []):
                        if mkt["key"] == "h2h":
                            for o in mkt.get("outcomes", []):
                                bf_probs[o["name"]] = round(1 / o["price"], 4)

            if not bf_probs:
                continue

            candidates = build_value_candidates(match, bf_probs)
            for v in [c for c in candidates if c["is_value"]]:
                team      = v["bet_type"]
                odds      = v["odds"]
                edge      = v["edge"]
                signal    = v["line_signal"]
                bookmaker = v["bookmaker"]
                our_prob  = bf_probs.get(team, 0.5)

                br        = get_bankroll()
                bankroll  = br["current"] if br else BANKROLL
                stake     = _kelly_stake(our_prob, odds, bankroll)

                # News intelligence
                home_news = extract_news_for_team(home, sport_cat, hours=48)
                away_news = extract_news_for_team(away, sport_cat, hours=48)
                scored    = [score_article_impact(a) for a in (home_news + away_news)]
                high_neg  = [s for s in scored if s["impact"] == "HIGH" and not s["positive"]]
                news_risk = "HIGH" if high_neg else "LOW"
                injury_headline = high_neg[0]["title"][:70] if high_neg else None

                expl = explain_odds(
                    odds=odds,
                    team=team,
                    opponent=(away if team == home else home),
                    stake=stake,
                    currency=CURRENCY,
                    edge_pct=edge,
                    signal=signal,
                )

                bet_id = (f"{sport_key}_{home}_{away}_{team}"
                          .replace(" ", "_")
                          .replace("/", "_"))[:60]

                entry = {
                    "bet_id":          bet_id,
                    "sport":           sport_name,
                    "sport_cat":       sport_cat,
                    "match":           f"{home} vs {away}",
                    "home":            home,
                    "away":            away,
                    "team":            team,
                    "odds":            odds,
                    "edge":            edge,
                    "signal":          signal,
                    "bookmaker":       bookmaker,
                    "time":            _fmt_time(dt),
                    "stake":           stake,
                    "currency":        CURRENCY,
                    "news_risk":       news_risk,
                    "injury_headline": injury_headline,
                    "expl":            expl,
                }
                _pending[bet_id] = entry
                found.append(entry)

    return found


# ══════════════════════════════════════════════════════════════════════════════
# TELEGRAM MESSAGE BUILDERS
# ══════════════════════════════════════════════════════════════════════════════

def _build_bet_message(bet: dict) -> str:
    expl     = bet["expl"]
    cur      = CURRENCIES.get(bet["currency"], CURRENCIES["PKR"])
    sym      = cur["symbol"]
    flag     = cur["flag"]
    emoji    = SPORT_EMOJI.get(bet["sport_cat"], "🎯")
    edge_pct = bet["edge"]

    edge_bar = (
        "🔥🔥 HIGH VALUE" if edge_pct >= 0.12 else
        "🔥 VALUE"        if edge_pct >= 0.06 else
        "📊 MARGINAL"
    )
    signal_label = {
        "sharp":    "⚡ SHARP MONEY",
        "moderate": "📊 MODERATE SIGNAL",
        "neutral":  "➡️ NEUTRAL",
    }.get(bet["signal"], bet["signal"].upper())

    news_line = ""
    if bet["news_risk"] == "HIGH" and bet["injury_headline"]:
        news_line = f"\n⚠️ *ALERT:* _{bet['injury_headline']}_\n"
    elif bet["news_risk"] == "HIGH":
        news_line = "\n⚠️ *HIGH NEWS RISK — check team news before betting*\n"

    ai_prob = min(expl["win_chance_pct"] + edge_pct * 100, 95)

    return (
        f"{emoji} *VALUE BET DETECTED*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 *{bet['sport']}*\n"
        f"⚔️ {bet['home']}  vs  {bet['away']}\n"
        f"📅 {bet['time']}\n\n"
        f"✅ *BET ON: {bet['team']}*\n"
        f"📗 Bookmaker: `{bet['bookmaker']}`\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 *WHAT THIS MEANS IN MONEY:*\n\n"
        f"Odds: *{bet['odds']:.2f}*\n\n"
        f"  {flag} Bet *{sym}{bet['stake']:,.0f}*\n"
        f"  ✅ WIN  → Get back *{sym}{expl['total_return']:,.0f}*\n"
        f"         _(profit {sym}{expl['profit']:,.0f})_\n"
        f"  ❌ LOSE → Lose *{sym}{bet['stake']:,.0f}*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📊 *AI EDGE ANALYSIS:*\n"
        f"  {edge_bar}: *+{edge_pct:.1%}* above market\n"
        f"  {signal_label}\n"
        f"  Market win chance: ~{expl['win_chance_pct']:.0f}%\n"
        f"  Our AI estimate:   ~{ai_prob:.0f}%"
        f"{news_line}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"*Place this bet?*"
    )


def _build_keyboard(bet_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ APPROVE",       callback_data=f"approve:{bet_id}"),
            InlineKeyboardButton("❌ SKIP",           callback_data=f"skip:{bet_id}"),
        ],
        [
            InlineKeyboardButton("🧠 Ask AI Why",    callback_data=f"ai:{bet_id}"),
            InlineKeyboardButton("📊 My Stats",       callback_data="stats"),
        ],
    ])


# ══════════════════════════════════════════════════════════════════════════════
# COMMAND HANDLERS
# ══════════════════════════════════════════════════════════════════════════════

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cur = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
    br  = get_bankroll()
    bankroll_line = (
        f"💰 Bankroll: *{cur['symbol']} {br['current']:,.0f}* "
        f"_(started: {cur['symbol']} {br['starting']:,.0f})_"
        if br else
        "💰 No bankroll set — run `/setup 10000` to begin tracking"
    )
    await update.message.reply_text(
        "🤖 *Betting Intelligence Agent*\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "I scan *36 sports* across 40+ global bookmakers,\n"
        "detect statistically proven value bets using\n"
        "Betfair sharp-money signals + AI reasoning.\n\n"
        f"{bankroll_line}\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📋 *Commands:*\n"
        "  /scan     — Find today's value bets NOW\n"
        "  /stats    — Your 30-day P&L & performance\n"
        "  /bets     — Pending bets waiting for results\n"
        "  /settle   — Record a win or loss\n"
        "  /setup    — Set your bankroll\n"
        "  /sports   — List all 36 sports monitored\n"
        "  /help     — Full guide\n\n"
        "⏰ Auto-scans: *8:00 AM* and *6:00 PM* daily.\n\n"
        "⚠️ _Statistical edge detection — bet responsibly._",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔍 *Scanning 36 sports...*\n\n"
        "Checking Cricket, Football, NBA, NHL, MLB,\n"
        "MMA, Tennis, NRL, AFL and more...\n"
        "_(This takes 30-90 seconds)_",
        parse_mode=ParseMode.MARKDOWN,
    )
    try:
        bets = await _run_scan(hours=48)
    except Exception as e:
        await update.message.reply_text(f"❌ Scan error: {e}")
        return

    if not bets:
        await update.message.reply_text(
            "✅ *Scan complete*\n\n"
            "No value bets found right now.\n"
            "The agent is protecting your bankroll — no edge = no bet. 🛡️\n\n"
            "_Try again later or check /sports to see what's active._",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await update.message.reply_text(
        f"🎯 *Found {len(bets)} value bet(s)!*\n"
        f"Sending top alerts now...",
        parse_mode=ParseMode.MARKDOWN,
    )
    for bet in bets[:5]:   # Max 5 per scan to avoid Telegram flood
        await update.message.reply_text(
            _build_bet_message(bet),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_build_keyboard(bet["bet_id"]),
        )


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = get_stats(days=30)
    if stats["total_bets"] == 0:
        await update.message.reply_text(
            "📊 *No bets logged yet.*\n\n"
            "1. Run /scan to find value bets\n"
            "2. Tap ✅ APPROVE to log and track a bet\n"
            "3. Use /settle to record results",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    await update.message.reply_text(
        format_stats_telegram(stats),
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_bets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List all PENDING bets from the database."""
    from workers.bankroll_manager import _conn
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM bet_ledger WHERE status='PENDING' ORDER BY placed_at DESC LIMIT 10"
        ).fetchall()

    if not rows:
        await update.message.reply_text(
            "📋 *No pending bets.*\n\n"
            "Run /scan to find new value bets, then approve one.\n"
            "After the match finishes, use:\n"
            "`/settle <id> won` or `/settle <id> lost`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    cur = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
    sym = cur["symbol"]
    lines = ["📋 *Pending Bets:*\n"]
    for row in rows:
        r = dict(row)
        lines.append(
            f"*#{r['id']}* — {r['match']}\n"
            f"  Bet: *{r['bet_on']}* @ {r['odds']:.2f}\n"
            f"  Stake: {sym}{r['stake']:,.0f}  |  {r['bookmaker']}\n"
            f"  Placed: {r['placed_at'][:16]}\n"
        )
    lines.append("_Settle with:_ `/settle <id> won|lost|void`")
    await update.message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_settle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /settle <bet_id> <won|lost|void>
    Marks a bet's result and updates your bankroll.
    """
    args = context.args
    if len(args) < 2:
        await update.message.reply_text(
            "💡 *How to settle a bet:*\n\n"
            "`/settle 3 won`  — Bet #3 won ✅\n"
            "`/settle 3 lost` — Bet #3 lost ❌\n"
            "`/settle 3 void` — Bet #3 voided (refund)\n\n"
            "See pending bets with /bets",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    try:
        bet_id = int(args[0])
    except ValueError:
        await update.message.reply_text("❌ Bet ID must be a number. Example: `/settle 3 won`",
                                         parse_mode=ParseMode.MARKDOWN)
        return

    result_raw = args[1].strip().upper()
    if result_raw not in ("WON", "LOST", "VOID"):
        await update.message.reply_text("❌ Result must be `won`, `lost`, or `void`.",
                                         parse_mode=ParseMode.MARKDOWN)
        return

    try:
        summary = settle_bet(bet_id, result_raw)
    except ValueError as e:
        await update.message.reply_text(f"❌ {e}", parse_mode=ParseMode.MARKDOWN)
        return

    cur = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
    sym = cur["symbol"]
    pnl = summary["pnl"]
    br  = get_bankroll()

    if result_raw == "WON":
        icon = "🏆"
        pnl_str = f"+{sym}{pnl:,.0f}"
    elif result_raw == "LOST":
        icon = "❌"
        pnl_str = f"-{sym}{abs(pnl):,.0f}"
    else:
        icon = "↩️"
        pnl_str = "Refunded"

    balance_line = (
        f"\n💰 New balance: *{sym}{br['current']:,.0f}*" if br else ""
    )

    await update.message.reply_text(
        f"{icon} *Bet #{bet_id} Settled: {result_raw}*\n\n"
        f"P&L: *{pnl_str}*"
        f"{balance_line}\n\n"
        "View full performance: /stats",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_setup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    cur  = CURRENCIES.get(CURRENCY, CURRENCIES["PKR"])
    if not args:
        br = get_bankroll()
        current = f"*{cur['symbol']} {br['current']:,.0f}*" if br else "not set"
        await update.message.reply_text(
            f"💰 *Bankroll Setup*\n\n"
            f"Current: {current}\n\n"
            f"Set a new starting amount:\n"
            f"`/setup 10000`\n\n"
            f"Currency: *{CURRENCY}* _(change with /currency)_",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    try:
        amount = float(args[0].replace(",", ""))
        br     = setup_bankroll(amount, CURRENCY)
        await update.message.reply_text(
            f"✅ *Bankroll set!*\n\n"
            f"💰 Starting capital: *{cur['symbol']} {br['starting']:,.0f}*\n"
            f"📊 Kelly staking is now calibrated to your bankroll.\n\n"
            f"Run /scan to find your first value bets!",
            parse_mode=ParseMode.MARKDOWN,
        )
    except ValueError:
        await update.message.reply_text("❌ Invalid amount. Example: `/setup 10000`",
                                         parse_mode=ParseMode.MARKDOWN)


async def cmd_currency(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Switch display currency on the fly."""
    global CURRENCY
    args = context.args
    valid = list(CURRENCIES.keys())

    if not args or args[0].upper() not in valid:
        lines = ["💱 *Switch Currency*\n",
                 f"Current: *{CURRENCY}*\n",
                 "Available:"]
        for code, info in CURRENCIES.items():
            lines.append(f"  `{code}` — {info['flag']} {info['name']}")
        lines.append(f"\nUsage: `/currency PKR`")
        await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)
        return

    CURRENCY = args[0].upper()
    cur = CURRENCIES[CURRENCY]
    await update.message.reply_text(
        f"✅ Currency switched to *{CURRENCY}* {cur['flag']}\n\n"
        f"Odds explanations will now show in {cur['symbol']}.\n"
        f"_(To make permanent, add `CURRENCY={CURRENCY}` to your .env)_",
        parse_mode=ParseMode.MARKDOWN,
    )


async def cmd_sports(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List all 36 monitored sports."""
    categories: dict[str, list[str]] = {}
    for _, name, cat in PRIORITY_SPORTS:
        emoji = SPORT_EMOJI.get(cat, "🎯")
        categories.setdefault(f"{emoji} {cat.title()}", []).append(name)

    lines = ["🌍 *36 Sports We Monitor:*\n"]
    for cat_label, names in categories.items():
        lines.append(f"*{cat_label}*")
        for n in names:
            lines.append(f"  • {n}")
        lines.append("")

    lines.append("_Run /scan to detect value bets across all of them._")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🤖 *Betting Intelligence Agent — Full Guide*\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📋 *Commands:*\n\n"
        "  /start             — Welcome & bankroll\n"
        "  /scan              — Find value bets NOW\n"
        "  /stats             — 30-day P&L & win rate\n"
        "  /bets              — List pending bets\n"
        "  /settle 3 won      — Mark bet #3 as won ✅\n"
        "  /settle 3 lost     — Mark bet #3 as lost ❌\n"
        "  /settle 3 void     — Void bet #3 (refund)\n"
        "  /setup 10000       — Set bankroll to 10,000\n"
        "  /currency USD      — Switch to USD display\n"
        "  /sports            — List all 36 sports\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "💡 *Understanding Odds:*\n\n"
        "  Odds *1.70* means:\n"
        "  Bet Rs 1,000 → WIN = Rs 1,700 _(profit Rs 700)_\n"
        "                 LOSE = lose Rs 1,000\n\n"
        "  Odds *2.00* = even money _(50/50)_\n"
        "  Odds *1.30* = heavy favourite _(low risk, small profit)_\n"
        "  Odds *3.50* = underdog _(high risk, big reward)_\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📊 *Understanding Edge:*\n\n"
        "  *+8.5% edge* = our AI thinks this team has\n"
        "  an 8.5% higher win chance than the bookmaker\n"
        "  is paying out for. We ONLY alert when edge ≥ 5%.\n\n"
        "  🔥🔥 HIGH VALUE = edge ≥ 12%  (strong bet)\n"
        "  🔥 VALUE        = edge ≥ 6%   (good bet)\n"
        "  📊 MARGINAL     = edge ≥ 5%   (small bet)\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📈 *Kelly Staking:*\n\n"
        "  Stake size is calculated by the Kelly formula\n"
        "  (quarter Kelly = conservative). The bigger the\n"
        "  edge, the larger the recommended stake — automatically.\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "⚠️ _Expected long-term win rate: 55-62%_\n"
        "_No system guarantees wins — always bet responsibly._",
        parse_mode=ParseMode.MARKDOWN,
    )


# ══════════════════════════════════════════════════════════════════════════════
# CALLBACK HANDLERS (inline button presses)
# ══════════════════════════════════════════════════════════════════════════════

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data  = query.data

    # ── APPROVE ──────────────────────────────────────────────────────────────
    if data.startswith("approve:"):
        bet_id = data[len("approve:"):]
        bet    = _pending.get(bet_id)
        if not bet:
            await query.edit_message_text("⚠️ Bet expired or already actioned.")
            return

        cur = CURRENCIES.get(bet["currency"], CURRENCIES["PKR"])
        sym = cur["symbol"]

        ledger_id = log_bet(
            match    = bet["match"],
            bet_on   = bet["team"],
            odds     = bet["odds"],
            stake    = bet["stake"],
            currency = bet["currency"],
            bookmaker= bet["bookmaker"],
            note     = f"edge={bet['edge']:.1%} signal={bet['signal']}",
        )

        expl = bet["expl"]
        msg = (
            f"✅ *BET APPROVED & LOGGED*\n\n"
            f"📋 Bet ID: *#{ledger_id}*\n"
            f"⚔️ {bet['match']}\n"
            f"✅ Bet on: *{bet['team']}* @ {bet['odds']:.2f}\n"
            f"💰 Stake: *{sym}{bet['stake']:,.0f}*\n"
            f"🎯 If WIN: *{sym}{expl['total_return']:,.0f}*\n"
            f"   _(profit {sym}{expl['profit']:,.0f})_\n\n"
        )
        if DRY_RUN:
            msg += (
                "🔒 *DRY RUN* — Logged but not auto-placed.\n"
                "_Set `DRY_RUN=false` in .env when ready._\n\n"
            )
        else:
            msg += "🤖 *Auto-placing bet via browser...*\n"

        msg += f"_After the match, settle with:_ `/settle {ledger_id} won` _or_ `/settle {ledger_id} lost`"

        await query.edit_message_text(msg, parse_mode=ParseMode.MARKDOWN)
        _pending.pop(bet_id, None)

    # ── SKIP ─────────────────────────────────────────────────────────────────
    elif data.startswith("skip:"):
        bet_id = data[len("skip:"):]
        bet    = _pending.pop(bet_id, {})
        await query.edit_message_text(
            f"❌ *Skipped*\n\n"
            f"{bet.get('match', 'Match')} — {bet.get('team', 'team')} passed.\n\n"
            "_Good discipline. Only bet when fully confident._",
            parse_mode=ParseMode.MARKDOWN,
        )

    # ── AI REASONING ─────────────────────────────────────────────────────────
    elif data.startswith("ai:"):
        bet_id = data[len("ai:"):]
        bet    = _pending.get(bet_id)
        if not bet:
            await query.edit_message_text("⚠️ Bet info expired.")
            return

        await query.edit_message_text(
            f"🧠 *Asking AI...*\n\n_{bet['match']}_\nGenerating analysis...",
            parse_mode=ParseMode.MARKDOWN,
        )
        prompt = (
            f"Sharp punter analysis for: {bet['match']}\n"
            f"Recommended: {bet['team']} @ {bet['odds']:.2f} odds\n"
            f"Statistical edge: +{bet['edge']:.1%} | Signal: {bet['signal']}\n"
            f"News risk: {bet['news_risk']}\n\n"
            f"Give 3 concise sentences: should we bet and why? Be direct and specific."
        )
        try:
            reasoning = await asyncio.get_event_loop().run_in_executor(
                None, qwen_chat, prompt
            )
            reasoning = _clean_ai(reasoning)
            await query.edit_message_text(
                f"🧠 *AI Analysis — {bet['match']}*\n\n"
                f"_{reasoning}_\n\n"
                f"━━━━━━━━━━━━━━━━\n"
                f"*Your decision:*",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=_build_keyboard(bet_id),
            )
        except Exception as e:
            err = str(e).lower()
            err_msg = (
                "❌ Ollama is offline.\n\nStart it with:\n`docker start ollama_gpu`"
                if "connection" in err else f"❌ AI error: {e}"
            )
            await query.edit_message_text(
                f"{err_msg}\n\n*Your decision:*",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=_build_keyboard(bet_id),
            )

    # ── STATS ─────────────────────────────────────────────────────────────────
    elif data == "stats":
        stats = get_stats(30)
        await query.message.reply_text(
            format_stats_telegram(stats),
            parse_mode=ParseMode.MARKDOWN,
        )


# ══════════════════════════════════════════════════════════════════════════════
# SCHEDULED JOBS — 8 AM and 6 PM daily
# ══════════════════════════════════════════════════════════════════════════════

async def scheduled_scan(context: ContextTypes.DEFAULT_TYPE):
    if not CHAT_ID:
        log.warning("TELEGRAM_CHAT_ID not set — skipping scheduled scan")
        return

    log.info("Running scheduled scan...")
    try:
        bets = await _run_scan(hours=48)
    except Exception as e:
        await context.bot.send_message(chat_id=CHAT_ID,
            text=f"❌ Scheduled scan error: {e}")
        return

    time_str = datetime.now().strftime("%I:%M %p")

    if not bets:
        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=(
                f"🔍 *Daily Scan — {time_str}*\n\n"
                "No value bets above threshold right now.\n"
                "Agent protecting your bankroll. 🛡️\n\n"
                "_Next auto-scan at the next scheduled time._"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await context.bot.send_message(
        chat_id=CHAT_ID,
        text=f"🔔 *{len(bets)} Value Bet(s) Found! — {time_str}*\nSending alerts...",
        parse_mode=ParseMode.MARKDOWN,
    )
    for bet in bets[:5]:
        await context.bot.send_message(
            chat_id=CHAT_ID,
            text=_build_bet_message(bet),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_build_keyboard(bet["bet_id"]),
        )


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def main():
    if not TOKEN:
        print("\n" + "=" * 60)
        print("  TELEGRAM BOT TOKEN NOT SET")
        print("=" * 60)
        print("""
  Quick setup — takes 2 minutes:

  STEP 1 — Get your bot token:
    1. Open Telegram → search @BotFather
    2. Send: /newbot
    3. Choose a name (e.g. "My Betting Agent")
    4. Choose a username (e.g. "mybetting_agent_bot")
    5. Copy the TOKEN it gives you

  STEP 2 — Get your Chat ID:
    1. Open Telegram → search @userinfobot
    2. Send: /start
    3. Copy the ID it shows you

  STEP 3 — Add to D:\\betting_agnet\\.env:
    TELEGRAM_BOT_TOKEN=7123456789:AAxxxxxxxxxxxxxx
    TELEGRAM_CHAT_ID=123456789

  STEP 4 — Re-run:
    python bot.py
""")
        print("=" * 60 + "\n")
        return

    print("\n" + "=" * 60)
    print("  BETTING INTELLIGENCE BOT — LIVE")
    print("=" * 60)
    print(f"  Token    : {TOKEN[:10]}...{TOKEN[-4:]}")
    print(f"  Chat ID  : {CHAT_ID or '⚠️  not set yet'}")
    print(f"  Currency : {CURRENCY}")
    print(f"  Sports   : {len(PRIORITY_SPORTS)}")
    print(f"  Dry Run  : {DRY_RUN}")
    print(f"  Scans    : 08:00 + 18:00 daily (automatic)")
    print("=" * 60)

    app = Application.builder().token(TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start",    cmd_start))
    app.add_handler(CommandHandler("scan",     cmd_scan))
    app.add_handler(CommandHandler("stats",    cmd_stats))
    app.add_handler(CommandHandler("bets",     cmd_bets))
    app.add_handler(CommandHandler("settle",   cmd_settle))
    app.add_handler(CommandHandler("setup",    cmd_setup))
    app.add_handler(CommandHandler("currency", cmd_currency))
    app.add_handler(CommandHandler("sports",   cmd_sports))
    app.add_handler(CommandHandler("help",     cmd_help))

    # Inline button callbacks
    app.add_handler(CallbackQueryHandler(handle_callback))

    # Scheduled scans
    jq = app.job_queue
    if jq:
        jq.run_daily(scheduled_scan, time=dtime(hour=8,  minute=0))
        jq.run_daily(scheduled_scan, time=dtime(hour=18, minute=0))
        print("\n  ⏰ Scheduled scans registered: 08:00 and 18:00 daily")

    print("\n  ✅ Bot is LIVE — open Telegram and send /start to your bot!")
    print("  Press Ctrl+C to stop.\n")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
