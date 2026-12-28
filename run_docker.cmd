@echo off
setlocal
cd /d "%~dp0"
docker info >nul 2>&1
if errorlevel 1 (
  echo Start Docker Desktop and wait for the Linux engine, then try again.
  goto failed
)
docker compose config --quiet || goto failed
docker compose up -d --build --wait || goto failed
docker compose ps
for /f "delims=" %%A in ('docker compose port chatbot 8501') do echo Open http://%%A
pause
exit /b 0

:failed
pause
exit /b 1
