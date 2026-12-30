#!/bin/bash
# 더블클릭하면 필요한 도구를 준비하고 앱을 켭니다.
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
VENV="$HOME/.youtube-downloader/venv"

# 첫 설치가 중간에 끊겼으면 pip가 없으므로 이 폴더만 다시 만든다.
if ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
  PY=""
  for c in python3.13 python3.12 python3.14 python3.11 python3; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "Python 3.11 이상이 필요합니다. https://www.python.org/downloads/ 에서 설치한 뒤 다시 실행해 주세요."
    read -r -p "Enter를 누르면 닫힙니다."
    exit 1
  fi
  echo "처음 실행이라 필요한 도구를 설치합니다. 잠시 기다려 주세요."
  "$PY" -m venv --clear "$VENV" || exit 1
fi

# 유튜브가 자주 바뀌므로 켤 때마다 최신 버전을 확인합니다. 실패해도 기존 버전으로 켭니다.
echo "업데이트를 확인합니다."
if ! "$VENV/bin/python" -m pip install -q --disable-pip-version-check -U -r requirements.txt; then
  if ! "$VENV/bin/python" -c 'import yt_dlp' 2>/dev/null; then
    echo "필요한 도구를 설치하지 못했습니다. 인터넷 연결을 확인하고 다시 실행해 주세요."
    read -r -p "Enter를 누르면 닫힙니다."
    exit 1
  fi
  echo "업데이트를 확인하지 못해 설치된 버전으로 켭니다."
fi
exec "$VENV/bin/python" app.py "$@"
