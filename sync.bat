@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set SANDBOX_NAME=vmodel-sbx
set WORK_DIR=/home/agent/workspace

set "NO_PAUSE=0"
set "PUSH_OUTPUT=0"
for %%A in (%*) do (
    if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
    if /i "%%~A"=="--push-output" set "PUSH_OUTPUT=1"
)

if not exist "pipeline\pyproject.toml" (
    echo [Error] pipeline\pyproject.toml が見つかりません。
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo [Sync] ホスト側 Ollama (11434) への通信を許可します...
sbx policy allow network localhost:11434 >nul 2>&1

sbx inspect %SANDBOX_NAME% >nul 2>&1
if errorlevel 1 (
    echo [Sync] マウントレスのサンドボックスを作成します...
    sbx create --name %SANDBOX_NAME% shell
    if errorlevel 1 (
        echo [Error] sbx の作成に失敗しました。
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
)

echo [Sync] サンドボックス内 (%WORK_DIR%) の既存ファイルをクリアします...
sbx exec %SANDBOX_NAME% bash -c "set -e; (rm -rf %WORK_DIR%/pipeline %WORK_DIR%/config %WORK_DIR%/input 2>/dev/null || sudo -n rm -rf %WORK_DIR%/pipeline %WORK_DIR%/config %WORK_DIR%/input); mkdir -p %WORK_DIR%/output/logs"
if errorlevel 1 (
    echo [Error] 既存ファイルの削除に失敗しました（権限不足）。
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

echo [Sync] ファイルをサンドボックス内 (%WORK_DIR%) へコピーします...
sbx cp pipeline %SANDBOX_NAME%:%WORK_DIR%/ && sbx cp config %SANDBOX_NAME%:%WORK_DIR%/ && sbx cp input %SANDBOX_NAME%:%WORK_DIR%/
if errorlevel 1 (
    echo [Error] ファイルのコピーに失敗しました。
    if "%NO_PAUSE%"=="0" pause
    exit /b 1
)

sbx exec %SANDBOX_NAME% bash -c "sudo -n chown -R $(id -u):$(id -g) %WORK_DIR%/pipeline %WORK_DIR%/config %WORK_DIR%/input 2>/dev/null || true"

if "%PUSH_OUTPUT%"=="1" (
    if not exist "output\specs" (
        echo [Error] 差し替え元の output\specs が見つかりません。
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
    echo [Sync] ホスト側の output（仕様書・テスト等）をサンドボックスへ反映します...
    sbx exec %SANDBOX_NAME% bash -c "set -e; (rm -rf %WORK_DIR%/output 2>/dev/null || sudo -n rm -rf %WORK_DIR%/output)"
    if errorlevel 1 (
        echo [Error] サンドボックス内 output のクリアに失敗しました。
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
    sbx cp output %SANDBOX_NAME%:%WORK_DIR%/
    if errorlevel 1 (
        echo [Error] output のコピーに失敗しました。
        if "%NO_PAUSE%"=="0" pause
        exit /b 1
    )
    sbx exec %SANDBOX_NAME% bash -c "sudo -n chown -R $(id -u):$(id -g) %WORK_DIR%/output 2>/dev/null || true; mkdir -p %WORK_DIR%/output/logs"
)

echo [Sync] コピーが完了しました。
if "%NO_PAUSE%"=="0" pause