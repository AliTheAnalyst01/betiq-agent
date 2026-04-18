"""
Bankroll Manager — Tracks the user's betting capital, ROI, streaks, and profit/loss.

Stores everything in SQLite. Provides:
  - Starting bankroll + current balance
  - Total profit/loss
  - Win rate + streak tracking
  - Per-currency support
  - Session summaries for Telegram/dashboard
"""

import sys
import sqlite3
from pathlib import Path
from datetime import datetime, timezone, timedelta
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg

DB_PATH = Path(_cfg["memory"]["blacklist_db"]).parent / "bankroll.db"


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def _init_db():
    with _conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS bankroll (
            id          INTEGER PRIMARY KEY,
            currency    TEXT DEFAULT 'PKR',
            starting    REAL NOT NULL,
            current     REAL NOT NULL,
            updated_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS bet_ledger (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            placed_at   TEXT DEFAULT (datetime('now')),
            match       TEXT NOT NULL,
            bet_on      TEXT NOT NULL,
            odds        REAL NOT NULL,
            stake       REAL NOT NULL,
            currency    TEXT DEFAULT 'PKR',
            status      TEXT DEFAULT 'PENDING',   -- PENDING / WON / LOST / VOID
            pnl         REAL DEFAULT 0,            -- profit or loss amount
            bookmaker   TEXT DEFAULT '',
            note        TEXT DEFAULT ''
        );
        """)
_init_db()


# ── Bankroll CRUD ──────────────────────────────────────────────────────────────

def setup_bankroll(starting_amount: float, currency: str = "PKR") -> dict:
    """First-time setup or reset of bankroll."""
    with _conn() as conn:
        conn.execute("DELETE FROM bankroll")
        conn.execute(
            "INSERT INTO bankroll (starting, current, currency) VALUES (?,?,?)",
            (starting_amount, starting_amount, currency)
        )
    logger.info(f"Bankroll set: {currency} {starting_amount:,.0f}")
    return get_bankroll()


def get_bankroll() -> dict | None:
    """Return current bankroll state."""
    with _conn() as conn:
        row = conn.execute("SELECT * FROM bankroll ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        return dict(row)


def update_balance(new_balance: float):
    """Update current balance after wins/losses."""
    with _conn() as conn:
        conn.execute(
            "UPDATE bankroll SET current=?, updated_at=datetime('now') WHERE id=(SELECT MAX(id) FROM bankroll)",
            (new_balance,)
        )


# ── Bet Ledger ────────────────────────────────────────────────────────────────

def log_bet(match: str, bet_on: str, odds: float, stake: float,
            currency: str = "PKR", bookmaker: str = "", note: str = "") -> int:
    """Log a new bet as PENDING. Returns the bet ID."""
    with _conn() as conn:
        cur = conn.execute(
            """INSERT INTO bet_ledger (match, bet_on, odds, stake, currency, bookmaker, note)
               VALUES (?,?,?,?,?,?,?)""",
            (match, bet_on, odds, stake, currency, bookmaker, note)
        )
        bet_id = cur.lastrowid

    # Deduct stake from balance
    br = get_bankroll()
    if br:
        update_balance(br["current"] - stake)

    logger.info(f"Bet logged #{bet_id}: {bet_on} @ {odds} stake={currency} {stake:,.0f}")
    return bet_id


def settle_bet(bet_id: int, result: str) -> dict:
    """
    Settle a bet as WON or LOST.
    result: 'WON' | 'LOST' | 'VOID'
    Returns summary dict with pnl.
    """
    with _conn() as conn:
        bet = conn.execute("SELECT * FROM bet_ledger WHERE id=?", (bet_id,)).fetchone()
        if not bet:
            raise ValueError(f"Bet #{bet_id} not found")

        if result == "WON":
            pnl = round((bet["odds"] - 1) * bet["stake"], 2)
            # Return stake + profit to balance
            br = get_bankroll()
            if br:
                update_balance(br["current"] + bet["stake"] + pnl)
        elif result == "LOST":
            pnl = -bet["stake"]
            # Balance already deducted at log_bet time
        else:  # VOID / refund
            pnl = 0
            br = get_bankroll()
            if br:
                update_balance(br["current"] + bet["stake"])  # refund stake

        conn.execute(
            "UPDATE bet_ledger SET status=?, pnl=? WHERE id=?",
            (result, pnl, bet_id)
        )

    logger.info(f"Bet #{bet_id} settled: {result}, P&L = {pnl:+,.2f}")
    return {"bet_id": bet_id, "result": result, "pnl": pnl}


# ── Statistics ─────────────────────────────────────────────────────────────────

def get_stats(days: int = 30) -> dict:
    """
    Return full performance stats for the last N days.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM bet_ledger WHERE placed_at >= ? ORDER BY placed_at DESC",
            (cutoff,)
        ).fetchall()

    bets    = [dict(r) for r in rows]
    settled = [b for b in bets if b["status"] in ("WON", "LOST")]
    won     = [b for b in settled if b["status"] == "WON"]
    lost    = [b for b in settled if b["status"] == "LOST"]
    pending = [b for b in bets if b["status"] == "PENDING"]

    total_staked = sum(b["stake"] for b in settled)
    total_pnl    = sum(b["pnl"]   for b in settled)
    win_rate     = len(won) / len(settled) * 100 if settled else 0
    roi          = total_pnl / total_staked * 100 if total_staked > 0 else 0

    # Streak
    streak_type, streak_count = _current_streak(settled)

    br = get_bankroll()

    return {
        "period_days":    days,
        "total_bets":     len(bets),
        "settled":        len(settled),
        "won":            len(won),
        "lost":           len(lost),
        "pending":        len(pending),
        "win_rate":       round(win_rate, 1),
        "total_staked":   round(total_staked, 2),
        "total_pnl":      round(total_pnl, 2),
        "roi":            round(roi, 2),
        "streak_type":    streak_type,
        "streak_count":   streak_count,
        "bankroll_start": br["starting"]  if br else 0,
        "bankroll_now":   br["current"]   if br else 0,
        "currency":       br["currency"]  if br else "PKR",
        "recent_bets":    bets[:5],
    }


def _current_streak(settled: list) -> tuple[str, int]:
    """Return ('WIN'/'LOSS', count) of current streak."""
    if not settled:
        return "NONE", 0
    # Bets already ordered newest-first
    streak_type  = settled[0]["status"]
    streak_count = 0
    for b in settled:
        if b["status"] == streak_type:
            streak_count += 1
        else:
            break
    return streak_type, streak_count


# ── Formatted Reports ─────────────────────────────────────────────────────────

def format_stats_terminal(stats: dict) -> str:
    """Pretty-print stats for terminal."""
    G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"
    B = "\033[1m";  X = "\033[0m";  C = "\033[96m"
    cur = stats["currency"]

    pnl_color = G if stats["total_pnl"] >= 0 else R
    wr_color  = G if stats["win_rate"] >= 55 else (Y if stats["win_rate"] >= 45 else R)
    streak_color = G if stats["streak_type"] == "WON" else (R if stats["streak_type"] == "LOST" else Y)

    start = stats["bankroll_start"]
    now   = stats["bankroll_now"]
    pnl   = stats["total_pnl"]

    return f"""
  {B}{C}YOUR BANKROLL & PERFORMANCE  (last {stats["period_days"]} days){X}
  {"─"*58}
  {B}Bankroll:{X}
    Starting capital : {cur} {start:>12,.0f}
    Current balance  : {cur} {now:>12,.0f}
    Total P&L        : {pnl_color}{cur} {pnl:>+12,.0f}{X}

  {B}Bet Statistics:{X}
    Total bets       : {stats["total_bets"]:>5}   (settled: {stats["settled"]}, pending: {stats["pending"]})
    Won / Lost       : {G}{stats["won"]}{X} / {R}{stats["lost"]}{X}
    Win Rate         : {wr_color}{stats["win_rate"]:.1f}%{X}  (target: 55%+)
    ROI              : {pnl_color}{stats["roi"]:+.1f}%{X}
    Total staked     : {cur} {stats["total_staked"]:>12,.0f}

  {B}Current Streak  :{X}  {streak_color}{stats["streak_count"]}x {stats["streak_type"]}{X}
  {"─"*58}"""


def format_stats_telegram(stats: dict) -> str:
    """Telegram markdown stats summary."""
    cur   = stats["currency"]
    pnl   = stats["total_pnl"]
    emoji = "📈" if pnl >= 0 else "📉"
    pnl_str = f"+{pnl:,.0f}" if pnl >= 0 else f"{pnl:,.0f}"
    streak_emoji = "🔥" if stats["streak_type"] == "WON" else ("❄️" if stats["streak_type"] == "LOST" else "–")

    return (
        f"📊 *Your 30-Day Performance*\n\n"
        f"💰 Balance: *{cur} {stats['bankroll_now']:,.0f}*\n"
        f"{emoji} P&L: *{cur} {pnl_str}*\n\n"
        f"✅ Won: *{stats['won']}*  ❌ Lost: *{stats['lost']}*\n"
        f"🎯 Win Rate: *{stats['win_rate']:.1f}%*\n"
        f"📈 ROI: *{stats['roi']:+.1f}%*\n"
        f"{streak_emoji} Streak: *{stats['streak_count']}x {stats['streak_type']}*"
    )
