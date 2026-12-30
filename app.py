"""내 컴퓨터에서만 열리는 유튜브 다운로드 웹 앱."""
from __future__ import annotations

import argparse
import http.client
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

from desktop import (FROZEN, MAC, WINDOWS, LogFile, alert, choose_folder, find_ffmpeg, open_browser,
                     open_path, opened_by_link, register_link, self_test)
from downloader import ACTIVE, Downloader, UserError, friendly_error
from engine import Engine

STATIC = Path(__file__).resolve().parent / "static"
CONFIG = Path.home() / ".youtube-downloader" / "config.json"
HISTORY = CONFIG.with_name("history.json")
LOG = CONFIG.with_name("app.log")
ENGINE = CONFIG.with_name("engine")
DENO = CONFIG.with_name("deno")
DEFAULT_FOLDER = Path.home() / "Downloads" / "YouTube"
SITE = "https://wbmaker2.github.io"  # 다른 사이트 중 이곳의 화면만 앱에 연결할 수 있다.
RELEASE = "1.2.0"
PORT = 8765
PORT_TAKEN = 3  # 다른 프로그램이 포트를 쓰고 있어 끝냈다는 종료 코드
API_VERSION = 3  # 화면과 앱이 주고받는 내용이 바뀌면 static/app.js의 VERSION과 함께 올린다.
FILES = {"/licenses.txt": "licenses.txt", "/manifest.webmanifest": "manifest.webmanifest", "/icon.svg": "icon.svg", "/": "index.html", "/style.css": "style.css", "/app.js": "app.js", "/SUIT-Variable.woff2": "SUIT-Variable.woff2", "/example.svg": "example.svg"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; manifest-src 'self'; "
       "img-src 'self' https://i.ytimg.com; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def load_folder() -> Path:
    try:
        return Path(json.loads(CONFIG.read_text("utf-8"))["folder"])
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_FOLDER


def save_folder(folder: Path) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"folder": str(folder)}, ensure_ascii=False), "utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "YoutubeDownloader"

    @property
    def dl(self) -> Downloader:
        return self.server.downloader

    def log_message(self, *args): pass

    def reply(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.allow_site()
        self.end_headers()
        self.wfile.write(body)

    def allow_site(self) -> None:
        self.send_header("Vary", "Origin")
        if self.headers.get("Origin") == SITE:
            self.send_header("Access-Control-Allow-Origin", SITE)

    def json(self, data, status: int = 200) -> None:
        self.reply(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def allowed(self) -> bool:
        """다른 웹사이트가 이 앱에 몰래 명령을 보내지 못하게 막는다."""
        port = self.server.server_port
        ok = self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")
        ok = ok and self.headers.get("Origin") in (None, SITE, f"http://127.0.0.1:{port}", f"http://localhost:{port}")
        if ok and self.command == "POST":
            ok = self.headers.get("X-App") == "youtube-downloader"
        if not ok:
            self.json({"error": "허용되지 않은 요청입니다."}, 403)
        return ok

    def state(self) -> dict:
        return {"app": "youtube-downloader", "version": API_VERSION, "release": RELEASE,
                "engine": self.dl.engine.version, "folder": str(self.dl.folder),
                "canChoose": MAC or WINDOWS, "page": time.monotonic() - self.server.page_seen < 10,
                "jobs": self.dl.list()}

    def do_OPTIONS(self) -> None:
        """웹 화면이 요청을 보내기 전에 브라우저가 허용 여부를 묻는 단계."""
        if not self.allowed():
            return
        self.send_response(204)
        self.allow_site()
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-App")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_GET(self) -> None:
        if not self.allowed():
            return
        path = self.path.split("?")[0]
        if path == "/api/state":
            if any(self.headers.get(name) for name in ("Origin", "Referer", "Sec-Fetch-Mode")):
                self.server.page_seen = time.monotonic()  # 브라우저에 열린 화면이 물었다.
            self.json(self.state())
        elif path in FILES:
            file = STATIC / FILES[path]
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            self.reply(200, file.read_bytes(), kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
        else:
            self.json({"error": "없는 주소입니다."}, 404)

    def do_POST(self) -> None:
        if not self.allowed():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 10_000:
                raise UserError("요청이 너무 깁니다.")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
            self.json(self.action(self.path.strip("/").split("/"), data))
            if self.path == "/api/quit":  # 답을 보낸 뒤에 끈다.
                threading.Thread(target=self.server.shutdown, daemon=True).start()
        except (UnicodeDecodeError, ValueError):
            self.json({"error": "요청을 읽을 수 없습니다."}, 400)
        except BrokenPipeError:
            pass
        except Exception as error:
            if not isinstance(error, UserError):
                print(f"[오류] {error}", flush=True)
            self.json({"error": friendly_error(error)}, 400)

    def action(self, parts: list[str], data: dict) -> dict:
        match parts:
            case ["api", "info"]:
                return self.dl.lookup(str(data.get("url", "")))
            case ["api", "jobs"]:
                return self.dl.start(str(data.get("id", "")), str(data.get("key", "")),
                                     data.get("subtitle") is True)
            case ["api", "jobs", "clear"]:
                self.dl.clear()
            case ["api", "jobs", job_id, "remove"]:
                self.dl.remove(job_id)
            case ["api", "jobs", job_id, "cancel"]:
                self.dl.cancel(job_id)
            case ["api", "jobs", job_id, "reveal"]:
                open_path(self.dl.path_of(job_id), select=True)
            case ["api", "folder", "open"]:
                self.dl.folder.mkdir(parents=True, exist_ok=True)
                open_path(self.dl.folder)
            case ["api", "quit"]:
                pass
            case ["api", "folder", "choose"] if MAC or WINDOWS:
                try:
                    folder = choose_folder()
                except OSError as error:
                    print(f"[오류] {error}", flush=True)
                    raise UserError("폴더 선택 창을 열지 못했습니다. Mac이라면 시스템 설정의 자동화 권한을 확인해 주세요.")
                if folder:
                    save_folder(folder)
                    self.dl.folder = folder
            case _:
                raise UserError("없는 기능입니다.")
        return self.state()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows에서는 이 값이 켜져 있으면 다른 프로그램이 쓰는 포트도 함께 열려 버린다.
    allow_reuse_address = not WINDOWS
    page_seen = float("-inf")

    def server_bind(self) -> None:
        """HTTPServer는 여기서 127.0.0.1의 이름을 DNS에 묻는데, 답이 없으면 30초 넘게 멈춘다. 쓰지 않는 이름이라 묻지 않는다."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def make_server(downloader: Downloader, port: int) -> Server:
    server = Server(("127.0.0.1", port), Handler)
    server.downloader = downloader
    return server


def ask(port: int, path: str, post: bool = False) -> dict | None:
    """이 컴퓨터에서 이미 켜진 앱에 묻는다. 이 앱이 아니거나 답이 없으면 None."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/{path}", b"{}" if post else None,
                                     {"X-App": "youtube-downloader"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
            data = json.load(response)
        return data if data.get("app") == "youtube-downloader" else None
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None


def wait_for(port: int, running: bool, seconds: float = 30, process: subprocess.Popen | None = None) -> bool:
    """앱이 켜지거나 꺼지기를 기다린다. process가 끝나 버리면 더 기다리지 않는다."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and (process is None or process.poll() is None):
        if (ask(port, "state") is not None) == running:
            return True
        time.sleep(.2)
    return False


def already_running(port: int) -> bool:
    """켜진 앱이 있으면 True. 다른 버전이고 받는 중인 영상이 없으면 끄고 False."""
    state = ask(port, "state")
    if not state:
        return False
    busy = any(job["status"] in ACTIVE for job in state.get("jobs", []))
    if state.get("release") in (None, RELEASE) or busy:
        return True
    ask(port, "quit", post=True)
    return not wait_for(port, running=False, seconds=20)


def page_is_waiting(port: int, seconds: float = 1.5) -> bool:
    """꺼짐 안내를 띄운 채 다시 연결되기를 기다리던 화면이 있는지. 있으면 새 화면을 열 필요가 없다."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if (ask(port, "state") or {}).get("page"):
            return True
        time.sleep(.1)
    return False


def start_in_background(args: argparse.Namespace, url: str) -> None:
    """Mac 앱은 서버를 따로 켜 두고 끝낸다. 그래야 다시 더블클릭했을 때 화면을 또 열 수 있다."""
    command = [sys.executable, "--server", "--no-browser", "--port", str(args.port)]
    if args.folder:
        command += ["--folder", str(args.folder)]
    process = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
    # 여기서 오래 남아 있으면 그동안 macOS가 앱을 새로 켜 주지 않는다. 켠 앱이 끝났으면 함께 끝낸다.
    if not wait_for(args.port, running=True, seconds=60, process=process):
        if process.poll() in (0, PORT_TAKEN):  # 켜지자마자 껐거나, 까닭을 이미 알렸다.
            return
        alert(f"앱을 켜지 못했습니다. 컴퓨터를 다시 시작한 뒤에도 같으면 이 파일의 내용을 알려 주세요: {LOG}")
    elif not args.no_browser:
        if page_is_waiting(args.port):
            print("이미 열려 있던 화면에 다시 연결되어 새 화면을 열지 않습니다.", flush=True)
        else:
            open_browser(url)


def read_arguments(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="유튜브 다운로드 웹 앱")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--folder", type=Path, help="이번 실행에만 쓸 저장 폴더")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--server", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--self-test", type=Path, help=argparse.SUPPRESS)
    # 전용 주소로 켜졌으면 아무 웹사이트나 보낼 수 있는 값이므로 함께 온 인자를 모두 버린다.
    # 누른 화면이 스스로 다시 연결하므로 새 화면은 열지 않는다.
    return parser.parse_args(["--no-browser"] if opened_by_link(arguments) else arguments)


def main() -> None:
    if FROZEN:
        sys.stdout = sys.stderr = LogFile(LOG)
    args = read_arguments(sys.argv[1:])
    url = f"http://127.0.0.1:{args.port}"
    os.environ["DENO_DIR"] = str(DENO)  # 이 앱이 실행하는 deno의 캐시를 앱 폴더에 모은다.
    if args.self_test:
        self_test(args.self_test.resolve(), Engine(args.self_test.resolve() / "engine"))
        return
    if FROZEN and not args.folder and args.port == PORT:
        register_link()
    if already_running(args.port):
        print(f"앱이 이미 켜져 있습니다: {url}", flush=True)
        if not args.no_browser:
            open_browser(url)
        return
    if FROZEN and MAC and not args.server:
        start_in_background(args, url)
        return
    engine = Engine(ENGINE if FROZEN else None)
    downloader = Downloader((args.folder or load_folder()).expanduser().resolve(), find_ffmpeg(),
                            history=None if args.folder else HISTORY, engine=engine)
    try:
        server = make_server(downloader, args.port)
    except OSError:
        alert(f"다른 프로그램이 {args.port}번 포트를 쓰고 있어 앱을 켤 수 없습니다. 그 프로그램을 끄고 다시 켜 주세요.")
        sys.exit(PORT_TAKEN)
    downloader.clean_leftovers()
    engine.keep_updated()
    print(f"유튜브 다운로드 앱이 켜졌습니다: {url}\n저장 폴더: {downloader.folder}\n끄려면 화면에서 '앱 끄기'를 누르세요.", flush=True)
    if not args.no_browser:
        open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n앱을 끄는 중입니다.", flush=True)
    finally:
        server.server_close()
        # 응답 없는 연결 때문에 앱이 남지 않게 한다. 임시 파일은 다음에 켤 때 지운다.
        limit = threading.Timer(15, os._exit, [0])
        limit.daemon = True
        limit.start()
        downloader.stop()
        print("앱을 껐습니다.", flush=True)


if __name__ == "__main__":
    main()
