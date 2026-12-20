@echo off
cd /d "%~dp0"
start "ORS API" cmd /k python server/app.py
start "ORS UI" cmd /k npm run dev
echo Open http://localhost:5174
