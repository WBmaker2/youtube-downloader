"""운영체제마다 다른 일: 폴더 선택, 파일 보기, 알림 창, 로그, 묶인 도구 찾기, 자체 점검."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)  # 설치 파일로 묶여 실행 중인지
HERE = Path(__file__).resolve().parent
MAC, WINDOWS = sys.platform == "darwin", os.name == "nt"
NO_WINDOW = {"creationflags": 0x08000000} if WINDOWS else {}
TITLE = "유튜브 영상 받기"
LINK = "youtube-downloader"  # 웹 화면의 버튼이 앱을 켤 때 여는 전용 주소. packaging/app.spec에도 있다.
PROMPT = "영상을 저장할 폴더를 선택하세요"
# 브라우저 뒤에 숨지 않도록, 보이지 않는 맨 앞 창을 실제로 띄우고 그 창을 부모로 둔다.
WINDOWS_FOLDER_SCRIPT = f"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form -Property @{{
    TopMost = $true; ShowInTaskbar = $false; Opacity = 0; FormBorderStyle = 'None'; StartPosition = 'CenterScreen'; Width = 1; Height = 1
}}
$owner.Show()
$owner.Activate()
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '{PROMPT}'
$dialog.ShowNewFolderButton = $true
if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {{ [Console]::Write($dialog.SelectedPath) }}
$owner.Close()
"""


def tool(name: str) -> str | None:
    """앱에 함께 묶은 ffmpeg나 deno의 위치. 묶이지 않았으면 None."""
    path = HERE / "tools" / (name + (".exe" if WINDOWS else ""))
    return str(path) if path.is_file() else None


def find_ffmpeg() -> str | None:
    if path := tool("ffmpeg"):
        return path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None  # yt-dlp가 컴퓨터에 설치된 ffmpeg를 찾는다.


def choose_folder() -> Path | None:
    """폴더 선택 창을 띄운다. 취소하면 None."""
    if WINDOWS:
        # 한글이 코드 페이지에 따라 깨지지 않도록 UTF-16으로 묶어 넘긴다.
        script = base64.b64encode(WINDOWS_FOLDER_SCRIPT.encode("utf-16-le")).decode()
        command = ["powershell", "-NoProfile", "-STA", "-EncodedCommand", script]
    else:
        command = ["osascript", "-e", f'tell application "System Events"\nactivate\n'
                                      f'POSIX path of (choose folder with prompt "{PROMPT}")\nend tell']
    result = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, **NO_WINDOW)
    if result.returncode:
        if b"-128" in result.stderr:
            return None
        raise OSError("folder dialog failed: " + result.stderr.decode("utf-8", "replace")[:300])
    text = result.stdout.decode("utf-8").strip()
    return Path(text) if text else None


def open_path(path: Path, select: bool = False) -> None:
    if MAC:
        subprocess.Popen(["open", "-R", str(path)] if select else ["open", str(path)])
    elif WINDOWS:
        if select:
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path.parent if select else path)])


def opened_by_link(arguments: list[str]) -> bool:
    """전용 주소로 켜졌는지. Windows는 등록해 둔 옵션이 맨 앞에 온다. Mac은 주소를 인자로 주지 않아 알 수 없다."""
    return arguments[:1] == ["--from-link"] or any(a.lower().startswith(LINK + ":") for a in arguments)


def register_link(program: str = sys.executable) -> None:
    """Windows에 전용 주소를 등록한다. 앱을 옮겼으면 새 위치로 바뀐다. Mac은 앱의 Info.plist에 적혀 있다."""
    if not WINDOWS:
        return
    import winreg
    # 주소를 넘겨받는 %1을 일부러 넣지 않는다. 앱은 켜지기만 하고 주소의 내용은 쓰지 않는다.
    values = [("", "", "URL:YoutubeDownloader"), ("", "URL Protocol", ""),
              (r"\shell\open\command", "", f'"{program}" --from-link')]
    try:
        for path, name, value in values:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{LINK}{path}") as key:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    except OSError as error:
        print(f"[전용 주소 등록 오류] {error}", flush=True)


def open_browser(url: str) -> None:
    if MAC:
        subprocess.Popen(["open", url])
    else:
        webbrowser.open(url)


def alert(message: str) -> None:
    """터미널이 없는 앱에서 켜지 못한 까닭을 알린다."""
    print(message, flush=True)
    if not FROZEN:
        return
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x30)
    elif MAC:
        subprocess.run(["osascript", "-e", "on run argv", "-e", "display alert (item 1 of argv) message (item 2 of argv)",
                        "-e", "end run", TITLE, message], capture_output=True)


class LogFile:
    """터미널이 없는 앱의 출력을 파일에 남긴다. 1MB가 넘으면 예전 것 하나만 두고 새로 쓴다."""
    encoding = "utf-8"

    def __init__(self, path: Path, limit: int = 1_000_000):
        self.path, self.limit = path, limit

    def write(self, text: str) -> int:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self.limit:
                self.path.replace(self.path.with_suffix(".old.log"))
            with self.path.open("a", encoding="utf-8", errors="replace") as file:
                file.write(text)
        except OSError:
            pass
        return len(text)

    def flush(self) -> None: pass

    def isatty(self) -> bool: return False


def self_test(folder: Path, engine) -> dict:
    """묶인 도구가 실제로 도는지 본다. 빌드한 파일을 확인할 때만 쓴다."""
    folder.mkdir(parents=True, exist_ok=True)
    ffmpeg, deno = find_ffmpeg(), tool("deno")

    def run(*command: str) -> str:
        done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=120, **NO_WINDOW)
        if done.returncode:
            raise RuntimeError(done.stderr.decode("utf-8", "replace")[-500:])
        return (done.stdout + done.stderr).decode("utf-8", "replace")
    script = folder / "deno.js"
    script.write_text("console.log('deno ' + (6 * 7))", "utf-8")
    result = {"ffmpeg": ffmpeg, "ffmpeg_version": run(ffmpeg, "-version").splitlines()[0],
              "deno": deno, "deno_output": run(deno, "run", "--no-config", str(script)).strip(),
              "path_has": [n for n in ("python", "python3", "ffmpeg", "deno", "node") if shutil.which(n)]}
    video, audio, merged = (str(folder / n) for n in ("sample.f1.mp4", "sample.f2.m4a", "sample.mp4"))
    run(ffmpeg, "-y", "-f", "lavfi", "-i", "testsrc=d=2:s=320x240:r=15", "-c:v", "libx264", "-pix_fmt", "yuv420p", video)
    run(ffmpeg, "-y", "-f", "lavfi", "-i", "sine=d=2", "-c:a", "aac", audio)

    def convert(module) -> None:
        Path(merged).unlink(missing_ok=True)  # Windows는 이미 있는 파일 위로 이름을 바꾸지 못한다.
        with module.YoutubeDL({"quiet": True, "ffmpeg_location": ffmpeg}) as ydl:
            merger = module.postprocessor.FFmpegMergerPP(ydl)
            merger.run({"filepath": merged, "__files_to_merge": [video, audio],
                        "requested_formats": [{"vcodec": "h264", "acodec": "none", "protocol": "https", "filepath": video},
                                              {"vcodec": "none", "acodec": "aac", "protocol": "https", "filepath": audio}]})
            extractor = module.postprocessor.FFmpegExtractAudioPP(ydl, preferredcodec="mp3", preferredquality="192")
            extractor.run({"filepath": audio, "ext": "m4a"})
    with engine.use() as module:
        result["bundled"] = [engine.version, module.__file__]
        convert(module)
    probe = subprocess.run([ffmpeg, "-hide_banner", "-i", merged, "-i", str(folder / "sample.f2.mp3")],
                           capture_output=True, stdin=subprocess.DEVNULL, **NO_WINDOW)
    result["streams"] = [line.strip()[:110] for line in probe.stderr.decode("utf-8", "replace").splitlines() if "Stream #" in line]
    # PyPI에서 받은 yt-dlp도 묶인 파이썬 안에서 도는지 본다.
    engine.check(force=True)
    with engine.use() as module:
        result["updated"] = [engine.version, module.__file__]
        convert(module)
    (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), "utf-8")
    return result
