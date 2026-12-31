@echo off
setlocal EnableDelayedExpansion

echo ***** Current directory: %CD% *****
echo Starting Coiner with Vue frontend...

set PYTHONPATH=%CD%

rem Keep the npm/npx cache (incl. the npx serve package under _npx) on D:
rem to avoid filling up C:. Applies to every npm/npx call in this script
rem (build, dev server, npx serve@14.2.7) and inherits into child processes.
set "npm_config_cache=%CD%\storage\npm-cache"

rem Check if node and npm are available
call node --version >nul 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo Node.js is not installed or not in PATH
    echo Please install Node.js from https://nodejs.org/
    pause
    exit /b 1
)
call npm --version >nul 2>&1
if !ERRORLEVEL! NEQ 0 (
    echo npm is not installed or not in PATH
    echo Please install Node.js from https://nodejs.org/
    pause
    exit /b 1
)

rem Locate the project-local virtual environment interpreter
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if not exist "!VENV_PY!" (
    echo ERROR: Virtual environment not found at %~dp0.venv
    echo Create it with:
    echo   python -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

rem Variables
set VUE_DIST=%CD%\vue-frontend\dist

rem Check if frontend process is running
echo Checking for running frontend processes...
set "PID_FOUND=false"
set "FOUND_PID="
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "0.0.0.0:3000.*LISTENING"') do (
    if %%a NEQ 0 (
        set "FOUND_PID=%%a"
        set "PID_FOUND=true"
    )
)
if "!PID_FOUND!" == "true" (
    echo ERROR: Frontend service is already running on port 3000
    echo The process ID using port 3000 is: !FOUND_PID!
    echo What would you like to do?
    echo 1. Kill this process and rebuild frontend
    echo 2. Reuse the existing process
    echo 3. Cancel operation
    set "choice=1"
    set /p "choice=Enter 1, 2, or 3 [default 1]: "
    if "!choice!" equ "" set "choice=1"
    echo You entered: "!choice!"
    if "!choice!" equ "1" (
        if "!PID_FOUND!" == "true" (
            echo Killing process !FOUND_PID!...
            taskkill /PID !FOUND_PID! /F
            if %ERRORLEVEL% NEQ 0 (
                echo Failed to kill process
                pause
                exit /b 1
            )
        ) else (
            echo WARNING: Port 3000 is in use, but couldn't identify the specific process ID.
            echo Attempting to kill potential processes that might be using this port...
            taskkill /F /IM node.exe > nul 2>&1
            taskkill /F /IM python.exe /FI "COMMANDLINE like %%http.server%%" > nul 2>&1
        )
    ) else if "!choice!" equ "2" (
        echo Reusing existing process...
        set "SKIP_FRONTEND_REBUILD=true"
    ) else if "!choice!" equ "3" (
        echo Operation cancelled
        exit /b 1
    ) else (
        echo Invalid choice, exiting...
        pause
        exit /b 1
    )
)

rem Always delete dist directory to force rebuild
if not defined SKIP_FRONTEND_REBUILD (
    echo Cleaning dist directory...
    if exist "%VUE_DIST%" (
        echo Attempting to delete dist directory...
        rmdir /s /q "%VUE_DIST%"
        if %ERRORLEVEL% NEQ 0 (
            echo ERROR: Failed to delete dist directory. It may be in use by another process.
            echo Killing potential node processes...
            taskkill /F /IM node.exe > nul 2>&1
            taskkill /F /IM python.exe /FI "COMMANDLINE like %%http.server%%" > nul 2>&1
            echo Waiting for processes to terminate...
            ping localhost -n 3 > nul
            echo Attempting to delete dist directory again...
            rmdir /s /q "%VUE_DIST%"
            if %ERRORLEVEL% NEQ 0 (
                echo ERROR: Still failed to delete dist directory
                echo Continuing with build anyway...
            ) else (
                echo dist directory deleted successfully
            )
        )
    )

    rem Rebuild frontend
    echo Rebuilding production build...
    cd /d "%CD%\vue-frontend"
    call npm run build
    if %ERRORLEVEL% NEQ 0 (
        echo Build failed, starting development server instead...
        set BUILD_FAILED=true
    )
    cd /d "%CD%"
) else (
    echo Skipping frontend rebuild as requested...
)

rem Check if backend port is available
set "PID_FOUND=false"
set "FOUND_PID="
for /f "tokens=5" %%a in ('netstat -ano ^| findstr "0.0.0.0:8000.*LISTENING"') do (
    if %%a NEQ 0 (
        set "FOUND_PID=%%a"
        set "PID_FOUND=true"
    )
)
if "!PID_FOUND!" == "true" (
    echo ERROR: Port 8000 is already in use by another process
    echo The process ID using port 8000 is: !FOUND_PID!
    echo What would you like to do?
    echo 1. Kill this process and start a new backend service
    echo 2. Reuse the existing process
    echo 3. Cancel operation
    set "choice=1"
    set /p "choice=Enter 1, 2, or 3 [default 1]: "
    if "!choice!" equ "" set "choice=1"
    echo You entered: "!choice!"
    if "!choice!" equ "1" (
        if "!PID_FOUND!" == "true" (
            echo Killing process !FOUND_PID!...
            taskkill /PID !FOUND_PID! /F
            if %ERRORLEVEL% EQU 0 (
                echo Process killed successfully
            ) else (
                echo Failed to kill process
                echo Skipping backend start...
                set "SKIP_BACKEND=true"
            )
        ) else (
            echo WARNING: Port 8000 is in use, but couldn't identify the specific process ID.
            echo Attempting to kill potential processes that might be using this port...
            taskkill /F /IM python.exe /FI "COMMANDLINE like %%main.py%%" > nul 2>&1
        )
    ) else if "!choice!" equ "2" (
        echo Reusing existing process...
        set "SKIP_BACKEND=true"
    ) else if "!choice!" equ "3" (
        echo Operation cancelled
        exit /b 1
    ) else (
        echo Invalid choice, skipping backend start...
        set "SKIP_BACKEND=true"
    )
)

rem Start backend
if not defined SKIP_BACKEND (
    echo Starting backend API...
    start "Coiner - Backend API (:8000)" /D "%CD%" "!VENV_PY!" main.py

    rem Wait for backend to start
    echo Waiting for backend to start...
    ping localhost -n 10 > nul
) else (
    echo Skipping backend start as requested...
)

rem Check if frontend port is available
if not defined SKIP_FRONTEND_REBUILD (
    set "PID_FOUND=false"
    set "FOUND_PID="
    for /f "tokens=5" %%a in ('netstat -ano ^| findstr "0.0.0.0:3000.*LISTENING"') do (
        if %%a NEQ 0 (
            set "FOUND_PID=%%a"
            set "PID_FOUND=true"
        )
    )
    if "!PID_FOUND!" == "true" (
        echo ERROR: Port 3000 is already in use by another process
        echo The process ID using port 3000 is: !FOUND_PID!
        echo What would you like to do?
        echo 1. Kill this process and start a new frontend service
        echo 2. Reuse the existing process
        echo 3. Cancel operation
        set "choice=1"
        set /p "choice=Enter 1, 2, or 3 [default 1]: "
        if "%choice%" equ "" set "choice=1"
        echo You entered: "%choice%"
        if "%choice%" equ "1" (
            if "!PID_FOUND!" == "true" (
                echo Killing process !FOUND_PID!...
                taskkill /PID !FOUND_PID! /F
                if %ERRORLEVEL% NEQ 0 (
                    echo Failed to kill process
                    pause
                    exit /b 1
                )
            ) else (
                echo WARNING: Port 3000 is in use, but couldn't identify the specific process ID.
                echo Attempting to kill potential processes that might be using this port...
                taskkill /F /IM node.exe > nul 2>&1
                taskkill /F /IM python.exe /FI "COMMANDLINE like %%http.server%%" > nul 2>&1
            )
        ) else if "!choice!" equ "2" (
            echo Reusing existing process...
            set "SKIP_FRONTEND=true"
        ) else if "!choice!" equ "3" (
            echo Operation cancelled
            exit /b 1
        ) else (
            echo Invalid choice, exiting...
            pause
            exit /b 1
        )
    )
) else (
    echo Skipping frontend port check as existing process is being reused...
    set "SKIP_FRONTEND=true"
)

rem Start frontend
if not defined SKIP_FRONTEND (
    echo Starting Vue frontend...
    if exist "%VUE_DIST%" if not defined BUILD_FAILED (
        echo Starting production server with serve...
        start "Coiner - Vue Frontend (:3000)" cmd /c "set NO_UPDATE_CHECK=1&& cd /d %CD% && npx serve@14.2.7 vue-frontend/dist -l 3000 --single"
    ) else (
        echo Starting development server...
        start "Coiner - Vue Frontend (:3000)" cmd /c "cd /d %CD%\vue-frontend && npm run dev"
    )
) else (
    echo Skipping frontend start as requested...
)

rem Wait for frontend server to start
if not defined SKIP_FRONTEND (
    echo Waiting for frontend server to start...
    for /l %%i in (1,1,30) do (
        >nul ping localhost -n 2
        >nul 2>&1 powershell -NoProfile -Command "try { Invoke-WebRequest 'http://localhost:3000' -TimeoutSec 1 -UseBasicParsing | Out-Null; exit 0 } catch { exit 1 }"
        if not errorlevel 1 goto :frontend_ready
    )
    echo Warning: Frontend server not ready, opening browser anyway...
) else (
    echo Skipping frontend wait as requested...
)
:frontend_ready

rem Open browser using PowerShell to avoid PATH issues
if not defined SKIP_FRONTEND (
    echo Opening browser...
    powershell -NoProfile -Command "Start-Process 'http://localhost:3000'"

    if %ERRORLEVEL% NEQ 0 (
        echo Failed to open browser, trying alternative method...
        start "" "http://localhost:3000"
    )
) else (
    echo Skipping browser opening as frontend start was skipped...
)

echo.
echo Coiner is running!
if not defined SKIP_BACKEND (
    echo Backend: http://localhost:8000
) else (
    echo Backend: Skipped (reusing existing process)
)
if not defined SKIP_FRONTEND (
    echo Frontend: http://localhost:3000
) else (
    echo Frontend: Skipped (reusing existing process)
)
echo.
echo Press Enter to stop...
pause > nul

echo Stopping...
rem Stop backend processes (kill process tree so child python exits with cmd)
echo Stopping backend processes...
taskkill /F /T /FI "WINDOWTITLE eq Coiner - Backend API*" > nul 2>&1
taskkill /F /IM python.exe /FI "COMMANDLINE like %%main.py%%" > nul 2>&1

rem Stop frontend processes (include production "serve" node process)
echo Stopping frontend processes...
taskkill /F /T /FI "WINDOWTITLE eq Coiner - Vue Frontend*" > nul 2>&1
taskkill /F /IM python.exe /FI "COMMANDLINE like %%http.server%%" > nul 2>&1
taskkill /F /IM node.exe /FI "COMMANDLINE like %%vite%%" > nul 2>&1
taskkill /F /IM node.exe /FI "COMMANDLINE like %%serve%%" > nul 2>&1

rem Additional cleanup: only LISTENING processes, dedupe PIDs
echo Checking for listening processes on ports 8000 and 3000...
set "KILLED_PIDS= "
for /f "tokens=5" %%a in ('netstat -ano ^| findstr LISTENING ^| findstr /C":8000 "') do (
    if %%a NEQ 0 (
        set "PID_SEEN="
        for %%k in (!KILLED_PIDS!) do if "%%k"=="%%a" set "PID_SEEN=1"
        if not defined PID_SEEN (
            echo Killing process %%a on port 8000...
            taskkill /PID %%a /F /T > nul 2>&1
            set "KILLED_PIDS=!KILLED_PIDS! %%a"
        )
    )
)
for /f "tokens=5" %%a in ('netstat -ano ^| findstr LISTENING ^| findstr /C":3000 "') do (
    if %%a NEQ 0 (
        set "PID_SEEN="
        for %%k in (!KILLED_PIDS!) do if "%%k"=="%%a" set "PID_SEEN=1"
        if not defined PID_SEEN (
            echo Killing process %%a on port 3000...
            taskkill /PID %%a /F /T > nul 2>&1
            set "KILLED_PIDS=!KILLED_PIDS! %%a"
        )
    )
)

echo Done.

endlocal