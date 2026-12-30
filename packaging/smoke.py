"""빌드한 앱을 python, ffmpeg, deno가 없는 환경에서 켜 본다: python packaging/smoke.py <실행 파일> [--youtube] [--link]

--link는 전용 주소를 이 컴퓨터에 등록하고 앱을 기본 포트로 켠다. 빌드 러너에서만 쓴다."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 8791
BASE = f"http://127.0.0.1:{PORT}"
WINDOWS = os.name == "nt"


def call(path, data=None, timeout=60):
    request = urllib.request.Request(BASE + path, None if data is None else json.dumps(data).encode(),
                                     {"X-App": "youtube-downloader"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def state():
    try:
        return json.loads(call("/api/state", timeout=3))
    except (OSError, ValueError):
        return None


def wait(check, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(.3)
    raise SystemExit(f"TIMEOUT: {check}")


def youtube():
    """받을 수 있으면 받아 본다. 러너의 IP가 막힐 수 있어 실패해도 빌드는 통과시킨다."""
    try:
        video = json.loads(call("/api/info", {"url": "https://youtu.be/jNQXAC9IVRw"}, 90))
        for key in (video["options"][0]["key"], "audio"):
            call("/api/jobs", {"id": video["id"], "key": key, "subtitle": key != "audio"})
        end = time.monotonic() + 60
        while time.monotonic() < end and any(j["status"] in ("queued", "downloading", "processing") for j in state()["jobs"]):
            time.sleep(1)
        return [[j["status"], j["file"], j["size"], j["note"], j["error"]] for j in state()["jobs"]]
    except urllib.error.HTTPError as error:
        return "막힘: " + json.loads(error.read())["error"]
    except Exception as error:
        return f"실패: {error}"


def link(program, env):
    """전용 주소로 앱이 켜지고, 주소에 섞인 옵션은 무시하는지 본다."""
    global BASE
    BASE = "http://127.0.0.1:8765"
    result = {}
    if WINDOWS:
        import winreg
        process = subprocess.Popen([program, "--no-browser"], env=env)
        wait(state, 90)
        call("/api/quit", {})
        process.wait(40)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\youtube-downloader") as key:
            assert winreg.QueryValueEx(key, "URL Protocol")[0] == ""
            result["command"] = winreg.QueryValue(key, r"shell\open\command")
        assert result["command"] == f'"{program}" --from-link', result
        launch = os.startfile
    else:
        # macOS는 임시 폴더에 있는 앱을 전용 주소의 후보로 삼지 않으므로 사용자처럼 옮겨 놓고 켠다.
        installed = Path.home() / "Applications/YoutubeDownloader.app"
        subprocess.run(["ditto", program.split("/Contents/")[0], str(installed)], check=True)
        subprocess.run(["/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister",
                        "-f", str(installed)], check=True)
        # 새로 복사한 앱은 처음 켤 때 macOS가 검사하느라 오래 걸릴 수 있다. 사용자도 처음에는 직접 켠다.
        started = time.monotonic()
        subprocess.run(["open", str(installed), "--args", "--no-browser"], check=True)
        wait(state, 120)
        result["first_seconds"] = round(time.monotonic() - started, 1)
        call("/api/quit", {})
        wait(lambda: state() is None, 20)
        time.sleep(3)
        launch = lambda url: subprocess.run(["open", url], check=True)
    for url in ("youtube-downloader://open", 'youtube-downloader://open" --port 9999 --folder evil'):
        launch(url if WINDOWS else url.replace('"', "%22").replace(" ", "%20"))
        started = time.monotonic()
        now = wait(state, 90)
        result.setdefault("seconds", []).append(round(time.monotonic() - started, 1))
        assert "evil" not in now["folder"] and result["seconds"][-1] < 30, (now, result)
        call("/api/quit", {})
        wait(lambda: state() is None, 20)
        time.sleep(3)
    return result


def main():
    program = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        temp = Path(temp).resolve()
        root = os.environ.get("SystemRoot", "")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "PATH", "VIRTUAL"))}
        env |= {"HOME": str(temp / "home"), "USERPROFILE": str(temp / "home"),
                "PATH": rf"{root}\System32;{root}" if WINDOWS else "/bin:/usr/sbin:/sbin"}
        (temp / "home").mkdir()
        log = temp / "home/.youtube-downloader/app.log"
        report = {}
        try:
            subprocess.run([program, "--self-test", str(temp / "test")], env=env, check=True, timeout=240)
            report = json.loads((temp / "test/result.json").read_text("utf-8"))
            assert not report["path_has"], report["path_has"]
            assert report["deno_output"] == "deno 42"
            assert [s.split(": ")[1] for s in report["streams"]] == ["Video", "Audio", "Audio"], report["streams"]
            assert str(temp) in report["updated"][1] and str(temp) not in report["bundled"][1], report

            started = time.monotonic()
            options = ["--port", str(PORT), "--no-browser", "--folder", str(temp / "영상")]
            process = subprocess.Popen([program, *options], env=env)
            now = wait(state, 90)
            report["start_seconds"] = round(time.monotonic() - started, 1)
            assert report["start_seconds"] < 30, report  # 화면은 앱이 켜지기를 30초까지 기다린다.
            report["engine"] = now["engine"]
            assert now["canChoose"]
            for path in ("/", "/app.js", "/style.css", "/SUIT-Variable.woff2", "/icon.svg"):
                assert call(path)
            licenses = call("/licenses.txt").decode()
            assert "GNU GENERAL PUBLIC LICENSE" in licenses and "PYTHON SOFTWARE FOUNDATION" in licenses.upper()
            subprocess.run([program, *options], env=env, check=True, timeout=60)  # 두 번째는 새로 켜지지 않고 끝난다.
            assert state()
            if "--youtube" in sys.argv:
                report["youtube"] = youtube()
            call("/api/quit", {})
            wait(lambda: state() is None, 20)
            process.wait(30)
            wait(lambda: "앱을 껐습니다" in log.read_text("utf-8"), 20)
            report["quit"] = "ok"
            if "--link" in sys.argv:
                report["link"] = link(program, env)
            report["app_folder"] = sorted(p.name for p in log.parent.iterdir())
        finally:
            print(json.dumps(report, ensure_ascii=False, indent=1))
            print("--- app.log\n" + (log.read_text("utf-8", "replace")[-4000:] if log.exists() else "(없음)"))
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as file:
                file.write(f"```json\n{json.dumps(report, ensure_ascii=False, indent=1)}\n```\n")


main()
