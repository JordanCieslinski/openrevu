@echo off
rem Sets up OpenRevu Quick on Windows. Usage:  packaging\setup-windows.cmd claude^|chatgpt^|both
rem Without a word (a double-click) it installs or updates the app and leaves the assistants alone.
rem This part only fetches uv, which fetches Python. setup_windows.py does the rest. No administrator rights are needed.
setlocal DisableDelayedExpansion
if not defined LOCALAPPDATA (echo LOCALAPPDATA is not set. Run this as a normal Windows user.& exit /b 1)
set "WORK=%LOCALAPPDATA%\OpenRevuSetup"
set "SYS=%SystemRoot%\System32"
set "UV_URL=https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip"
set "UV_SHA256=4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f"
set "UV_CACHE_DIR=%WORK%\cache"
set "UV_PYTHON_INSTALL_DIR=%WORK%\python"
set "UV_PYTHON_PREFERENCE=only-managed"
if not exist "%WORK%" mkdir "%WORK%" || goto failed
if exist "%WORK%\uv.exe" goto run
echo 1/5  Getting the downloader
"%SYS%\curl.exe" -fL --retry 3 -o "%WORK%\uv.zip" "%UV_URL%" || goto failed
"%SYS%\certutil.exe" -hashfile "%WORK%\uv.zip" SHA256 | "%SYS%\findstr.exe" /i /c:"%UV_SHA256%" >nul || goto damaged
"%SYS%\tar.exe" -xf "%WORK%\uv.zip" -C "%WORK%" || goto failed
:run
"%WORK%\uv.exe" run --no-project --python cpython-3.12-windows-x86_64-none "%~dp0setup_windows.py" %*
set "RESULT=%ERRORLEVEL%"
goto end
:damaged
del "%WORK%\uv.zip"
echo The download is not the expected file, so it was deleted. Nothing was run.
:failed
echo Setup stopped before the end. The lines above say why.
set "RESULT=1"
:end
if "%~1"=="" pause
exit /b %RESULT%
