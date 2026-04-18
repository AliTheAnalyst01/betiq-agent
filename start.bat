@echo off
echo === Betting Agent Startup ===

REM Activate virtual environment
if exist venv\Scripts\activate.bat (
    call venv\Scripts\activate.bat
    echo [OK] Virtual environment activated.
) else (
    echo [!] venv not found. Creating...
    python -m venv venv
    call venv\Scripts\activate.bat
    pip install -r agent\requirements.txt
)

REM Step 1: Check Docker
docker --version >nul 2>&1 || (echo Docker not found. Install Docker Desktop first. && pause && exit /b 1)

REM Step 2: Pull Qwen3 model (only needed first time)
echo Checking Ollama model...
docker run --rm ollama/ollama list 2>nul | findstr "qwen3" >nul
IF ERRORLEVEL 1 (
    echo Pulling qwen3:14b - this will take a while on first run...
    docker run -d --name ollama_setup -p 11434:11434 -v ollama_data:/root/.ollama ollama/ollama
    timeout /t 10 /nobreak >nul
    docker exec ollama_setup ollama pull qwen3:14b
    docker stop ollama_setup
    docker rm ollama_setup
    echo Model pulled successfully!
)

REM Step 3: Start all services
echo Starting all services...
docker-compose up --build -d

REM Step 4: Wait and health check
timeout /t 30 /nobreak
echo Checking agent health...
curl -s http://localhost:8000/health

echo.
echo === System Running ===
echo Agent API:   http://localhost:8000
echo API Docs:    http://localhost:8000/docs
echo Ollama:      http://localhost:11434
echo.
echo Test analysis: curl -X POST http://localhost:8000/analyze -H "Content-Type: application/json" -d "{\"home\":\"Arsenal\",\"away\":\"Chelsea\"}"
echo.
pause
