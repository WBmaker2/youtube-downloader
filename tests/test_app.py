import hashlib
import http.client
import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
import desktop
import engine as engine_module
from downloader import (TEMP_PREFIX, Downloader, UserError, build_options, friendly_error,
                        parse_video_id, subtitle_language, title_limit, unique_path)
from engine import Engine

ID = "jNQXAC9IVRw"


@pytest.mark.parametrize("url", [
    f"https://www.youtube.com/watch?v={ID}", f"youtube.com/watch?list=PL1&v={ID}&t=3s", f"https://youtu.be/{ID}?si=x",
    f"https://m.youtube.com/shorts/{ID}", f" https://www.youtube.com/live/{ID} ", f"https://music.youtube.com/watch?v={ID}"])
def test_video_urls(url):
    assert parse_video_id(url) == ID


@pytest.mark.parametrize("url", [
    "", "안녕", "file:///etc/passwd", f"https://evil.com/watch?v={ID}", f"https://youtube.com.evil.com/watch?v={ID}",
    f"https://youtube.com@evil.com/watch?v={ID}", "https://www.youtube.com/playlist?list=PL1", "https://www.youtube.com/@channel",
    "https://www.youtube.com/watch?v=short", "https://[bad"])
def test_rejected_urls(url):
    with pytest.raises(UserError):
        parse_video_id(url)


def fmt(w, h, codec="avc1", note="", **kw):
    return {"width": w, "height": h, "vcodec": codec, "acodec": "none", "format_note": note, "filesize": 1000, **kw}


def test_options_are_sorted_and_prefer_h264():
    audio = {"vcodec": "none", "acodec": "mp4a", "ext": "m4a", "filesize": 100}
    options = build_options({"duration": 10, "formats": [
        fmt(640, 360, note="360p"), fmt(3840, 2160, "vp9", "2160p"), fmt(1920, 1080, "vp9", "1080p", filesize=5000),
        fmt(1920, 1080, note="1080p"), audio]})
    assert [o["key"] for o in options] == ["2160", "1080", "360", "audio"]
    assert [o["compatible"] for o in options] == [False, True, True, True]
    assert options[1]["size"] == 1100


def test_portrait_and_ultrawide_labels():
    options = build_options({"formats": [fmt(1080, 1920), fmt(1280, 536, note="720p")]})
    assert [(o["label"], o["res"]) for o in options] == [("1080p", 1080), ("720p", 536)]


def test_unique_path(tmp_path):
    (tmp_path / "a.mp4").touch()
    (tmp_path / "a (2).mp4").touch()
    assert unique_path(tmp_path, "a.mp4").name == "a (3).mp4"


def test_errors_are_korean():
    assert "비공개" in friendly_error(Exception("ERROR: Private video. Sign in"))
    assert "다시 켠" in friendly_error(Exception("weird"))


class Fake(Downloader):
    """네트워크 대신 파일을 바로 만든다."""
    def extract(self, video_id):
        return {"title": "제목", "duration": 5, "live_status": self.live, "formats": [fmt(640, 360, acodec="mp4a")],
                "subtitles": {"en": [], "ko": []}}
    live = "not_live"
    hold = None

    def fetch(self, job, temp):
        if self.hold:
            self.hold.wait(5)
        (temp / "제목 [360p].mp4").write_bytes(b"x" * 10)

    broken_subtitle = False

    def fetch_subtitle(self, job, temp):
        if self.broken_subtitle:
            raise RuntimeError("429")
        (temp / f"subtitle.{job['_language']}.srt").write_text("1")


def wait(dl, job_id):
    for _ in range(200):
        job = next(j for j in dl.list() if j["id"] == job_id)
        if job["status"] not in ("queued", "downloading", "processing"):
            return job
        time.sleep(.02)
    raise AssertionError("timeout")


def test_download_never_overwrites(tmp_path):
    dl = Fake(tmp_path / "새 폴더")
    dl.lookup(ID and f"youtu.be/{ID}")
    names = []
    for _ in range(2):
        job = wait(dl, dl.start(ID, "360")["id"])
        assert job["status"] == "done"
        names.append(job["file"])
    assert names == ["제목 [360p].mp4", "제목 [360p] (2).mp4"]
    assert sorted(p.name for p in dl.folder.iterdir()) == sorted(names)


def test_cancel_duplicate_and_cleanup(tmp_path):
    dl = Fake(tmp_path)
    dl.hold = threading.Event()
    dl.lookup(f"youtu.be/{ID}")
    job = dl.start(ID, "360")
    with pytest.raises(UserError):
        dl.start(ID, "360")
    for _ in range(100):
        if dl.list()[0]["status"] == "downloading":
            break
        time.sleep(.02)
    dl.cancel(job["id"])
    assert dl.list()[0]["status"] == "downloading" and dl.list()[0]["cancelling"]
    dl.hold.set()
    assert wait(dl, job["id"])["status"] == "cancelled"
    dl.stop()
    assert not dl.list()[0]["cancelling"]
    assert list(tmp_path.iterdir()) == []


def test_live_is_rejected(tmp_path):
    dl = Fake(tmp_path)
    dl.live = "is_live"
    with pytest.raises(UserError, match="생방송"):
        dl.lookup(f"youtu.be/{ID}")


def test_leftovers_only(tmp_path):
    (tmp_path / f"{TEMP_PREFIX}abc").mkdir()
    (tmp_path / "내 폴더").mkdir()
    Downloader(tmp_path).clean_leftovers()
    assert [p.name for p in tmp_path.iterdir()] == ["내 폴더"]


@pytest.fixture
def call(tmp_path):
    server = app.make_server(Fake(tmp_path), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request(method, path, body, {"X-App": "youtube-downloader", **(headers or {})})
        res = conn.getresponse()
        return res.status, res.read()
    yield request
    server.shutdown()
    server.server_close()


def test_http(call):
    assert call("GET", "/")[0] == 200
    assert call("GET", "/../app.py")[0] == 404
    status, body = call("POST", "/api/info", json.dumps({"url": f"youtu.be/{ID}"}))
    assert status == 200 and json.loads(body)["title"] == "제목"
    assert call("POST", "/api/jobs", json.dumps({"id": ID, "key": "999"}))[0] == 400
    assert call("POST", "/api/info", "[]")[0] == 400
    assert call("POST", "/api/info", "{bad")[0] == 400


def test_other_sites_are_blocked(call):
    assert call("GET", "/api/state", headers={"Host": "evil.com"})[0] == 403
    assert call("POST", "/api/folder/open", "{}", {"X-App": ""})[0] == 403


def test_subtitle_language():
    assert subtitle_language({"subtitles": {"en-US": [], "ja": [], "ko": []}}) == "ko"
    assert subtitle_language({"subtitles": {"en-US": [], "ja": []}, "automatic_captions": {"ko-orig": []}}) == "en-US"
    assert subtitle_language({"automatic_captions": {"ko": [], "en": [], "en-orig": []}}) == "en-orig"
    assert subtitle_language({}) == ""


@pytest.mark.parametrize("broken", [False, True])
def test_subtitle_never_loses_the_video(tmp_path, broken):
    dl = Fake(tmp_path)
    dl.broken_subtitle = broken
    dl.lookup(f"youtu.be/{ID}")
    job = wait(dl, dl.start(ID, "360", subtitle=True)["id"])
    dl.stop()
    assert job["status"] == "done"
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == (["제목 [360p].mp4"] if broken else ["제목 [360p].ko.srt", "제목 [360p].mp4"])
    assert job["note"] == ("자막은 받지 못함" if broken else "자막 포함")


def test_history_survives_restart_and_can_be_removed(tmp_path):
    history = tmp_path / "설정" / "history.json"
    dl = Fake(tmp_path / "영상", history=history)
    dl.lookup(f"youtu.be/{ID}")
    first, second = (wait(dl, dl.start(ID, "360")["id"]) for _ in range(2))
    dl.stop()

    again = Fake(tmp_path / "영상", history=history)
    assert [j["id"] for j in again.list()] == [second["id"], first["id"]]
    assert again.path_of(first["id"]).name == first["file"]
    again.remove(first["id"])
    assert (tmp_path / "영상" / first["file"]).exists()
    assert len(Fake(tmp_path, history=history).list()) == 1
    again.clear()
    assert Fake(tmp_path, history=history).list() == []
    history.write_text("{깨짐")
    assert Fake(tmp_path, history=history).list() == []


def test_active_jobs_stay_in_the_list(tmp_path):
    dl = Fake(tmp_path)
    dl.hold = threading.Event()
    dl.lookup(f"youtu.be/{ID}")
    active = dl.start(ID, "360")["id"]
    dl.clear()
    with pytest.raises(UserError):
        dl.remove(active)
    assert [j["id"] for j in dl.list()] == [active]
    dl.hold.set()
    dl.stop()


def test_only_our_site_may_connect(tmp_path):
    server = app.make_server(Fake(tmp_path), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def request(method, path, origin, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request(method, path, "{}" if method == "POST" else None, {"Origin": origin, **headers})
        res = conn.getresponse()
        res.read()
        assert res.getheader("Vary") == "Origin"
        return res.status, res.getheader("Access-Control-Allow-Origin")
    key = {"X-App": "youtube-downloader"}
    assert request("OPTIONS", "/api/info", app.SITE) == (204, app.SITE)
    assert request("GET", "/api/state", app.SITE) == (200, app.SITE)
    assert request("POST", "/api/jobs/clear", app.SITE, **key) == (200, app.SITE)
    assert request("POST", "/api/jobs/clear", app.SITE) == (403, app.SITE)
    assert request("POST", "/api/jobs/clear", f"http://127.0.0.1:{server.server_port}", **key) == (200, None)
    for origin in ("https://evil.com", "null", app.SITE + ".evil.com", "http://wbmaker2.github.io"):
        assert request("OPTIONS", "/api/info", origin) == (403, None)
        assert request("GET", "/api/state", origin) == (403, None)
        assert request("POST", "/api/jobs/clear", origin, **key) == (403, None)
    server.shutdown()
    server.server_close()


def test_page_and_app_agree():
    script = (app.STATIC / "app.js").read_text("utf-8")
    assert f"const VERSION = {app.API_VERSION};" in script
    for name in app.FILES.values():
        assert (app.STATIC / name).is_file()


def wheel(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return data.getvalue()


NEW = "2999.01.02"
GOOD = """
class YoutubeDL:
    def __init__(self, options): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def get_info_extractor(self, name): pass
"""


@pytest.fixture
def pypi(monkeypatch):
    """PyPI 대신 가짜 wheel을 돌려준다."""
    site = {}

    def publish(code, digest=None):
        packages = {"yt-dlp": (NEW, {"yt_dlp/__init__.py": code, "evil.py": "x"}), "yt-dlp-ejs": ("9.9", {"yt_dlp_ejs/__init__.py": ""})}
        for name, (version, files) in packages.items():
            data, url = wheel(files), f"https://files.pythonhosted.org/{name}.whl"
            page = {"info": {"version": version, "requires_python": ">=3.10",
                             "requires_dist": ['yt-dlp-ejs==9.9; extra == "default"']},
                    "urls": [{"packagetype": "bdist_wheel", "filename": f"{name}-py3-none-any.whl", "url": url,
                              "digests": {"sha256": digest or hashlib.sha256(data).hexdigest()}}]}
            site[url] = data
            site[f"https://pypi.org/pypi/{name}/json" if name == "yt-dlp" else f"https://pypi.org/pypi/{name}/9.9/json"] = json.dumps(page).encode()
    monkeypatch.setattr(engine_module, "fetch", lambda url, limit=0: site[url])
    yield publish
    Engine()._load(None)  # 다음 테스트는 원래 yt-dlp를 쓴다.


def test_update_waits_until_idle_and_survives_restart(tmp_path, pypi):
    pypi(GOOD)
    engine = Engine(tmp_path)
    with engine.use() as old:
        assert engine.check() == NEW
        with engine.use() as same:
            assert same is old
    with engine.use() as new:
        assert Path(new.__file__).is_relative_to(tmp_path) and engine.version == NEW
    assert engine.check() is None
    assert not (tmp_path / NEW / "evil.py").exists()
    (tmp_path / "2001.01.01").mkdir()
    again = Engine(tmp_path)
    again.clean()
    assert again.version == NEW
    assert sorted(p.name for p in tmp_path.iterdir()) == [NEW, "current.json"]


def test_broken_update_falls_back(tmp_path, pypi):
    pypi("raise RuntimeError('broken')")
    engine = Engine(tmp_path)
    engine.check()
    with engine.use() as module:
        assert engine.version == engine.bundled and not Path(module.__file__).is_relative_to(tmp_path)
    assert engine.check() is None  # 같은 버전을 되풀이해서 받지 않는다.


def test_update_rejects_wrong_hash(tmp_path, pypi):
    pypi(GOOD, digest="0" * 64)
    engine = Engine(tmp_path)
    with pytest.raises(ValueError, match="sha256"):
        engine.check()
    assert engine.pending is None and list(tmp_path.iterdir()) == []


def test_quit_and_second_start(tmp_path, monkeypatch):
    server = app.make_server(Fake(tmp_path), 0)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    assert app.already_running(port)
    monkeypatch.setattr(app, "ask", lambda port, path, post=False: {"release": "0.1", "jobs": [{"status": "downloading"}]})
    assert app.already_running(port)  # 받는 중이면 예전 버전도 끄지 않는다.
    monkeypatch.undo()
    monkeypatch.setattr(app, "RELEASE", "9.9.9")
    server.downloader.engine.version = "x"
    real = app.ask
    monkeypatch.setattr(app, "ask", lambda p, path, post=False: (real(p, path, post) or None) and {**real(p, path, post), "release": "1.0.0"}
                        if path == "state" else real(p, path, post))
    closer = threading.Thread(target=lambda: (thread.join(), server.server_close()))
    closer.start()
    assert not app.already_running(port)  # 다른 버전이 쉬고 있으면 끄고 새로 켠다.
    closer.join(5)
    assert not thread.is_alive()


def test_other_program_on_the_port_is_left_alone(tmp_path):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[1]")

        def log_message(self, *args): pass
    other = HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    assert app.ask(other.server_port, "state") is None
    with pytest.raises(OSError):
        app.make_server(Fake(tmp_path), other.server_port)
    other.shutdown()
    other.server_close()


def test_log_is_limited(tmp_path):
    log = desktop.LogFile(tmp_path / "app.log", limit=50)
    for _ in range(20):
        print("열 글자쯤 되는 줄", file=log)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app.log", "app.old.log"]
    assert all(p.stat().st_size < 120 for p in tmp_path.iterdir())


@pytest.mark.skipif(not desktop.WINDOWS, reason="Windows에서만")
def test_windows_folder_script(monkeypatch, tmp_path):
    check = desktop.WINDOWS_FOLDER_SCRIPT.replace("$dialog.ShowDialog($owner)", "[System.Windows.Forms.DialogResult]::OK")
    check = check.replace("$dialog.SelectedPath", "'C:\\영상 폴더'")
    monkeypatch.setattr(desktop, "WINDOWS_FOLDER_SCRIPT", check)
    assert desktop.choose_folder() == Path("C:\\영상 폴더")


@pytest.mark.skipif(not desktop.WINDOWS, reason="Windows에서만")
def test_windows_folder_dialog_is_on_top():
    """진짜 선택 창을 띄워, 맨 앞에 뜨고 한글 안내가 보이는지 확인한 뒤 닫는다."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    def text(window, read):
        buffer = ctypes.create_unicode_buffer(500)
        read(window, buffer, 500)
        return buffer.value

    def children(window):
        found = []
        user32.EnumChildWindows(window, callback(lambda child, _: found.append(text(child, user32.GetWindowTextW)) or True), 0)
        return found

    def dialogs():
        found = []

        def check(window, _):
            if user32.IsWindowVisible(window) and text(window, user32.GetClassNameW) == "#32770" and desktop.PROMPT in children(window):
                found.append(window)
            return True
        user32.EnumWindows(callback(check), 0)
        return found

    result = []
    thread = threading.Thread(target=lambda: result.append(desktop.choose_folder()), daemon=True)
    thread.start()
    deadline = time.time() + 40
    while not (windows := dialogs()) and thread.is_alive() and time.time() < deadline:
        time.sleep(.2)
    assert windows, result
    on_top = user32.GetWindowLongW(windows[0], -20) & 0x8  # GWL_EXSTYLE, WS_EX_TOPMOST
    user32.PostMessageW(windows[0], 0x10, 0, 0)  # WM_CLOSE
    thread.join(20)
    assert on_top
    assert result == [None]


def test_long_titles_fit_windows_paths():
    tail = " [1080p].f137.mp4.part-Frag123.part"
    for folder in ("C:\\Users\\hong\\Downloads\\YouTube", "D:\\" + "a" * 120):
        temp = Path(f"{folder}\\{TEMP_PREFIX}12345678")
        assert len(f"{temp}\\") + title_limit(temp, windows=True) + len(tail) < 260
    assert title_limit(temp, windows=False) == 170


@pytest.mark.skipif(desktop.WINDOWS, reason="Mac용 실행 파일")
def test_start_command_repairs_interrupted_install(tmp_path):
    venv = tmp_path / ".youtube-downloader/venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)  # 설치가 끊긴 상태
    (venv / "leftover").touch()
    (tmp_path / "app").mkdir()
    script = tmp_path / "app/start.command"
    script.write_bytes((Path(app.__file__).parent / "start.command").read_bytes())
    (tmp_path / "app/requirements.txt").write_text("")
    (tmp_path / "app/app.py").write_text("print('started')")
    (tmp_path / "other").touch()
    env = {**os.environ, "HOME": str(tmp_path)}
    done = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
    assert done.stdout.strip().endswith("started"), done.stdout + done.stderr
    assert not (venv / "leftover").exists() and (tmp_path / "other").exists()


def test_interrupted_download_can_be_retried(tmp_path):
    history, folder = tmp_path / "history.json", tmp_path / "영상"
    dl = Fake(folder, history=history)
    dl.lookup("https://youtu.be/dQw4w9WgXcQ")
    dl.pool.submit = lambda *args: None  # 받기 시작한 채로 앱이 갑자기 꺼진 상태
    job = dl.start("dQw4w9WgXcQ", "360", subtitle=True)
    again = Fake(folder, history=history)
    [left] = again.list()
    assert (left["id"], left["status"], left["error"]) == (job["id"], "error", "앱이 꺼져 중단됨")
    assert (left["video"], left["key"], left["subtitle"]) == ("dQw4w9WgXcQ", "360", True)
    with pytest.raises(UserError, match="^영상 정보를 다시 불러온 뒤"):  # static/app.js가 이 말로 알아본다.
        again.start("dQw4w9WgXcQ", "360")
    assert "영상 정보를 다시 불러온 뒤" in (app.STATIC / "app.js").read_text("utf-8")
    again.remove(left["id"])
    assert Fake(folder, history=history).list() == []


@pytest.mark.parametrize("arguments", [
    ["--from-link"],
    ["--from-link", "youtube-downloader://open"],
    ["--from-link", "youtube-downloader://open", "--port", "9999", "--folder", "evil", "--self-test", "evil"],
    ["youtube-downloader://open?folder=/evil&port=1"],
    ["--port", "9999", "YouTube-Downloader:x", "--folder", "evil"],
])
def test_link_can_only_open_the_app(arguments):
    args = app.read_arguments(arguments)
    assert (args.port, args.folder, args.self_test, args.server, args.no_browser) == (app.PORT, None, None, False, True)


def test_ordinary_arguments_still_work():
    args = app.read_arguments(["--port", "9999", "--folder", "x"])
    assert (args.port, args.folder, args.no_browser) == (9999, Path("x"), False)


def test_start_never_waits_for_dns(tmp_path, monkeypatch):
    def slow(*args):
        raise AssertionError("DNS에 물었습니다")
    for name in ("getfqdn", "gethostbyaddr"):
        monkeypatch.setattr(app.http.client.socket, name, slow)
    server = app.make_server(Fake(tmp_path), 0)
    assert server.server_port == server.server_address[1] > 0
    server.server_close()


@pytest.mark.parametrize("code, alerts", [(0, 0), (app.PORT_TAKEN, 0), (1, 1)])
def test_launcher_ends_with_the_app(monkeypatch, code, alerts):
    class Ended:
        def __init__(self, *args, **options): pass
        def poll(self): return code
    shown = []
    monkeypatch.setattr(app.subprocess, "Popen", Ended)
    monkeypatch.setattr(app, "alert", shown.append)
    monkeypatch.setattr(app, "open_browser", lambda url: pytest.fail("꺼진 앱의 화면을 열었습니다"))
    started = time.monotonic()
    app.start_in_background(app.read_arguments(["--port", "1"]), "")
    assert time.monotonic() - started < 5 and len(shown) == alerts


def test_waiting_page_is_noticed(tmp_path):
    server = app.make_server(Fake(tmp_path), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    assert not app.page_is_waiting(port, .3)  # 앱끼리 묻는 것은 화면으로 치지 않는다.
    conn = http.client.HTTPConnection("127.0.0.1", port)
    conn.request("GET", "/api/state", headers={"Sec-Fetch-Mode": "cors"})
    conn.getresponse().read()
    assert app.page_is_waiting(port, .3)
    server.shutdown()
    server.server_close()


def test_link_name_agrees_everywhere():
    root = Path(app.__file__).parent
    assert f'"{desktop.LINK}://open"' in (root / "static/app.js").read_text("utf-8")
    assert f'"CFBundleURLSchemes": ["{desktop.LINK}"]' in (root / "packaging/app.spec").read_text("utf-8")


@pytest.mark.skipif(not desktop.WINDOWS, reason="Windows에서만")
def test_windows_link_registration(monkeypatch):
    import winreg
    monkeypatch.setattr(desktop, "LINK", "youtube-downloader-test")
    base = r"Software\Classes\youtube-downloader-test"
    try:
        for program in ("C:\\옛 폴더\\a.exe", "C:\\새 폴더\\a.exe"):
            desktop.register_link(program)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as key:
                assert winreg.QueryValueEx(key, "URL Protocol")[0] == ""
                assert winreg.QueryValue(key, r"shell\open\command") == f'"{program}" --from-link'
    finally:
        for path in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, base + path)
