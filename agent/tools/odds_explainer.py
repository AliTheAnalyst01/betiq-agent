"""
Odds Explainer — Converts raw decimal odds into plain-language money explanations.

Makes the product feel elite by answering the #1 user question:
"I see odds 1.70 — how much do I put in and how much do I get back?"

Supports multiple currencies with regional formatting.
"""

# ── Currency config ───────────────────────────────────────────────────────────
CURRENCIES = {
    "PKR": {"symbol": "Rs",   "name": "Pakistani Rupee",  "example_stake": 1000,  "flag": "🇵🇰"},
    "USD": {"symbol": "$",    "name": "US Dollar",         "example_stake": 100,   "flag": "🇺🇸"},
    "GBP": {"symbol": "£",    "name": "British Pound",     "example_stake": 50,    "flag": "🇬🇧"},
    "INR": {"symbol": "₹",    "name": "Indian Rupee",      "example_stake": 500,   "flag": "🇮🇳"},
    "AED": {"symbol": "AED",  "name": "UAE Dirham",        "example_stake": 200,   "flag": "🇦🇪"},
    "EUR": {"symbol": "€",    "name": "Euro",              "example_stake": 100,   "flag": "🇪🇺"},
    "BDT": {"symbol": "৳",   "name": "Bangladeshi Taka",  "example_stake": 2000,  "flag": "🇧🇩"},
}

# ── Risk labels by odds range ─────────────────────────────────────────────────
def odds_risk_label(odds: float) -> tuple[str, str]:
    """Return (label, emoji) based on how risky the odds are."""
    if odds < 1.30:
        return "HEAVY FAVORITE",   "🟢🟢"   # Very likely to win, tiny profit
    elif odds < 1.60:
        return "STRONG FAVORITE",  "🟢"
    elif odds < 2.00:
        return "SLIGHT FAVORITE",  "🟡"
    elif odds < 2.50:
        return "EVEN MATCH",       "🟡🟡"
    elif odds < 4.00:
        return "UNDERDOG",         "🟠"
    elif odds < 8.00:
        return "BIG UNDERDOG",     "🔴"
    else:
        return "LONG SHOT",        "🔴🔴"


def fmt_money(amount: float, currency: str) -> str:
    """Format money with thousands separator and currency symbol."""
    cfg = CURRENCIES.get(currency, CURRENCIES["USD"])
    sym = cfg["symbol"]
    if amount >= 1_000_000:
        return f"{sym} {amount/1_000_000:.1f}M"
    elif amount >= 1_000:
        formatted = f"{amount:,.0f}"
        return f"{sym} {formatted}"
    else:
        return f"{sym} {amount:.2f}"


def explain_odds(
    odds: float,
    team: str,
    opponent: str,
    stake: float | None = None,
    currency: str = "PKR",
    edge_pct: float | None = None,
    signal: str | None = None,
) -> dict:
    """
    Full odds explanation for a single bet.

    Returns a dict with:
      - plain_text  : simple 1-liner for non-technical users
      - detail      : full breakdown with profit/loss table
      - telegram_md : Telegram-formatted markdown message
      - quick_summary: 1 sentence for WhatsApp
    """
    cfg   = CURRENCIES.get(currency, CURRENCIES["USD"])
    sym   = cfg["symbol"]
    flag  = cfg["flag"]
    stake = stake or cfg["example_stake"]

    profit    = round((odds - 1) * stake, 2)
    total_ret = round(odds * stake, 2)
    win_pct   = round((1 / odds) * 100, 1)   # market implied probability
    loss      = stake

    risk_label, risk_emoji = odds_risk_label(odds)

    # ── Plain text (for terminal output) ──────────────────────────────────────
    plain = (
        f"Odds {odds:.2f} → Bet {fmt_money(stake, currency)}: "
        f"WIN = {fmt_money(total_ret, currency)} back "
        f"(profit {fmt_money(profit, currency)}) | "
        f"LOSE = lose {fmt_money(loss, currency)}"
    )

    # ── Detailed breakdown ────────────────────────────────────────────────────
    detail_lines = [
        f"📌 {team} vs {opponent}",
        f"",
        f"  Odds:         {odds:.2f}  ({risk_label} {risk_emoji})",
        f"  Win chance:   ~{win_pct}% (market estimate)",
        f"",
        f"  💰 If you bet {fmt_money(stake, currency)}:",
        f"     ✅ WIN  → You get back {fmt_money(total_ret, currency)}",
        f"              (your {fmt_money(stake, currency)} + profit {fmt_money(profit, currency)})",
        f"     ❌ LOSE → You lose {fmt_money(stake, currency)}",
        f"",
        f"  Profit/Loss ratio:  +{fmt_money(profit, currency)} vs -{fmt_money(loss, currency)}",
    ]
    if edge_pct:
        detail_lines.append(f"  Our edge above market: +{edge_pct:.1%} ← WHY WE BET THIS")
    if signal:
        detail_lines.append(f"  Signal type: {signal.upper()}")

    detail = "\n".join(detail_lines)

    # ── Telegram markdown ─────────────────────────────────────────────────────
    edge_str = f"+{edge_pct:.1%} edge" if edge_pct else ""
    signal_str = f"⚡ Signal: `{signal.upper()}`" if signal else ""

    tg_lines = [
        f"🎯 *{team}* vs {opponent}",
        f"",
        f"📊 *Odds: {odds:.2f}* — {risk_label} {risk_emoji}",
        f"",
        f"💸 *What does this mean for your money?*",
        f"",
        f"Bet {flag} *{fmt_money(stake, currency)}*",
        f"✅ WIN  → Get back *{fmt_money(total_ret, currency)}*  _(profit {fmt_money(profit, currency)})_",
        f"❌ LOSE → Lose *{fmt_money(stake, currency)}*",
        f"",
        f"📈 Market thinks {team} wins: *~{win_pct}%*",
    ]
    if edge_pct:
        tg_lines.append(f"🔥 Our AI edge: *{edge_str}* above market")
    if signal:
        tg_lines.append(signal_str)

    telegram_md = "\n".join(tg_lines)

    # ── Quick WhatsApp summary ────────────────────────────────────────────────
    quick = (
        f"*{team}* @ {odds} odds — bet {fmt_money(stake, currency)}, "
        f"win {fmt_money(profit, currency)} profit. "
        f"Market gives ~{win_pct}% chance."
    )

    return {
        "plain_text":    plain,
        "detail":        detail,
        "telegram_md":   telegram_md,
        "quick_summary": quick,
        "stake":         stake,
        "profit":        profit,
        "total_return":  total_ret,
        "win_chance_pct": win_pct,
        "risk_label":    risk_label,
        "currency":      currency,
        "symbol":        sym,
    }


def explain_multiple(bets: list[dict], currency: str = "PKR") -> str:
    """
    Format a summary table of multiple bets for terminal display.
    Each bet dict: {team, opponent, odds, stake, edge, signal}
    """
    cfg = CURRENCIES.get(currency, CURRENCIES["USD"])
    sym = cfg["symbol"]
    flag = cfg["flag"]

    lines = [
        f"\n  {flag} HOW MUCH TO BET & WHAT YOU WIN ({currency})",
        f"  {'─'*72}",
        f"  {'Match':<32} {'Odds':>5}  {'Bet':>10}  {'If Win':>12}  {'Profit':>10}  {'Risk'}",
        f"  {'─'*72}",
    ]

    for b in bets:
        odds    = b.get("odds", 2.0)
        stake   = b.get("stake", cfg["example_stake"])
        profit  = round((odds - 1) * stake, 0)
        total   = round(odds * stake, 0)
        match   = f"{b.get('team','?')} vs {b.get('opponent','?')}"[:31]
        rl, rem = odds_risk_label(odds)
        short_rl = rl.replace("HEAVY FAVORITE","⬆ FAV").replace("STRONG FAVORITE","⬆ FAV")
        short_rl = short_rl.replace("SLIGHT FAVORITE","FAV").replace("EVEN MATCH","EVEN")
        short_rl = short_rl.replace("UNDERDOG","⬇ DOG").replace("BIG UNDERDOG","⬇⬇ DOG")
        short_rl = short_rl.replace("LONG SHOT","💀 SHOT")

        lines.append(
            f"  {match:<32} {odds:>5.2f}  "
            f"{sym}{stake:>8,.0f}  "
            f"{sym}{total:>10,.0f}  "
            f"{sym}{profit:>8,.0f}  "
            f"{rem} {short_rl}"
        )

    lines.append(f"  {'─'*72}")
    lines.append(f"  * Profit = what you EARN on top of your stake if you win")
    lines.append(f"  * If Win = total cash returned to you (stake + profit)")
    return "\n".join(lines)


# ── Standalone test ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    result = explain_odds(
        odds=1.70,
        team="Punjab Kings",
        opponent="Lucknow Super Giants",
        stake=1000,
        currency="PKR",
        edge_pct=0.065,
        signal="moderate"
    )
    print("\n── PLAIN TEXT ──")
    print(result["plain_text"])
    print("\n── DETAILED BREAKDOWN ──")
    print(result["detail"])
    print("\n── TELEGRAM MESSAGE ──")
    print(result["telegram_md"])

    bets = [
        {"team": "Punjab Kings",     "opponent": "Lucknow",  "odds": 1.70, "stake": 1000, "edge": 0.065, "signal": "moderate"},
        {"team": "Quetta Gladiators","opponent": "Peshawar", "odds": 2.05, "stake": 670,  "edge": 0.137, "signal": "sharp"},
        {"team": "Namibia",          "opponent": "Scotland", "odds": 3.40, "stake": 251,  "edge": 0.071, "signal": "sharp"},
    ]
    print(explain_multiple(bets, currency="PKR"))
