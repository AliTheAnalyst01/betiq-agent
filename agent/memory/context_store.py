"""
Context Store — SQLite-backed persistent memory.
Three tables:
  1. blacklist     — loss patterns to avoid
  2. bet_history   — every decision the agent made
  3. session_stats — daily aggregates for loss limit tracking
"""
import sqlite3
import json
import os
from datetime import date, datetime
from pathlib import Path
from loguru import logger
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg

DB_PATH = _cfg["memory"]["blacklist_db"]
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist."""
    with _get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS blacklist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_type TEXT NOT NULL,
                bet_type TEXT NOT NULL,
                conditions TEXT NOT NULL,   -- JSON blob
                reason TEXT NOT NULL,
                occurrences INTEGER DEFAULT 1,
                blacklisted_at TEXT NOT NULL,
                last_seen TEXT
            );

            CREATE TABLE IF NOT EXISTS bet_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                game TEXT NOT NULL,
                bet_type TEXT NOT NULL,
                odds REAL NOT NULL,
                stake REAL NOT NULL,
                confidence INTEGER NOT NULL,
                decision TEXT NOT NULL,     -- BET | SKIP | BLOCKED
                dry_run INTEGER NOT NULL,   -- 1 = dry run, 0 = real
                outcome TEXT,              -- WIN | LOSS | PENDING
                profit_loss REAL,
                pattern_hash TEXT           -- for blacklist matching
            );

            CREATE TABLE IF NOT EXISTS session_stats (
                stat_date TEXT PRIMARY KEY,
                total_bets INTEGER DEFAULT 0,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0,
                total_staked REAL DEFAULT 0,
                net_pnl REAL DEFAULT 0
            );
        """)
    logger.info(f"DB initialized at {DB_PATH}")


# ── Blacklist operations ──────────────────────────────────────────────────────

def add_to_blacklist(game_type: str, bet_type: str, conditions: dict, reason: str):
    """Add or increment a loss pattern in blacklist."""
    cond_json = json.dumps(conditions, sort_keys=True)
    today = date.today().isoformat()

    with _get_conn() as conn:
        existing = conn.execute(
            "SELECT id, occurrences FROM blacklist WHERE game_type=? AND bet_type=? AND conditions=?",
            (game_type, bet_type, cond_json)
        ).fetchone()

        if existing:
            conn.execute(
                "UPDATE blacklist SET occurrences=?, last_seen=? WHERE id=?",
                (existing["occurrences"] + 1, today, existing["id"])
            )
            logger.info(f"Blacklist updated: {bet_type} occurrences={existing['occurrences']+1}")
        else:
            conn.execute(
                """INSERT INTO blacklist (game_type, bet_type, conditions, reason, blacklisted_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (game_type, bet_type, cond_json, reason, today)
            )
            logger.warning(f"New blacklist entry: {game_type}/{bet_type}")


def get_blacklist() -> list[dict]:
    """Return all blacklisted patterns."""
    with _get_conn() as conn:
        rows = conn.execute("SELECT * FROM blacklist ORDER BY occurrences DESC").fetchall()
    return [dict(r) for r in rows]


def check_pattern_blacklisted(game_type: str, bet_type: str) -> list[dict]:
    """
    Return matching blacklist entries for a given game+bet type.
    Caller must do semantic similarity check on conditions.
    """
    with _get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM blacklist WHERE game_type=? AND bet_type=?",
            (game_type, bet_type)
        ).fetchall()
    return [dict(r) for r in rows]


# ── Bet History ───────────────────────────────────────────────────────────────

def log_decision(game: str, bet_type: str, odds: float, stake: float,
                 confidence: int, decision: str, dry_run: bool,
                 pattern_hash: str = "") -> int:
    """Record an agent decision. Returns the row id."""
    with _get_conn() as conn:
        cursor = conn.execute(
            """INSERT INTO bet_history
               (timestamp, game, bet_type, odds, stake, confidence, decision, dry_run, outcome, pattern_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)""",
            (datetime.utcnow().isoformat(), game, bet_type, odds, stake,
             confidence, decision, int(dry_run), pattern_hash)
        )
        return cursor.lastrowid


def update_outcome(bet_id: int, outcome: str, profit_loss: float):
    """Called by result_monitor when WIN/LOSS is confirmed."""
    with _get_conn() as conn:
        conn.execute(
            "UPDATE bet_history SET outcome=?, profit_loss=? WHERE id=?",
            (outcome, profit_loss, bet_id)
        )
    _update_daily_stats(outcome, profit_loss)
    logger.info(f"Bet #{bet_id} outcome: {outcome} PnL: {profit_loss}")


def _update_daily_stats(outcome: str, pnl: float):
    today = date.today().isoformat()
    with _get_conn() as conn:
        conn.execute(
            """INSERT INTO session_stats (stat_date, total_bets) VALUES (?, 1)
               ON CONFLICT(stat_date) DO UPDATE SET total_bets=total_bets+1""",
            (today,)
        )
        if outcome == "WIN":
            conn.execute(
                "UPDATE session_stats SET wins=wins+1, net_pnl=net_pnl+? WHERE stat_date=?",
                (pnl, today)
            )
        elif outcome == "LOSS":
            conn.execute(
                "UPDATE session_stats SET losses=losses+1, net_pnl=net_pnl+? WHERE stat_date=?",
                (pnl, today)
            )


def get_daily_loss(target_date: str | None = None) -> float:
    """Return net PnL for today (negative = loss)."""
    d = target_date or date.today().isoformat()
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT net_pnl FROM session_stats WHERE stat_date=?", (d,)
        ).fetchone()
    return row["net_pnl"] if row else 0.0


def get_daily_bet_count(target_date: str | None = None) -> int:
    d = target_date or date.today().isoformat()
    with _get_conn() as conn:
        row = conn.execute(
            "SELECT total_bets FROM session_stats WHERE stat_date=?", (d,)
        ).fetchone()
    return row["total_bets"] if row else 0


# Auto-init on import
init_db()
