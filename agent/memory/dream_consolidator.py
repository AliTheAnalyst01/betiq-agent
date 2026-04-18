"""
Dream Consolidator — Nightly memory pruning & compression.
Runs at 3 AM (configurable). Keeps blacklist sharp, writes summary to MASTER_MEMORY.md.

Inspired by "Dream Memory" pattern:
  - Merge duplicate blacklist entries
  - Prune entries with 0 occurrences in last 30 days
  - Write human-readable summary
  - Compact old session JSON files
"""
import json
import os
import sqlite3
from datetime import datetime, date, timedelta
from pathlib import Path
from loguru import logger
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config_loader import CFG as _cfg

DB_PATH = _cfg["memory"]["blacklist_db"]
MASTER_MEMORY = _cfg["memory"]["master_memory"]
SESSION_DIR = _cfg["memory"]["session_dir"]


def run_consolidation():
    """Entry point — call this nightly."""
    logger.info("=== Dream Consolidation START ===")
    _merge_duplicate_blacklist_entries()
    _prune_stale_blacklist(days=30)
    _write_master_memory()
    _compact_sessions(keep_days=14)
    logger.info("=== Dream Consolidation DONE ===")


def _merge_duplicate_blacklist_entries():
    """Merge entries with identical game_type + bet_type but slightly different conditions."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM blacklist ORDER BY game_type, bet_type").fetchall()

    merged = 0
    seen = {}
    for row in rows:
        key = f"{row['game_type']}::{row['bet_type']}"
        if key in seen:
            # Merge: add occurrences to the first seen entry, delete this one
            conn.execute(
                "UPDATE blacklist SET occurrences=occurrences+? WHERE id=?",
                (row["occurrences"], seen[key])
            )
            conn.execute("DELETE FROM blacklist WHERE id=?", (row["id"],))
            merged += 1
        else:
            seen[key] = row["id"]

    conn.commit()
    conn.close()
    logger.info(f"Merged {merged} duplicate blacklist entries")


def _prune_stale_blacklist(days: int = 30):
    """Remove blacklist entries not seen in `days` days."""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.execute(
        """DELETE FROM blacklist
           WHERE (last_seen IS NULL AND blacklisted_at < ?)
              OR (last_seen IS NOT NULL AND last_seen < ?)""",
        (cutoff, cutoff)
    )
    pruned = cursor.rowcount
    conn.commit()
    conn.close()
    logger.info(f"Pruned {pruned} stale blacklist entries (older than {days} days)")


def _write_master_memory():
    """Write human-readable summary of current blacklist + stats to MASTER_MEMORY.md."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    blacklist = conn.execute(
        "SELECT * FROM blacklist ORDER BY occurrences DESC"
    ).fetchall()

    stats = conn.execute(
        """SELECT SUM(total_bets) as bets, SUM(wins) as wins,
                  SUM(losses) as losses, SUM(net_pnl) as pnl
           FROM session_stats WHERE stat_date >= date('now', '-30 days')"""
    ).fetchone()
    conn.close()

    lines = [
        f"# MASTER MEMORY — Updated {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## 30-Day Performance",
        f"- Total bets: {stats['bets'] or 0}",
        f"- Wins: {stats['wins'] or 0}",
        f"- Losses: {stats['losses'] or 0}",
        f"- Net PnL: {stats['pnl'] or 0:.2f}",
        "",
        "## Active Blacklist Patterns",
        f"Total entries: {len(blacklist)}",
        "",
    ]

    for row in blacklist:
        lines.append(f"### [{row['game_type']}] {row['bet_type']}")
        lines.append(f"- Occurrences: {row['occurrences']}")
        lines.append(f"- Reason: {row['reason']}")
        lines.append(f"- First seen: {row['blacklisted_at']}")
        lines.append(f"- Last seen: {row['last_seen'] or 'N/A'}")
        try:
            cond = json.loads(row["conditions"])
            lines.append(f"- Conditions: {json.dumps(cond, indent=2)}")
        except Exception:
            lines.append(f"- Conditions: {row['conditions']}")
        lines.append("")

    Path(MASTER_MEMORY).parent.mkdir(parents=True, exist_ok=True)
    Path(MASTER_MEMORY).write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"MASTER_MEMORY written ({len(blacklist)} blacklist entries)")


def _compact_sessions(keep_days: int = 14):
    """Delete session JSON files older than keep_days."""
    session_path = Path(SESSION_DIR)
    if not session_path.exists():
        return

    cutoff = datetime.utcnow() - timedelta(days=keep_days)
    removed = 0
    for f in session_path.glob("*.json"):
        if datetime.fromtimestamp(f.stat().st_mtime) < cutoff:
            f.unlink()
            removed += 1
    logger.info(f"Compacted {removed} old session files")
