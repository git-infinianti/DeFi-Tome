@echo off
rem DeFi Tome test site for Windows. Guide: .github\docs\TEST_SITE.md
setlocal
cd /d "%~dp0"
set "ACTION=%~1"
if "%ACTION%"=="" set "ACTION=start"
set "COMPOSE=docker compose -f deploy/compose.yaml"

if not exist "deploy\compose.yaml" (
    echo Some files are missing. Extract the whole ZIP to a normal folder on this computer and run test-site.cmd there.
    goto failed
)
docker info >nul 2>&1
if errorlevel 1 (
    echo Docker is not running. Open Docker Desktop, wait until it says it is running, and try again.
    goto failed
)
if exist "deploy\.env" goto setup
docker volume inspect defitome_site-data >nul 2>&1
if errorlevel 1 goto setup
echo This computer already has a test site, but deploy\.env is missing here.
echo Copy deploy\.env from the old folder or your safe copy; new keys cannot open its wallets.
goto failed

:setup
set "SETUP="
if not exist "deploy\.env" set "SETUP=1"
if not exist "deploy\backups\" set "SETUP=1"
if defined SETUP (
    docker run --rm -v "%cd%\deploy:/deploy" python:3.12-slim-bookworm python /deploy/setup.py
    if errorlevel 1 goto failed
)

if "%ACTION%"=="start" goto start
if "%ACTION%"=="stop" goto stop
if "%ACTION%"=="status" goto status
if "%ACTION%"=="admin" goto admin
if "%ACTION%"=="backup" goto backup
if "%ACTION%"=="logs" goto logs
if "%ACTION%"=="node" goto node
echo Use: .\test-site.cmd [start^|stop^|status^|admin^|backup^|logs^|node]
goto failed

:start
%COMPOSE% up -d --build --remove-orphans
if errorlevel 1 goto failed
echo DeFi Tome is starting at http://localhost:8000

rem The bot comes after the site, and nothing that goes wrong with it stops the site.
set "BOT="
for /f "usebackq tokens=1,* delims==" %%A in ("deploy\.env") do if "%%A"=="DISCORD_BOT_TOKEN" if not "%%B"=="" set "BOT=1"
if not defined BOT goto nobot
echo Getting the newest Discord bot from GitHub...
%COMPOSE% build bot
if errorlevel 1 echo The Discord bot could not be updated. Using the copy from last time, if there is one.
%COMPOSE% up -d --no-build --pull never bot
if errorlevel 1 goto botfailed
echo The Discord bot is starting. To follow it: .\test-site.cmd logs bot
goto done

:botfailed
echo The Discord bot did not start. The site runs without it.
goto done

:nobot
%COMPOSE% rm -sf bot >nul 2>&1
goto done

:stop
%COMPOSE% --profile "*" down
goto done

:status
%COMPOSE% exec site python manage.py site_status
goto done

:admin
%COMPOSE% exec site python manage.py createsuperuser
goto done

:backup
%COMPOSE% exec jobs python /app/deploy/jobs.py backup
goto done

:logs
%COMPOSE% logs --tail 100 -f %2
goto done

:node
%COMPOSE% exec node evrmore-cli -datadir=/data %2 %3 %4 %5 %6
goto done

:failed
if "%~1"=="" pause
exit /b 1

:done
if "%~1"=="" pause
