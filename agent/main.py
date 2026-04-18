"""
FastAPI App — Internal REST layer for agent actions.
Endpoints:
  POST /analyze          — run full analysis pipeline
  POST /outcome          — record WIN/LOSS from result monitor
  GET  /blacklist        — view punishment memory
  GET  /history          — bet history
  GET  /health           — health check
  POST /consolidate      — trigger dream consolidation manually
"""
import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import date

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config_loader import CFG as _cfg
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from loguru import logger
from apscheduler.schedulers.background import BackgroundScheduler

from coordinator import run_analysis, record_outcome
from memory.context_store import get_blacklist, get_daily_loss, get_daily_bet_count
from memory.dream_consolidator import run_consolidation

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"


# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start nightly dream consolidation
    consolidation_hour = _cfg["memory"]["dream_consolidation_hour"]
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        run_consolidation,
        trigger="cron",
        hour=consolidation_hour,
        minute=0,
        id="dream_consolidation"
    )
    scheduler.start()
    logger.info(f"Dream consolidation scheduled at {consolidation_hour}:00 daily")
    logger.info(f"Betting agent started | DRY_RUN={DRY_RUN}")
    yield
    scheduler.shutdown()


app = FastAPI(
    title="Betting Agent API",
    description="Local AI betting agent — internal REST layer",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Models ────────────────────────────────────────────────────────────────────

class AnalyzeRequest(BaseModel):
    home: str = Field(..., example="Arsenal")
    away: str = Field(..., example="Chelsea")
    game_type: str = Field("football", example="football")


class OutcomeRequest(BaseModel):
    bet_id: int
    outcome: str = Field(..., pattern="^(WIN|LOSS)$")
    stake: float
    odds: float
    game_type: str
    bet_type: str
    stats: dict = Field(default_factory=dict)


class AnalyzeResponse(BaseModel):
    home: str
    away: str
    final_decision: str
    decision_reason: str
    bet_type: str | None
    odds: float | None
    stake: float | None
    confidence: int | None
    bet_id: int | None
    dry_run: bool


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {
        "status": "ok",
        "dry_run": DRY_RUN,
        "daily_loss": get_daily_loss(),
        "daily_bets": get_daily_bet_count(),
        "date": date.today().isoformat(),
    }


@app.post("/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest, background_tasks: BackgroundTasks):
    """Run full analysis pipeline for a match."""
    logger.info(f"API /analyze: {req.home} vs {req.away}")
    try:
        result = run_analysis(req.home, req.away, req.game_type)
        rec = result.get("recommendation", {})

        return AnalyzeResponse(
            home=req.home,
            away=req.away,
            final_decision=result["final_decision"],
            decision_reason=result.get("decision_reason", ""),
            bet_type=rec.get("bet_type"),
            odds=rec.get("odds"),
            stake=rec.get("stake"),
            confidence=rec.get("confidence"),
            bet_id=result.get("bet_id"),
            dry_run=result.get("dry_run", True),
        )
    except Exception as e:
        logger.error(f"Analyze error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/outcome")
def submit_outcome(req: OutcomeRequest):
    """Record WIN/LOSS for a placed bet. Triggers punishment if LOSS."""
    logger.info(f"API /outcome: bet #{req.bet_id} = {req.outcome}")
    try:
        record_outcome(
            bet_id=req.bet_id,
            outcome=req.outcome,
            stake=req.stake,
            odds=req.odds,
            game_type=req.game_type,
            bet_type=req.bet_type,
            stats=req.stats,
        )
        return {"status": "recorded", "bet_id": req.bet_id, "outcome": req.outcome}
    except Exception as e:
        logger.error(f"Outcome error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/blacklist")
def view_blacklist():
    """View all punishment memory entries."""
    return {"blacklist": get_blacklist()}


@app.post("/consolidate")
def trigger_consolidation(background_tasks: BackgroundTasks):
    """Manually trigger dream memory consolidation."""
    background_tasks.add_task(run_consolidation)
    return {"status": "consolidation started in background"}


@app.get("/stats")
def daily_stats():
    return {
        "date": date.today().isoformat(),
        "daily_loss": get_daily_loss(),
        "daily_bets": get_daily_bet_count(),
        "dry_run": DRY_RUN,
    }
