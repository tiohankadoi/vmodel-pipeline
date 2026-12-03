@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set SANDBOX_NAME=vmodel-sbx
set WORK_DIR=/home/agent/workspace

set "WITH_DOCS=0"
set "DOC_CHOICE=N"
if /i "%~1"=="--docs" set "WITH_DOCS=1"

echo ========================================
echo 実行モードを選択してください:
echo   [Enter / 1] 停止箇所から再開 (resume)
echo   [2]         1つ前のステージからやり直し (back)
echo   [3]         クリーンして最初から全やり直し (restart)
echo   [4]         仕様書固定でスタブ・テストからやり直し (from_stub)
echo   [5]         仕様書・テスト固定で本実装(06)からやり直し (from_impl)
echo ========================================
set "CHOICE=1"
set /p "CHOICE=番号を入力 [1]: "

if "%WITH_DOCS%"=="0" (
    set /p "DOC_CHOICE=完了後にドキュメントを生成しますか？ [y/N]: "
)
if /i "%DOC_CHOICE%"=="y" set "WITH_DOCS=1"

set "RUN_MODE=resume"
set "SYNC_ARGS=--no-pause"
if "%CHOICE%"=="2" set "RUN_MODE=back"
if "%CHOICE%"=="3" (
    set "RUN_MODE=restart"
    call clean.bat --no-pause
    if errorlevel 1 (
        pause
        exit /b 1
    )
)
if "%CHOICE%"=="4" (
    set "RUN_MODE=from_stub"
    set "SYNC_ARGS=--no-pause --push-output"
)
if "%CHOICE%"=="5" (
    set "RUN_MODE=from_impl"
    set "SYNC_ARGS=--no-pause --push-output"
)

call sync.bat %SYNC_ARGS%
if errorlevel 1 (
    pause
    exit /b 1
)

echo [Run] サンドボックス内で実行します (mode=%RUN_MODE%)...
sbx exec --env-file .env %SANDBOX_NAME% bash -c "tr -d '\r' < %WORK_DIR%/pipeline/run_in_sbx.sh | RUN_MODE=%RUN_MODE% bash"
set RUN_EXIT=%errorlevel%

echo [Collect] 成果物とログを output へ回収します...
if exist "output" rmdir /s /q "output"
sbx cp %SANDBOX_NAME%:%WORK_DIR%/output .

if not "%RUN_EXIT%"=="0" (
    echo [Error] 実行中にエラーが発生しました [exit=%RUN_EXIT%]。
    echo         output\logs\runtime_error.log を確認してください。
    goto :END
)

echo [Done] 完了しました。output フォルダを確認してください。

if "%WITH_DOCS%"=="1" (
    echo [Docs] ドキュメントを生成します...
    call gen_docs.bat
    if errorlevel 1 (
        echo [Warn] ドキュメント生成に失敗しました。
    )
)

:END
pause