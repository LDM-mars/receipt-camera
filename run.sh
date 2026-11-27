#!/usr/bin/env bash
# 영수증 사진기 실행 (리눅스·오드로이드). 예) ./run.sh --kiosk
cd "$(dirname "$0")" || exit 1
if ! python3 -c "import PIL" 2>/dev/null; then
  echo "[오류] Pillow가 없어요. 설치: sudo apt install python3-pil"
  exit 1
fi
exec python3 run.py "$@"
