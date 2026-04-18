@echo off
title Betting Intelligence System
color 0A

echo.
echo  ============================================================
echo   BETTING INTELLIGENCE SYSTEM — LOCAL AI AGENT
echo  ============================================================
echo.

REM ── Step 1: Make sure Docker (Ollama GPU) is running ────────────────────────
echo  [1/3] Checking Ollama (Qwen3 AI)...
docker inspect ollama_gpu --format "{{.State.Status}}" 2>nul | findstr "running" >nul
IF ERRORLEVEL 1 (
    echo  Starting Ollama GPU container...
    docker start ollama_gpu 2>nul || (
        echo  Container not found — creating it now...
        docker run -d --gpus all -p 11434:11434 -v ollama_data:/root/.ollama --name ollama_gpu ollama/ollama
        timeout /t 8 /nobreak >nul
    )
) ELSE (
    echo  [OK] Ollama is already running with GPU
)

REM ── Step 2: Activate virtual environment ────────────────────────────────────
echo  [2/3] Activating Python environment...
call D:\betting_agnet\venv\Scripts\activate.bat
echo  [OK] venv active

REM ── Step 3: Pick what to run ────────────────────────────────────────────────
echo.
echo  [3/3] Choose mode:
echo.
echo    [1] Full Daily Report  (odds + news + Qwen3 AI reasoning)
echo    [2] Quick Value Scan   (odds only — fastest, 36 sports)
echo    [3] Telegram Bot       (live alerts to your phone)
echo    [4] Run All Tests      (32 tests — verify everything works)
echo    [5] Exit
echo.
set /p choice=" Enter choice (1/2/3/4/5): "

if "%choice%"=="1" goto full_report
if "%choice%"=="2" goto quick_scan
if "%choice%"=="3" goto telegram_bot
if "%choice%"=="4" goto run_tests
if "%choice%"=="5" goto end

:full_report
echo.
echo  Running Full Daily Report...
echo  ============================================================
cd /d D:\betting_agnet
python todays_predictions.py
goto done

:quick_scan
echo.
echo  Running Quick Value Scan...
echo  ============================================================
cd /d D:\betting_agnet
python analyze_live.py
goto done

:telegram_bot
echo.
echo  Starting Telegram Bot...
echo  ============================================================
echo  Open Telegram and message your bot to begin!
echo  Commands: /scan /stats /bets /settle /help
echo  Press Ctrl+C to stop the bot.
echo  ============================================================
cd /d D:\betting_agnet
python bot.py
goto done

:run_tests
echo.
echo  Running Test Suite...
echo  ============================================================
cd /d D:\betting_agnet
python test_mock.py
goto done

:done
echo.
echo  ============================================================
echo   Done. Press any key to exit.
echo  ============================================================
pause >nul

:end
