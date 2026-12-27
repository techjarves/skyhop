@echo off
rem Starts Skyhop on Windows. The first time it sets itself up.
title Skyhop
pushd "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\windows.ps1"
if errorlevel 1 (popd & pause & exit /b 1)
popd
