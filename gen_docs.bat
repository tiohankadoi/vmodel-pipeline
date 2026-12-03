@echo off
setlocal

set "IMAGE_NAME=vmodel-docgen:local"
set "SPECS_DIR=%CD%\output\specs"
set "DOCS_DIR=%CD%\output\docs"

if not exist "%SPECS_DIR%" (
    echo [ERROR] Specs directory not found: "%SPECS_DIR%"
    exit /b 1
)

echo [1/3] Checking Docker image...
docker image inspect "%IMAGE_NAME%" > nul 2>&1
if errorlevel 1 (
    echo       Building image for the first time...
    docker build -t "%IMAGE_NAME%" -f "%CD%\doc_gen\Dockerfile" "%CD%\doc_gen"
    if errorlevel 1 (
        echo [ERROR] Failed to build Docker image.
        exit /b 1
    )
)

echo [2/3] Cleaning output dir and running disposable container...
if exist "%DOCS_DIR%" rmdir /s /q "%DOCS_DIR%"
mkdir "%DOCS_DIR%"

docker run --rm ^
    --network none ^
    -e PYTHONDONTWRITEBYTECODE=1 ^
    -e TZ=Asia/Tokyo ^
    -v "%CD%\doc_gen:/work/doc_gen:ro" ^
    -v "%CD%\input:/work/input:ro" ^
    -v "%SPECS_DIR%:/work/output/specs:ro" ^
    -v "%DOCS_DIR%:/work/output/docs" ^
    -w /work ^
    "%IMAGE_NAME%" ^
    python -m doc_gen.cli --req input/req.yaml --specs output/specs --out output/docs

if errorlevel 1 (
    echo [ERROR] Failed to generate docs. Container has been removed.
    exit /b 1
)

echo [3/3] Done. Disposable container has been removed.
echo       Output: "%DOCS_DIR%\INDEX.md"
endlocal