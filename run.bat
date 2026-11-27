@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ---- Python 찾기 (py 런처 → python) ----
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -c "import sys" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [오류] Python 3가 설치되어 있지 않아요.
  echo   https://www.python.org/downloads/ 에서 받아 설치하세요.
  echo   설치 첫 화면에서 "Add python.exe to PATH"를 꼭 체크하세요.
  pause
  exit /b 1
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"
if errorlevel 1 (
  echo [오류] Python 3.8 이상이 필요해요. python.org에서 새 버전을 설치하세요.
  pause
  exit /b 1
)

rem ---- 처음 한 번 Pillow 설치 ----
%PY% -c "import PIL" >nul 2>nul
if errorlevel 1 (
  echo 처음 실행이라 Pillow를 설치해요. 인터넷 연결이 필요해요...
  %PY% -m pip install --user Pillow
  if errorlevel 1 (
    echo [오류] Pillow 설치에 실패했어요. 인터넷 연결을 확인하고 다시 실행하세요.
    pause
    exit /b 1
  )
)

%PY% run.py %*
pause
