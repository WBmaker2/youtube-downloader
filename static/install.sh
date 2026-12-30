#!/bin/bash
# 유튜브 영상 받기를 ~/.youtube-downloader/app 에 설치하고 켭니다.
set -euo pipefail

main() {
  local site="https://wbmaker2.github.io/youtube-downloader"
  local home="$HOME/.youtube-downloader"
  local launcher="$HOME/Desktop/유튜브 영상 받기.command"
  local work
  if [ "$(uname)" != "Darwin" ]; then
    echo "이 설치 명령은 Mac에서만 쓸 수 있습니다."
    exit 1
  fi

  mkdir -p "$home" "$HOME/Desktop"
  work="$(mktemp -d "$home/install.XXXXXX")"
  echo "앱을 내려받습니다."
  if ! curl -fsSL "$site/youtube-downloader.zip" -o "$work/app.zip" || ! unzip -q "$work/app.zip" -d "$work"; then
    rm -rf "$work"
    echo "앱을 내려받지 못했습니다. 인터넷 연결을 확인하고 다시 실행해 주세요."
    exit 1
  fi
  rm -rf "$home/app"
  mv "$work/youtube-downloader" "$home/app"
  rm -rf "$work"
  chmod +x "$home/app/start.command"

  printf '#!/bin/bash\nexec "$HOME/.youtube-downloader/app/start.command"\n' > "$launcher"
  chmod +x "$launcher"
  echo "설치했습니다. 다음부터는 바탕화면의 '유튜브 영상 받기.command'를 더블클릭하세요."
  exec "$home/app/start.command" < /dev/null
}

main
