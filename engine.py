"""yt-dlp를 불러오고 최신으로 유지하는 부분.

설치 파일로 묶은 앱 안의 yt-dlp는 유튜브가 바뀌면 금방 낡는다. 그래서 켤 때와 하루에 한 번
PyPI에서 새 버전을 받아 sha256을 확인한 뒤 바꿔 쓴다. 무엇이든 실패하면 묶인 버전을 그대로 쓴다.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import io
import json
import re
import shutil
import ssl
import sys
import tempfile
import threading
import urllib.request
import zipfile
from contextlib import contextmanager
from importlib.machinery import PathFinder
from pathlib import Path

PACKAGES = ("yt_dlp", "yt_dlp_ejs")
MAX_WHEEL = 40_000_000
CHECK_EVERY = 24 * 60 * 60


def number(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version))


def python_is_enough(rule: str | None) -> bool:
    found = re.search(r">=\s*3\.(\d+)", rule or "")
    return not found or sys.version_info >= (3, int(found[1]))


def fetch(url: str, limit: int = MAX_WHEEL) -> bytes:
    import certifi
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, timeout=20, context=context) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


class _Finder:
    """받아 둔 yt-dlp가 있으면 앱에 묶인 것보다 먼저 찾게 한다."""
    folder: Path | None = None

    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if cls.folder and name.partition(".")[0] in PACKAGES:
            return PathFinder.find_spec(name, path or [str(cls.folder)])
        return None


class Engine:
    def __init__(self, store: Path | None = None):
        """store가 없으면 갱신하지 않고 설치된 yt-dlp만 쓴다."""
        self.store = store
        self.lock = threading.Lock()
        self.users = 0
        self.pending: str | None = None
        self.bundled = importlib.metadata.version("yt-dlp")
        self.version = ""
        self.module = None
        saved = self._saved().get("version", "")
        self._switch(saved if saved and number(saved) > number(self.bundled) else None)

    def _saved(self) -> dict:
        try:
            data = json.loads((self.store / "current.json").read_text("utf-8")) if self.store else {}
            return data if isinstance(data, dict) and all(
                isinstance(v, str) and re.fullmatch(r"[\d.]+", v) for v in data.values()) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, **data: str) -> None:
        temp = self.store / "current.tmp"
        temp.write_text(json.dumps(data), "utf-8")
        temp.replace(self.store / "current.json")

    def _load(self, folder: Path | None):
        if folder != _Finder.folder:
            for name in [n for n in sys.modules if n.partition(".")[0] in PACKAGES]:
                del sys.modules[name]
        _Finder.folder = folder
        if _Finder not in sys.meta_path:
            sys.meta_path.insert(0, _Finder)
        importlib.invalidate_caches()
        module = importlib.import_module("yt_dlp")
        importlib.import_module("yt_dlp_ejs")
        if folder and not Path(module.__file__).is_relative_to(folder):
            raise ImportError("downloaded yt-dlp was not used")
        with module.YoutubeDL({"quiet": True, "cachedir": False}) as ydl:  # 유튜브 부분까지 읽히는지 본다.
            ydl.get_info_extractor("Youtube")
        return module

    def _switch(self, version: str | None) -> None:
        if version:
            try:
                self.module = self._load(self.store / version)
                self.version = version
                return
            except Exception as error:
                print(f"[업데이트 오류] yt-dlp {version}을 쓸 수 없어 앱에 든 버전으로 돌아갑니다: {error}", flush=True)
                try:
                    self._save(broken=version)
                except OSError:
                    pass
        self.module = self._load(None)
        self.version = self.bundled

    @contextmanager
    def use(self):
        """쓰는 동안에는 버전이 바뀌지 않는다. 새 버전은 아무도 쓰지 않을 때 적용한다."""
        with self.lock:
            if self.pending and not self.users:
                version, self.pending = self.pending, None
                self._switch(version)
            self.users += 1
            module = self.module
        try:
            yield module
        finally:
            with self.lock:
                self.users -= 1

    def check(self, force: bool = False) -> str | None:
        """새 버전이 있으면 받아서 확인하고 다음에 쓸 버전으로 정한다."""
        info = json.loads(fetch("https://pypi.org/pypi/yt-dlp/json"))
        version = info["info"]["version"]
        if not re.fullmatch(r"[\d.]+", version):
            return None
        if not force and (number(version) <= number(self.version) or version in (self.pending, self._saved().get("broken"))):
            return None
        if not python_is_enough(info["info"].get("requires_python")):
            return None
        pins = [m[1] for r in info["info"].get("requires_dist") or [] if (m := re.match(r"yt-dlp-ejs==([\d.]+)", r))]
        if not pins:
            return None
        solver = json.loads(fetch(f"https://pypi.org/pypi/yt-dlp-ejs/{pins[0]}/json"))
        self.store.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix="new-", dir=self.store))
        try:
            for package, name in ((info, "yt_dlp"), (solver, "yt_dlp_ejs")):
                self._unpack(package["urls"], name, temp)
            target = self.store / version
            if target.exists():
                shutil.rmtree(target)
            temp.rename(target)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        with self.lock:
            self._save(version=version)
            self.pending = version
        return version

    @staticmethod
    def _unpack(urls: list[dict], name: str, folder: Path) -> None:
        wheel = next(u for u in urls if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("-none-any.whl"))
        if not wheel["url"].startswith("https://files.pythonhosted.org/"):
            raise ValueError("unexpected host")
        data = fetch(wheel["url"])
        if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
            raise ValueError("sha256 mismatch")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(folder, [n for n in archive.namelist() if n.startswith(name + "/")])

    def clean(self) -> None:
        """지금 쓰지 않는 예전 버전과 받다 만 폴더를 지운다. 앱을 켤 때 한 번만 부른다."""
        for path in self.store.glob("*") if self.store else []:
            if path.is_dir() and path.name != self.version and re.fullmatch(r"[\d.]+|new-.*", path.name):
                shutil.rmtree(path, ignore_errors=True)

    def keep_updated(self) -> None:
        """앱이 켜지는 것을 막지 않도록 뒤에서 확인한다."""
        def loop() -> None:
            self.clean()
            while True:
                try:
                    if version := self.check():
                        print(f"[업데이트] yt-dlp {version}을 받았습니다.", flush=True)
                except Exception as error:
                    print(f"[업데이트 확인 실패] {error}", flush=True)
                waiting.wait(CHECK_EVERY)
        waiting = threading.Event()
        if self.store:
            threading.Thread(target=loop, daemon=True).start()
