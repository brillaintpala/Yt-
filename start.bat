@echo off
rem YTDub Studio - one-command quickstart (Windows).
rem Creates the Python venv, installs backend deps, builds the frontend if
rem needed, and starts the server on http://localhost:8765
setlocal
cd /d "%~0\.."

if "%YTDUB_PORT%"=="" set YTDUB_PORT=8765

echo ==^> YTDub Studio quickstart

if not exist .venv (
  echo ==^> Creating virtualenv (.venv)
  python -m venv .venv || goto :error
)
echo ==^> Installing backend requirements
.venv\Scripts\pip install --quiet --upgrade pip || goto :error
.venv\Scripts\pip install --quiet -r backend\requirements.txt || goto :error

if not exist frontend\dist\index.html (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo !! npm not found and frontend\dist is missing.
    echo    Install Node.js or copy a prebuilt frontend\dist, then re-run.
    goto :error
  )
  echo ==^> Building frontend (npm)
  pushd frontend
  call npm install --silent || goto :error
  call npm run build || goto :error
  popd
)

echo ==^> Starting YTDub Studio on http://localhost:%YTDUB_PORT%
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port %YTDUB_PORT%
goto :eof

:error
echo Quickstart failed — see messages above.
exit /b 1
