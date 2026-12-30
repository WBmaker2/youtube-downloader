# PyInstaller 설정. 저장소 폴더에서 `pyinstaller packaging/app.spec`으로 빌드한다.
import importlib.metadata
import importlib.util
import pkgutil
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import imageio_ffmpeg
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "YoutubeDownloader"
RELEASE = re.search(r'RELEASE = "(.+?)"', (ROOT / "app.py").read_text("utf-8"))[1]
MAC, SUFFIX = sys.platform == "darwin", ".exe" if sys.platform == "win32" else ""
work = Path(workpath) / "extra"
work.mkdir(parents=True, exist_ok=True)

# 나중에 받는 새 yt-dlp가 지금은 쓰지 않는 표준 라이브러리를 쓸 수 있으므로 모두 넣는다.
SKIP = {"antigravity", "ensurepip", "idlelib", "lib2to3", "test", "this", "tkinter", "turtle", "turtledemo", "venv"}


def standard_library():
    for name in sorted(sys.stdlib_module_names - SKIP):
        if name.startswith(("_test", "_xx", "_tkinter")) or not (spec := importlib.util.find_spec(name)):
            continue
        yield name
        for module in pkgutil.walk_packages(spec.submodule_search_locations or [], name + ".", onerror=lambda _: None):
            if not re.search(r"\.(tests?|__main__)(\.|$)", module.name):
                yield module.name


hidden = list(standard_library())
datas, binaries = [], []
for package in ("yt_dlp", "yt_dlp_ejs", "certifi", "websockets", "requests", "urllib3", "idna", "charset_normalizer", "Cryptodome"):
    found = collect_all(package)
    datas, binaries, hidden = datas + found[0], binaries + found[1], hidden + found[2]
hidden = [name for name in hidden if not name.startswith("Cryptodome.SelfTest")] + ["brotli", "_brotli"]
datas = [d for d in datas if "SelfTest" not in d[0]]
binaries = [b for b in binaries if "SelfTest" not in b[0]]
datas += copy_metadata("yt-dlp") + copy_metadata("yt-dlp-ejs")

# 함께 넣는 실행 파일
ffmpeg, deno = work / f"ffmpeg{SUFFIX}", work / f"deno{SUFFIX}"
shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), ffmpeg)
shutil.copy2(Path(sysconfig.get_path("scripts")) / f"deno{SUFFIX}", deno)
binaries += [(str(ffmpeg), "tools"), (str(deno), "tools")]

# 라이선스 전문을 한 파일로 모아 앱 화면에서 볼 수 있게 한다.
notices = [(ROOT / "static/licenses.txt").read_text("utf-8")]


def add_notice(title, text):
    notices.append(f"\n{'=' * 78}\n{title}\n{'=' * 78}\n\n{text.strip()}\n")


version = subprocess.run([str(ffmpeg), "-version"], capture_output=True, text=True).stdout
add_notice("FFmpeg: 이 앱에 든 빌드", version)
add_notice("GNU General Public License v3 (FFmpeg)", (ROOT / "packaging/GPL-3.0.txt").read_text("utf-8"))
for dist in ("yt-dlp", "yt-dlp-ejs", "deno", "imageio-ffmpeg", "certifi", "websockets", "requests", "urllib3", "idna",
             "charset-normalizer", "pycryptodomex", "brotli", "pyinstaller"):
    info = importlib.metadata.distribution(dist)
    texts = [f.locate().read_text("utf-8", "replace") for f in info.files or []
             if re.search(r"(licen[cs]e|copying|notice)[^/]*$", str(f).replace("\\", "/"), re.I) and f.locate().suffix not in (".py", ".pyc")]
    add_notice(f"{dist} {info.version}", "\n\n".join(texts) or f"License: {info.metadata.get('License-Expression') or info.metadata.get('License')}")
for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"):
    if path.is_file():
        add_notice(f"Python {sys.version.split()[0]}", path.read_text("utf-8", "replace"))
        break
else:
    raise SystemExit("Python license not found")
(work / "licenses.txt").write_text("".join(notices), "utf-8")

datas += [(str(p), "static") for p in (ROOT / "static").iterdir() if p.name not in ("licenses.txt", "install.sh") and p.suffix != ".zip"]
datas += [(str(work / "licenses.txt"), "static")]

a = Analysis([str(ROOT / "app.py")], pathex=[str(ROOT)], datas=datas, binaries=binaries, hiddenimports=hidden,
             # mutagen은 GPL이고 이 앱에서 쓰지 않는다.
             excludes=["mutagen", "curl_cffi", "secretstorage", "PIL", "pytest", "setuptools", "pip", *SKIP])
pyz = PYZ(a.pure)
icon = str(ROOT / "packaging/icon.png")
if MAC:
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name=NAME, console=False, upx=False, icon=icon,
              argv_emulation=True)  # 전용 주소로 켜졌을 때 그 주소를 인자로 받는다.
    files = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
    BUNDLE(files, name=f"{NAME}.app", icon=icon, bundle_identifier="io.github.wbmaker2.youtube-downloader", version=RELEASE,
           info_plist={
               "CFBundleDisplayName": NAME, "LSUIElement": True, "LSMinimumSystemVersion": "12.0",
               "CFBundleURLTypes": [{"CFBundleURLName": "io.github.wbmaker2.youtube-downloader", "CFBundleURLSchemes": ["youtube-downloader"]}],
               "NSAppleEventsUsageDescription": "저장할 폴더를 고르는 창을 띄울 때 씁니다.",
               "NSDownloadsFolderUsageDescription": "받은 영상을 다운로드 폴더에 저장할 때 씁니다.",
               "NSDesktopFolderUsageDescription": "받은 영상을 고른 폴더에 저장할 때 씁니다.",
               "NSDocumentsFolderUsageDescription": "받은 영상을 고른 폴더에 저장할 때 씁니다.",
               "NSRemovableVolumesUsageDescription": "받은 영상을 고른 폴더에 저장할 때 씁니다."})
else:
    EXE(pyz, a.scripts, a.binaries, a.datas, name=NAME, console=False, upx=False, icon=icon)
