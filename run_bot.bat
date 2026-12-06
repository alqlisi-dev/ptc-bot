@echo off
chcp 65001 >nul
cd /d "%~dp0"
python ptc_bot.py
pause