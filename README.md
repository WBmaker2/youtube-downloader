# 유튜브 영상 받기

유튜브 주소를 붙여넣고 화질을 고르면 영상을 내 컴퓨터에 저장하는 웹 앱입니다.

**웹 화면: https://wbmaker2.github.io/youtube-downloader/**

GitHub Pages는 화면만 보여 줄 수 있습니다. 그래서 실제 다운로드는 내 컴퓨터에 설치한 앱이 하고, 웹 화면은 그 앱에 연결해 조작합니다. 중간에 다른 다운로드 서버를 거치지 않습니다.

## 설치

Python이나 다른 도구를 따로 설치할 필요가 없습니다. 파일은 [최신 릴리스](https://github.com/WBmaker2/youtube-downloader/releases/latest)에 있습니다.

| 컴퓨터 | 파일 |
| --- | --- |
| Mac, Apple Silicon (M1 이후) | `YoutubeDownloader-mac-apple-silicon.dmg` |
| Mac, Intel | `YoutubeDownloader-mac-intel.dmg` |
| Windows 64비트 | `YoutubeDownloader-windows.exe` |

유료 개발자 인증서로 서명하지 않아 처음 열 때 경고가 나옵니다.

- **Mac:** dmg를 열고 앱을 응용 프로그램 폴더로 옮긴 뒤 더블클릭합니다. 경고 창에서 완료를 누르고, 시스템 설정 > 개인정보 보호 및 보안에서 "그래도 열기"를 누릅니다.
- **Windows:** exe를 더블클릭합니다. "Windows의 PC 보호" 창에서 추가 정보를 누르고 실행을 누릅니다. 켤 때마다 10초 넘게 걸릴 수 있습니다.

## 켜고 끄기

1. 앱을 더블클릭하면 브라우저에 `http://127.0.0.1:8765`가 열립니다. 여기서 바로 써도 되고, 웹 화면에서 **앱에 연결**을 눌러도 됩니다. Safari처럼 웹 화면이 연결되지 않는 브라우저에서는 이 주소를 쓰세요.
2. 화면 오른쪽 위의 **앱 끄기**를 누르면 꺼집니다. 창만 닫으면 앱은 계속 켜져 있고, 앱을 다시 더블클릭하면 화면이 열립니다.
3. 쓰는 중에 앱이 꺼지면 화면 위에 안내가 나옵니다. **앱 켜고 다시 연결**을 누르거나 앱을 직접 더블클릭하면 다시 연결됩니다. 받다가 중단된 영상은 목록의 **다시 받기**로 처음부터 다시 받습니다.

## 알아 둘 점

- 기본 저장 위치는 `다운로드/YouTube`이고 화면에서 바꿀 수 있습니다.
- 주소를 줄바꿈이나 빈칸으로 나눠 한 번에 30개까지 붙여넣을 수 있습니다. 고른 화질이 없는 영상은 그보다 낮은 화질로 받습니다.
- 자막은 SRT 파일로 함께 저장할 수 있습니다. 한국어, 영어 순으로 찾고 없으면 자동 생성 자막을 받습니다.
- 받은 기록은 앱을 다시 켜도 남습니다. 목록에서 지워도 받은 파일은 지워지지 않습니다.
- 1080p 이하는 되도록 대부분의 기기에서 재생되는 MP4(H.264)로 받습니다. 그보다 높은 화질은 VLC가 필요할 수 있습니다.
- 재생목록 전체, 진행 중인 생방송, 비공개, 회원 전용, 연령 제한 영상은 받을 수 없습니다.
- 다운로드 도구(yt-dlp)는 켤 때와 하루에 한 번 새 버전을 확인해 스스로 업데이트합니다. 갑자기 받아지지 않으면 앱을 껐다가 다시 켜세요.
- 앱의 설정, 기록, 로그(`app.log`)는 `~/.youtube-downloader`에 있습니다.
- 앱은 이 컴퓨터에서만 접속할 수 있고, 다른 웹사이트 중에는 `https://wbmaker2.github.io`의 요청만 받습니다. 저장소를 복제해 다른 주소에 배포하려면 `app.py`의 `SITE`를 바꾸세요.
- 직접 올린 영상이나 저작권자가 허락한 영상만 받아 주세요. 유튜브 약관은 허용되지 않은 다운로드를 제한합니다.

## 지우기

앱을 끄고 아래 항목을 지우면 됩니다. 받은 영상은 저장 폴더에 그대로 남습니다.

1. 앱 파일: Mac은 응용 프로그램 폴더의 `YoutubeDownloader`, Windows는 받은 `YoutubeDownloader-windows.exe`
2. 설정, 기록, 업데이트, 캐시가 있는 폴더: Mac은 `~/.youtube-downloader`, Windows는 `%USERPROFILE%\.youtube-downloader`
3. Windows만: 웹 화면의 버튼으로 앱을 켜려고 등록한 주소. 명령 프롬프트에서 아래 명령을 실행하면 지워집니다.

```bat
reg delete HKCU\Software\Classes\youtube-downloader /f
```

v1.0.0 전에 소스에서 켠 적이 있으면 deno 캐시가 Mac은 `~/Library/Caches/deno`, Windows는 `%LOCALAPPDATA%\deno`에 남아 있을 수 있습니다. 다른 프로그램도 쓰는 폴더이니 deno를 쓰는 프로그램이 없을 때만 지우세요.

## 구성

| 파일 | 역할 |
| --- | --- |
| `app.py` | 화면과 다운로드 기능을 잇는 로컬 서버. 앱을 켜고 끄는 일 |
| `downloader.py` | 주소 확인, 화질 목록, 다운로드, 기록 |
| `engine.py` | yt-dlp 불러오기와 업데이트 |
| `desktop.py` | 폴더 선택, 로그처럼 운영체제마다 다른 일 |
| `static/` | 앱과 GitHub Pages가 함께 쓰는 화면. 글꼴은 SUIT(OFL) |
| `packaging/` | 설치 파일 빌드 설정과 점검 |
| `tests/` | 자동 테스트 |

포함된 도구의 라이선스는 [`static/licenses.txt`](static/licenses.txt)에 있습니다.

## 개발자용

Python 3.11 이상에서 `start.command`(Mac)나 `start.bat`(Windows)을 실행하면 소스에서 바로 켜집니다. 필요한 도구는 `~/.youtube-downloader/venv`에 설치됩니다. Mac에서는 [`static/install.sh`](static/install.sh)로 `~/.youtube-downloader/app`에 설치할 수도 있습니다.

```bash
pip install -r packaging/requirements.txt
python -m pytest
pyinstaller packaging/app.spec
```

- `main`에 푸시하면 테스트한 뒤 `static/`을 Pages에 배포합니다.
- 새 버전은 `app.py`의 `RELEASE`를 바꾸고 `v1.2.3` 형식의 태그를 푸시하면 됩니다. 세 가지 파일을 빌드하고 켜 본 뒤 릴리스를 만듭니다.
