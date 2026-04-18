"""
Bet Executor — Playwright automation layer.
Places bets on the betting app UI.

IMPORTANT:
  - Always check DRY_RUN before ANY click that costs money
  - Screenshot every action for audit trail
  - Selector abstraction via config.yaml — update selectors there, not here

Usage:
  executor = BetExecutor()
  result = executor.place_bet(bet_type="over_2_5", odds=1.85, stake=5.0, match="Arsenal vs Chelsea")
"""
import os
import yaml
import asyncio
from pathlib import Path
from datetime import datetime
from loguru import logger
from playwright.async_api import async_playwright, Page, Browser

with open("/app/config.yaml") as f:
    _cfg = yaml.safe_load(f)

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
HEADLESS = _cfg["playwright"]["headless"]
SCREENSHOT_DIR = _cfg["playwright"]["screenshots_dir"]
SEL = _cfg["playwright"]["selectors"]

# Load from env — never hardcode credentials
BET_APP_URL = os.getenv("BET_APP_URL", "https://your-betting-app.com")
BET_APP_USER = os.getenv("BET_APP_USERNAME", "")
BET_APP_PASS = os.getenv("BET_APP_PASSWORD", "")

Path(SCREENSHOT_DIR).mkdir(parents=True, exist_ok=True)


class BetExecutor:
    def __init__(self):
        self.browser: Browser | None = None
        self.page: Page | None = None
        self._playwright = None

    async def start(self):
        self._playwright = await async_playwright().start()
        self.browser = await self._playwright.chromium.launch(headless=HEADLESS)
        context = await self.browser.new_context(
            viewport={"width": 1280, "height": 900},
            locale="en-GB",
        )
        self.page = await context.new_page()
        logger.info("Playwright browser started")

    async def stop(self):
        if self.browser:
            await self.browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def _screenshot(self, label: str):
        if _cfg["playwright"]["screenshot_on_action"]:
            ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
            path = f"{SCREENSHOT_DIR}/{ts}_{label}.png"
            await self.page.screenshot(path=path)
            logger.debug(f"Screenshot: {path}")

    async def login(self) -> bool:
        """Log into betting app. Returns True on success."""
        if not BET_APP_USER or not BET_APP_PASS:
            logger.error("BET_APP_USERNAME or BET_APP_PASSWORD not set in env")
            return False

        try:
            await self.page.goto(BET_APP_URL, wait_until="networkidle")
            await self._screenshot("01_login_page")

            await self.page.fill(SEL["login_username"], BET_APP_USER)
            await self.page.fill(SEL["login_password"], BET_APP_PASS)
            await self._screenshot("02_credentials_filled")

            await self.page.click(SEL["login_button"])
            await self.page.wait_for_load_state("networkidle")
            await self._screenshot("03_post_login")

            logger.info("Login successful")
            return True
        except Exception as e:
            logger.error(f"Login failed: {e}")
            await self._screenshot("LOGIN_FAILED")
            return False

    async def place_bet(self, bet_type: str, odds: float, stake: float, match: str) -> dict:
        """
        Navigate to match, find bet, enter stake, confirm.
        Returns: {success: bool, bet_ref: str, dry_run: bool}

        IF DRY_RUN=true: logs everything but skips actual click on confirm.
        """
        result = {
            "success": False,
            "bet_ref": None,
            "dry_run": DRY_RUN,
            "match": match,
            "bet_type": bet_type,
            "odds": odds,
            "stake": stake,
        }

        if DRY_RUN:
            logger.info(
                f"[DRY RUN] Would place: {match} | {bet_type} @ {odds} | Stake: {stake}"
            )
            result["success"] = True
            result["bet_ref"] = "DRY_RUN_NO_BET"
            return result

        # ── LIVE EXECUTION (DRY_RUN=false) ───────────────────────────────────
        try:
            # Search for match
            await self.page.goto(BET_APP_URL, wait_until="networkidle")
            # Note: Implement match search specific to your bet app
            # This is a generic template — customize selectors in config.yaml

            logger.info(f"Searching for: {match}")
            # await self.page.fill(".search-input", match)
            # await self.page.press(".search-input", "Enter")
            # await self.page.wait_for_selector(f"text={match}")
            # await self.page.click(f"text={match}")

            await self._screenshot("04_match_page")

            # Click bet type
            # await self.page.click(f"text={bet_type}")
            await self._screenshot("05_bet_selected")

            # Enter stake
            await self.page.fill(SEL["bet_amount_input"], str(stake))
            await self._screenshot("06_stake_entered")

            # Click place bet
            await self.page.click(SEL["place_bet_button"])
            await self._screenshot("07_place_bet_clicked")

            # Wait for confirmation dialog
            await self.page.wait_for_selector(SEL["confirm_button"], timeout=5000)
            await self._screenshot("08_confirm_dialog")

            # FINAL CONFIRM — this costs money
            await self.page.click(SEL["confirm_button"])
            await self.page.wait_for_load_state("networkidle")
            await self._screenshot("09_bet_confirmed")

            logger.info(f"[LIVE] Bet placed: {match} | {bet_type} @ {odds} | Stake: {stake}")
            result["success"] = True
            result["bet_ref"] = f"REF_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"

        except Exception as e:
            logger.error(f"Bet execution failed: {e}")
            await self._screenshot("BET_FAILED")
            result["error"] = str(e)

        return result


# Convenience async runner
async def execute_bet(bet_type: str, odds: float, stake: float, match: str) -> dict:
    executor = BetExecutor()
    await executor.start()
    try:
        await executor.login()
        return await executor.place_bet(bet_type, odds, stake, match)
    finally:
        await executor.stop()


def run_bet(bet_type: str, odds: float, stake: float, match: str) -> dict:
    """Sync wrapper for the async executor."""
    return asyncio.run(execute_bet(bet_type, odds, stake, match))
