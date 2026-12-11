@echo off
chcp 65001 >nul
title Torneio de Xadrez
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto executar
echo Preparando a primeira execucao (precisa de internet apenas desta vez)...
where py >nul 2>nul
if errorlevel 1 (python -m venv .venv) else (py -3 -m venv .venv)
if errorlevel 1 goto sempython
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto semdeps
:executar
"%PY%" run.py %*
if errorlevel 1 pause
exit /b
:sempython
echo.
echo Python nao encontrado. Instale o Python 3.11 ou mais novo em https://www.python.org/downloads/
pause
exit /b 1
:semdeps
echo.
echo Falha ao instalar as dependencias. Verifique a internet e tente de novo.
rmdir /s /q .venv
pause
exit /b 1
