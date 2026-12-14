@echo off
setlocal
if "%~1"=="" (
    powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0Apply-Mod.ps1"
) else (
    powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0Apply-Mod.ps1" "%~1"
)
set "TELEPORT_PATCH_EXIT=%ERRORLEVEL%"
pause
exit /b %TELEPORT_PATCH_EXIT%
