"""빌드한 앱을 python, ffmpeg, deno가 없는 환경에서 켜 본다: python packaging/smoke.py <실행 파일> [--youtube]"""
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
            report["app_folder"] = sorted(p.name for p in log.parent.iterdir())
        finally:
            print(json.dumps(report, ensure_ascii=False, indent=1))
            print("--- app.log\n" + (log.read_text("utf-8", "replace")[-4000:] if log.exists() else "(없음)"))
        if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary, "a", encoding="utf-8") as file:
                file.write(f"```json\n{json.dumps(report, ensure_ascii=False, indent=1)}\n```\n")


main()
