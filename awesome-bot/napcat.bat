@echo off
setlocal

if not defined NAPCAT_WINDOWS_DIR set "NAPCAT_WINDOWS_DIR=%USERPROFILE%\Downloads\NapCat.Shell.Windows.OneKey\NapCat.52230.Shell"
if not defined NAPCAT_WEBUI_URL set "NAPCAT_WEBUI_URL=http://127.0.0.1:6099/webui/"

if not exist "%NAPCAT_WINDOWS_DIR%\napcat.bat" (
    echo NapCat launcher not found in "%NAPCAT_WINDOWS_DIR%".
    echo Set NAPCAT_WINDOWS_DIR to the folder containing the original napcat.bat.
    exit /b 1
)

rem The vendor launcher resolves its bundled files from its own directory.
start "NapCat" /D "%NAPCAT_WINDOWS_DIR%" "%NAPCAT_WINDOWS_DIR%\napcat.bat"
if errorlevel 1 exit /b 1

rem Opening the browser before WebUI is ready causes a connection-refused page.
powershell.exe -NoProfile -Command "$deadline = (Get-Date).AddSeconds(60); do { try { $response = Invoke-WebRequest -UseBasicParsing -Uri $env:NAPCAT_WEBUI_URL -TimeoutSec 2 } catch { Start-Sleep -Seconds 1; continue }; Start-Process $env:NAPCAT_WEBUI_URL; exit 0 } while ((Get-Date) -lt $deadline); Write-Error 'NapCat WebUI did not respond. Check the NapCat window for its startup status and WebUI address.'; exit 1"
exit /b %errorlevel%
