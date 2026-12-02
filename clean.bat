@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set SANDBOX_NAME=vmodel-sbx

echo [1/2] sbx サンドボックスを削除します...
sbx inspect %SANDBOX_NAME% >nul 2>&1
if not errorlevel 1 (
    sbx rm --force %SANDBOX_NAME%
    if errorlevel 1 (
        echo [Error] sbx の削除に失敗しました。
        if /i "%~1" neq "--no-pause" pause
        exit /b 1
    )
) else (
    echo   対象のサンドボックスは存在しません。
)

echo [2/2] output フォルダを削除します...
if exist "output" (
    rmdir /s /q "output"
    if exist "output" (
        echo [Error] output の削除に失敗しました。ファイルが開かれていないか確認してください。
        if /i "%~1" neq "--no-pause" pause
        exit /b 1
    )
) else (
    echo   output フォルダは存在しません。
)

echo.
echo [Done] クリアが完了しました。
if /i "%~1" neq "--no-pause" pause
exit /b 0