# 🤖 BetIQ — AI-Powered Sports Betting Intelligence Agent

<div align="center">

![Python](https://img.shields.io/badge/Python-3.12-blue?style=for-the-badge&logo=python)
![AI](https://img.shields.io/badge/AI-Qwen3:14b-purple?style=for-the-badge&logo=ollama)
![Odds API](https://img.shields.io/badge/The_Odds_API-v4-green?style=for-the-badge)
![Telegram](https://img.shields.io/badge/Telegram-Bot-blue?style=for-the-badge&logo=telegram)
![Sports](https://img.shields.io/badge/Sports-36_Leagues-orange?style=for-the-badge)
![Bookmakers](https://img.shields.io/badge/Bookmakers-40+-red?style=for-the-badge)

**Real-time value bet detection across 36 sports · 40+ bookmakers · Telegram alerts · AI reasoning · Multi-currency**

[Features](#-features) · [Architecture](#-architecture) · [Quick Start](#-quick-start) · [Sports Coverage](#-sports-coverage) · [Telegram Bot](#-telegram-bot) · [API Usage](#-api-usage)

</div>

---

## 📌 What Is BetIQ?

BetIQ is a **local-first, AI-driven sports betting intelligence platform** that:

1. **Fetches live odds** from 40+ bookmakers via [The Odds API v4](https://the-odds-api.com)
2. **Detects value bets** by comparing soft bookmaker odds against Betfair's sharp market
3. **Scans team intelligence** — injuries, suspensions, lineups, form, H2H, venue, coach news
4. **Reasons with local AI** (Qwen3:14b on GPU) for chain-of-thought analysis
5. **Alerts via Telegram** with plain-money breakdowns: *"Bet Rs 1,000 → WIN Rs 1,700"*
6. **Tracks your bankroll** with Kelly staking, P&L, win rate, ROI

> **No cloud. No subscriptions. Runs entirely on your machine.**

---

## ✨ Features

### 🎯 Value Bet Detection
- Compares every bookmaker's odds against **Betfair** (sharpest, most efficient market)
- Only alerts when statistical edge **≥ 5%** above implied probability
- **Quarter Kelly Criterion** for mathematically optimal stake sizing
- Edge classification: `🔥🔥 HIGH VALUE (≥12%)` · `🔥 VALUE (≥6%)` · `📊 MARGINAL (≥5%)`

### 🧠 Deep Team Intelligence (8 Categories per Team)
| Category | What It Finds |
|---|---|
| 🤕 **Injuries** | Player ruled out, doubtful, fitness tests |
| 🚫 **Suspensions** | Red cards, bans, cup-tied, accumulated yellows |
| 📋 **Lineup** | Confirmed XI, rotation, debuts, recalled players |
| 📈 **Form** | Last 5 results, winning/losing streaks, momentum |
| ⭐ **Key Players** | Star performers, top scorers, impact players |
| 🏟️ **Venue** | Home/away records, ground advantage, pitch conditions |
| ⚔️ **Head-to-Head** | Historical record, rivalry, dominance |
| 🧑‍💼 **Coach News** | Tactical changes, press conference quotes, strategy |

### 💰 Plain-Money Explanations (Multi-Currency)
```
Odds 1.70  →  Bet Rs 1,000  →  WIN: Rs 1,700 back (profit Rs 700)
                               LOSE: Rs 1,000
Market win chance: ~59%  |  Our AI estimate: ~66%  (+6.5% edge)
```
Supports: 🇵🇰 PKR · 🇺🇸 USD · 🇬🇧 GBP · 🇮🇳 INR · 🇦🇪 AED · 🇪🇺 EUR · 🇧🇩 BDT

### 📱 Telegram Bot
Real-time alerts with one-tap approval:
```
🎯 VALUE BET DETECTED
━━━━━━━━━━━━━━━━━━━━━━
🏆 Premier League
⚔️ Chelsea  vs  Manchester United
📅 18 Apr  12:00 AM PKT

✅ BET ON: Chelsea @ 2.18 (Betfair)
🔥 VALUE: +7.3% above market  ⚡ SHARP MONEY

💡 WHAT THIS MEANS IN MONEY:
  Bet 🇵🇰 Rs 1,250
  ✅ WIN  → Get back Rs 2,725
  ❌ LOSE → Lose Rs 1,250

[✅ APPROVE] [❌ SKIP] [🧠 Ask AI Why] [📊 My Stats]
```

### 📊 Bankroll Manager
- SQLite-backed P&L ledger
- Win rate, ROI, streak tracking
- `/settle 3 won` → auto-updates balance
- Kelly stake calibrated to your actual bankroll

---

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        BetIQ Agent                          │
├──────────────────┬──────────────────┬───────────────────────┤
│  DATA LAYER      │  INTELLIGENCE    │  OUTPUT LAYER         │
│                  │  LAYER           │                       │
│ The Odds API v4  │ Value Detector   │ Terminal Report       │
│  ├─ 36 sports    │  ├─ Betfair edge │ Telegram Bot          │
│  ├─ 40+ books    │  ├─ Kelly stake  │  ├─ Inline buttons    │
│  └─ Live h2h     │  └─ Edge filter  │  ├─ Money breakdown   │
│                  │                  │  └─ PKR/USD/GBP       │
│ Google News RSS  │ News Intelligence│                       │
│  ├─ 8 queries/   │  ├─ Injury scan  │ Bankroll Manager      │
│    team          │  ├─ Lineup news  │  ├─ SQLite ledger     │
│  └─ Sport RSS    │  ├─ Form tracker │  ├─ P&L tracking      │
│                  │  ├─ H2H history  │  └─ Kelly calibration │
│ Local Qwen3:14b  │  └─ Venue intel  │                       │
│  └─ GPU (Ollama) │                  │ run.bat launcher      │
└──────────────────┴──────────────────┴───────────────────────┘
```

---

## 🚀 Quick Start

### Prerequisites
- Python 3.12+
- [The Odds API key](https://the-odds-api.com) (free tier: 500 requests/month)
- Docker (optional — for Ollama/Qwen3 AI reasoning)
- Telegram Bot token (optional — for mobile alerts)

### 1. Clone & Install
```bash
git clone https://github.com/AliTheAnalyst01/betiq-agent.git
cd betiq-agent

python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux/Mac

pip install -r agent/requirements.txt
```

### 2. Configure
```bash
copy .env.example .env
```
Edit `.env`:
```env
ODDS_API_KEY=your_key_here          # from the-odds-api.com
CURRENCY=PKR                         # PKR | USD | GBP | INR | AED | EUR
BANKROLL=10000                       # your starting capital
DRY_RUN=true                         # true = paper trading, false = live
TELEGRAM_BOT_TOKEN=                  # from @BotFather (optional)
TELEGRAM_CHAT_ID=                    # from @userinfobot (optional)
```

### 3. Run

#### Option A — Interactive Menu (Recommended)
```bash
run.bat
```
Choose:
```
[1] Full Daily Report   — odds + deep news + AI reasoning
[2] Quick Value Scan    — odds only, fastest (36 sports)
[3] Telegram Bot        — live alerts to your phone
[4] Run Tests           — verify everything works
```

#### Option B — Direct Commands
```bash
# Today's matches only (deep intelligence)
python todays_predictions.py

# Full 36-sport value scan
python analyze_live.py

# Telegram bot
python bot.py

# Pipeline test (see every stage)
python test_pipeline.py
```

---

## 📺 How The Odds API Is Used

BetIQ makes the following API calls on every scan:

| Endpoint | Purpose | Frequency |
|---|---|---|
| `GET /v4/sports/` | Discover all active sports (87 live) | Once per run |
| `GET /v4/sports/{key}/odds/` | Fetch h2h odds for all bookmakers | Per sport per scan |

**Key API parameters used:**
```python
params = {
    "apiKey":     YOUR_KEY,
    "regions":    "uk",          # Betfair, Matchbook, Smarkets, Ladbrokes...
    "markets":    "h2h",         # Head-to-head match winner odds
    "oddsFormat": "decimal",     # European decimal format
}
```

**Sharp money detection:**
```python
# Betfair implied probability = our "true" probability estimate
betfair_prob = 1 / betfair_odds   # e.g. 1/2.60 = 38.5%
soft_implied = 1 / soft_odds      # e.g. 1/3.00 = 33.3%
edge = betfair_prob - soft_implied  # = +5.2% → VALUE BET
```

---

## 🌍 Sports Coverage (36 Leagues)

| Category | Leagues |
|---|---|
| 🏏 Cricket | IPL · PSL · International T20 · ODI |
| ⚽ Football | Premier League · Champions League · Europa League · La Liga · Bundesliga · Serie A · Ligue 1 · Championship · Primeira Liga · Eredivisie · Turkey Super · Brazil Série A · Argentina · Copa Libertadores · Saudi Pro · MLS |
| 🏀 Basketball | NBA · EuroLeague |
| ⚾ Baseball | MLB · KBO · NPB |
| 🏒 Ice Hockey | NHL |
| 🥊 Combat | MMA/UFC · Boxing |
| 🎾 Tennis | ATP Barcelona · ATP Munich · WTA Stuttgart |
| 🏉 Rugby | NRL |
| 🏈 Other | AFL · UFL |

---

## 📱 Telegram Bot Commands

| Command | Description |
|---|---|
| `/start` | Welcome screen + bankroll overview |
| `/scan` | Run live market scan across all 36 sports |
| `/stats` | 30-day P&L, win rate, ROI |
| `/bets` | List all pending bets awaiting results |
| `/settle 3 won` | Mark bet #3 as won ✅ — updates bankroll |
| `/settle 3 lost` | Mark bet #3 as lost ❌ |
| `/setup 10000` | Set starting bankroll to Rs 10,000 |
| `/currency USD` | Switch display currency live |
| `/sports` | List all 36 monitored sports |
| `/help` | Full guide with odds explanation |

---

## 🤖 AI Reasoning (Qwen3:14b)

BetIQ uses a **local** Qwen3:14b model via Ollama for private, offline AI reasoning:

```bash
# Start AI engine
docker run -d --gpus all -p 11434:11434 \
  -v ollama_data:/root/.ollama \
  --name ollama_gpu ollama/ollama

docker exec ollama_gpu ollama pull qwen3:14b
```

The AI analyses each value bet:
```
Match: Bayern Munich vs VfB Stuttgart
Bet: Bayern Munich @ 1.44 (Betfair)
Edge: +5.8% | Signal: MODERATE | News Risk: LOW

AI: "Proceed. Bayern's 5.8% edge is statistically significant
and the MODERATE signal suggests market consensus is catching
up. Low news risk confirms no injury disruptions. Stake
recommended: Rs 940 (Quarter Kelly)."
```

> **Privacy first** — all AI reasoning runs on your local GPU. No data sent to OpenAI or any cloud.

---

## 📁 Project Structure

```
betiq-agent/
├── agent/
│   ├── tools/
│   │   ├── odds_fetcher.py       # The Odds API v4 integration
│   │   ├── odds_explainer.py     # Plain-money breakdown (multi-currency)
│   │   └── scraper.py            # Web scraper utilities
│   ├── workers/
│   │   ├── news_analyst.py       # 8-category team intelligence scanner
│   │   ├── bankroll_manager.py   # SQLite P&L + Kelly staking
│   │   ├── odds_analyzer.py      # Statistical edge analysis
│   │   └── reasoner.py           # AI reasoning pipeline
│   ├── llm_client.py             # Qwen3 local model client
│   ├── coordinator.py            # Agent orchestration
│   └── config_loader.py          # YAML config management
├── playwright/                   # Browser automation (bet placement)
├── todays_predictions.py         # TODAY's matches — deep intelligence
├── analyze_live.py               # Quick 36-sport value scan
├── bot.py                        # Telegram bot (full commands)
├── test_pipeline.py              # End-to-end pipeline test
├── test_mock.py                  # Unit tests (no API needed)
├── run.bat                       # Windows interactive launcher
├── config.yaml                   # Configuration
├── .env.example                  # Environment template
└── README.md
```

---

## 🔒 Risk Disclaimer

> This tool is for **statistical analysis and educational purposes**.
> - Expected long-term win rate on value bets: **55–62%**
> - No system guarantees wins. Past edge does not guarantee future results.
> - Always bet responsibly. Never bet more than you can afford to lose.
> - Check local gambling laws before using.

---

## 📄 License

MIT License — free to use, modify and distribute.

---

## 🙏 Credits & Powered By

| Service | Purpose |
|---|---|
| [The Odds API](https://the-odds-api.com) | Live odds from 40+ bookmakers across 87 sports |
| [Ollama](https://ollama.com) + Qwen3:14b | Local GPU AI reasoning |
| [python-telegram-bot](https://python-telegram-bot.org) | Telegram bot framework |
| [Betfair Exchange](https://betfair.com) | Sharp market reference pricing |

---

<div align="center">

**Built for the smart bettor. Powered by real data.**

⭐ Star this repo if you find it useful · 🐛 Open an issue for bugs · 🤝 PRs welcome

</div>
