"""유튜브 영상 정보를 읽고 파일로 저장하는 부분. 화면(HTTP)과는 분리되어 있다."""
from __future__ import annotations

import json
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from desktop import WINDOWS, tool
from engine import Engine

TEMP_PREFIX = ".ytdl-temp-"
AUDIO = "audio"
ACTIVE = ("queued", "downloading", "processing")
HISTORY_LIMIT = 200
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
         "youtu.be", "www.youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com"}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class Cancelled(Exception):
    pass


class UserError(Exception):
    """그대로 화면에 보여 줄 수 있는 안내 문구를 담은 오류."""


def parse_video_id(text: str) -> str:
    """유튜브 주소에서 영상 ID만 꺼낸다. 다른 사이트 주소는 받지 않는다."""
    text = (text or "").strip()
    if not text:
        raise UserError("유튜브 영상 주소를 입력해 주세요.")
    if "://" not in text:
        text = "https://" + text
    try:
        url = urlparse(text)
        host = (url.hostname or "").lower()
    except ValueError:
        host = ""
    if host not in HOSTS or url.scheme not in ("http", "https"):
        raise UserError("유튜브 영상 주소가 아닙니다. youtube.com 또는 youtu.be 주소를 붙여넣어 주세요.")
    parts = [p for p in url.path.split("/") if p]
    candidate = ""
    if host.endswith("youtu.be"):
        candidate = parts[0] if parts else ""
    elif parts and parts[0] == "watch":
        candidate = parse_qs(url.query).get("v", [""])[0]
    elif len(parts) >= 2 and parts[0] in ("shorts", "live", "embed", "v"):
        candidate = parts[1]
    if not VIDEO_ID.fullmatch(candidate):
        raise UserError("이 주소에는 영상이 없습니다. 재생목록이나 채널이 아닌 영상 하나의 주소를 붙여넣어 주세요.")
    return candidate


def friendly_error(error: Exception) -> str:
    if isinstance(error, UserError):
        return str(error)
    if isinstance(error, PermissionError):
        return "저장 폴더에 파일을 쓸 수 없습니다. 다른 폴더를 선택해 주세요."
    if isinstance(error, OSError) and error.errno == 28:
        return "디스크 공간이 부족합니다. 공간을 비우거나 다른 폴더를 선택해 주세요."
    text = str(error).lower()
    rules = [
        (("no space left",), "디스크 공간이 부족합니다. 공간을 비우거나 다른 폴더를 선택해 주세요."),
        (("private video",), "비공개 영상이라 받을 수 없습니다."),
        (("confirm your age", "age-restricted"), "로그인이 필요한 연령 제한 영상이라 받을 수 없습니다."),
        (("members-only", "join this channel"), "채널 회원 전용 영상이라 받을 수 없습니다."),
        (("not a bot", "http error 429"), "유튜브가 요청을 잠시 막았습니다. 시간을 두고 다시 시도해 주세요."),
        (("drm",), "복제 방지가 적용된 영상이라 받을 수 없습니다."),
        (("in your country", "in your location"), "이 지역에서는 볼 수 없는 영상입니다."),
        (("unavailable", "has been removed", "been terminated"), "삭제되었거나 볼 수 없는 영상입니다. 주소를 확인해 주세요."),
        (("getaddrinfo", "resolve", "timed out", "unable to connect", "network is unreachable", "connection refused"),
         "유튜브에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요."),
        (("http error 403", "requested format", "signature", "challenge"),
         "유튜브 방식이 바뀌어 받지 못했을 수 있습니다. 앱을 껐다가 다시 켜면 최신 버전으로 업데이트됩니다."),
    ]
    for needles, message in rules:
        if any(n in text for n in needles):
            return message
    return "영상을 받지 못했습니다. 앱을 껐다가 다시 켠 뒤 시도해 주세요."


def _size(fmt: dict) -> int:
    return int(fmt.get("filesize") or fmt.get("filesize_approx") or 0)


def build_options(info: dict) -> list[dict]:
    """영상이 실제로 제공하는 화질만 골라 높은 순서로 돌려준다."""
    formats = info.get("formats") or []
    audio = [f for f in formats if f.get("acodec") not in (None, "none") and f.get("vcodec") == "none"]
    m4a = [f for f in audio if f.get("ext") == "m4a"] or audio
    audio_size = max((_size(f) for f in m4a), default=0)

    groups: dict[int, list[dict]] = {}
    for f in formats:
        if f.get("vcodec") in (None, "none") or not f.get("height"):
            continue
        res = min(f["height"], f.get("width") or f["height"])  # 세로 영상도 짧은 변이 기준
        note = re.match(r"(\d{3,4})p", f.get("format_note") or "")
        groups.setdefault(int(note[1]) if note else res, []).append({**f, "_res": res})

    options = []
    for label in sorted(groups, reverse=True):
        choices = groups[label]
        h264 = [f for f in choices if f["vcodec"].startswith("avc")]
        best = max(h264 or choices, key=lambda f: (f["_res"], f.get("fps") or 0, _size(f)))
        size = _size(best)
        if size and best.get("acodec") in (None, "none"):
            size += audio_size
        options.append({"key": str(label), "label": f"{label}p", "res": best["_res"],
                        "size": size, "compatible": bool(h264)})
    if audio:
        options.append({"key": AUDIO, "label": "소리만 (MP3)", "res": 0,
                        "size": int((info.get("duration") or 0) * 192_000 / 8), "compatible": True})
    return options


def subtitle_language(info: dict) -> str:
    """받을 자막 하나. 올린 사람이 넣은 한국어, 영어 순이고 없으면 원래 언어의 자동 자막."""
    manual = sorted(info.get("subtitles") or {})
    for wanted in ("ko", "en"):
        for key in manual:
            if key == wanted or key.startswith(wanted + "-"):
                return key
    return next((k for k in info.get("automatic_captions") or {} if k.endswith("-orig")), "")


def ydl_format(option: dict) -> dict:
    if option["key"] == AUDIO:
        return {"format": "ba/b", "format_sort": ["lang"],
                "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                    "preferredquality": "192"}]}
    return {"format": "bv*+ba[ext=m4a]/bv*+ba/b", "merge_output_format": "mp4",
            # 대부분의 기기에서 바로 재생되도록 H.264 + AAC를 우선한다.
            "format_sort": ["lang", f"res:{option['res']}", "vcodec:h264", "acodec:aac"],
            "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]}


def title_limit(temp: Path, windows: bool = WINDOWS) -> int:
    """제목에 쓸 바이트 수. Windows는 전체 경로가 260자를 넘으면 저장하지 못한다."""
    if not windows:
        return 170
    tail = 45  # " [1080p].f137.mp4.part-Frag123.part" 같은 꼬리
    return max(20, min(170, 259 - len(str(temp)) - tail))


def unique_path(folder: Path, name: str) -> Path:
    """이미 있는 파일을 덮어쓰지 않도록 이름 뒤에 번호를 붙인다."""
    target = folder / name
    n = 2
    while target.exists():
        target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return target


class _Quiet:
    def debug(self, msg): pass
    info = warning = debug
    def error(self, msg): pass


class Downloader:
    def __init__(self, folder: Path, ffmpeg: str | None = None, workers: int = 2,
                 history: Path | None = None, engine: Engine | None = None):
        self.folder = Path(folder)
        self.ffmpeg = ffmpeg
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.videos: dict[str, dict] = {}
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.engine = engine or Engine()
        self.history = history
        self._load()

    def _load(self) -> None:
        """지난번 항목을 다시 보여 준다. 받다가 앱이 꺼진 것은 다시 받을 수 있게 남긴다. 기록이 깨졌으면 빈 목록으로 시작한다."""
        try:
            for item in json.loads(self.history.read_text("utf-8")) if self.history else []:
                path = item.pop("path")
                if item["status"] in ACTIVE:
                    item.update(status="error", error="앱이 꺼져 중단됨", cancelling=False, speed=0, eta=None)
                self.jobs[item["id"]] = {**item, "_path": Path(path) if path else None,
                                         "_cancel": threading.Event()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.jobs = {}

    def _save(self) -> None:
        """목록을 파일에 남긴다. self.lock을 잡은 상태에서 부른다."""
        if not self.history:
            return
        items = [{**self.public(j), "path": str(j["_path"] or "")}
                 for j in self.jobs.values()][-HISTORY_LIMIT:]
        try:
            self.history.parent.mkdir(parents=True, exist_ok=True)
            temp = self.history.with_suffix(".tmp")
            temp.write_text(json.dumps(items, ensure_ascii=False), "utf-8")
            temp.replace(self.history)
        except OSError as error:
            print(f"[기록 저장 오류] {error}", flush=True)

    def _base(self) -> dict:
        opts = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _Quiet(),
                "noplaylist": True, "socket_timeout": 20, "retries": 5, "cachedir": False,
                "js_runtimes": {"deno": {"path": tool("deno")}} if tool("deno") else {"deno": {}, "node": {}}}
        if self.ffmpeg:
            opts["ffmpeg_location"] = self.ffmpeg
        return opts

    def extract(self, video_id: str) -> dict:
        with self.engine.use() as yt_dlp, yt_dlp.YoutubeDL(self._base()) as ydl:
            return ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)

    def lookup(self, text: str) -> dict:
        video_id = parse_video_id(text)
        info = self.extract(video_id)
        if info.get("live_status") in ("is_live", "is_upcoming"):
            raise UserError("진행 중이거나 예정된 생방송입니다. 방송이 끝난 뒤 다시 시도해 주세요.")
        options = build_options(info)
        if not options:
            raise UserError("받을 수 있는 영상이나 소리가 없습니다.")
        video = {"id": video_id, "title": info.get("title") or video_id,
                 "channel": info.get("channel") or info.get("uploader") or "",
                 "duration": info.get("duration") or 0,
                 "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                 "options": options, "subtitle": subtitle_language(info)}
        with self.lock:
            self.videos[video_id] = video
        return video

    def start(self, video_id: str, key: str, subtitle: bool = False) -> dict:
        with self.lock:
            video = self.videos.get(video_id)
            option = next((o for o in (video or {}).get("options", []) if o["key"] == key), None)
            if not option:
                raise UserError("영상 정보를 다시 불러온 뒤 화질을 선택해 주세요.")
            for job in self.jobs.values():
                if (job["video"], job["key"]) == (video_id, key) and job["status"] in ACTIVE:
                    raise UserError("같은 영상을 이미 받고 있습니다.")
            job = {"id": uuid.uuid4().hex, "video": video_id, "key": key, "title": video["title"],
                   "thumbnail": video["thumbnail"], "label": option["label"], "status": "queued",
                   "percent": 0.0, "speed": 0, "eta": None, "error": "", "file": "", "size": 0,
                   "cancelling": False, "subtitle": subtitle, "note": "", "_language": video["subtitle"] if subtitle else "",
                   "_option": option, "_cancel": threading.Event(), "_path": None, "_folder": self.folder}
            self.jobs[job["id"]] = job
            self._save()
        self.pool.submit(self._run, job)
        return self.public(job)

    def cancel(self, job_id: str) -> None:
        with self.lock:
            job = self._job(job_id)
            job["_cancel"].set()
            job["cancelling"] = job["status"] in ACTIVE  # 받던 조각이 끝나야 멈추므로 몇 초 걸릴 수 있다.
            if job["status"] == "queued":
                job.update(status="cancelled", cancelling=False)
                self._save()

    def remove(self, job_id: str) -> None:
        """목록에서만 뺀다. 받은 파일은 그대로 둔다."""
        with self.lock:
            if self._job(job_id)["status"] in ACTIVE:
                raise UserError("받는 중인 항목은 먼저 취소해 주세요.")
            del self.jobs[job_id]
            self._save()

    def clear(self) -> None:
        with self.lock:
            self.jobs = {i: j for i, j in self.jobs.items() if j["status"] in ACTIVE}
            self._save()

    def _job(self, job_id: str) -> dict:
        if job_id not in self.jobs:
            raise UserError("목록에 없는 항목입니다.")
        return self.jobs[job_id]

    def path_of(self, job_id: str) -> Path:
        path = self._job(job_id)["_path"]
        if not path or not path.exists():
            raise UserError("파일을 찾을 수 없습니다. 옮기거나 지웠을 수 있습니다.")
        return path

    @staticmethod
    def public(job: dict) -> dict:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def list(self) -> list[dict]:
        with self.lock:
            return [self.public(j) for j in reversed(self.jobs.values())]

    def clean_leftovers(self) -> None:
        """지난번에 강제로 종료되어 남은 임시 폴더만 지운다."""
        for path in self.folder.glob(TEMP_PREFIX + "*"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)

    def stop(self) -> None:
        for job in list(self.jobs.values()):
            job["_cancel"].set()
        self.pool.shutdown(wait=True, cancel_futures=True)

    def _run(self, job: dict) -> None:
        with self.lock:
            if job["_cancel"].is_set():
                job["status"] = "cancelled"
                return
            job["status"] = "downloading"
        temp = job["_folder"] / f"{TEMP_PREFIX}{job['id'][:8]}"
        try:
            temp.mkdir(parents=True)
            self.fetch(job, temp)
            if job["_language"] and not job["_cancel"].is_set():
                job.update(status="processing", percent=99.0, eta=None)
                try:
                    self.fetch_subtitle(job, temp)
                except Exception as error:  # 자막 때문에 다 받은 영상을 버리지 않는다.
                    print(f"[자막 오류] {job['title']}: {error}", flush=True)
            if job["_cancel"].is_set():
                raise Cancelled()
            files = [p for p in temp.iterdir() if p.is_file() and p.suffix in (".mp4", ".mp3")]
            if len(files) != 1:
                raise RuntimeError("expected one output file")
            with self.lock:  # 두 작업이 같은 이름을 고르지 않게 한다.
                target = unique_path(job["_folder"], files[0].name)
                shutil.move(files[0], target)
                if job["subtitle"]:
                    job["note"] = "자막 없음" if not job["_language"] else "자막은 받지 못함"
                for path in temp.glob("subtitle.*.srt"):
                    language = path.suffixes[-2].removesuffix("-orig")
                    shutil.move(path, unique_path(job["_folder"], f"{target.stem}{language}.srt"))
                    job["note"] = "자막 포함"
                job.update(status="done", percent=100.0, file=target.name,
                           size=target.stat().st_size, _path=target)
        except Exception as error:
            with self.lock:
                if job["_cancel"].is_set():
                    job["status"] = "cancelled"
                else:
                    job.update(status="error", error=friendly_error(error))
                    print(f"[오류] {job['title']}: {error}", flush=True)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
            with self.lock:
                job["cancelling"] = False
                self._save()

    def fetch(self, job: dict, temp: Path) -> None:
        with self.engine.use() as yt_dlp:
            self._fetch(yt_dlp, job, temp)

    def _fetch(self, yt_dlp, job: dict, temp: Path) -> None:
        seen: dict[str, tuple[int, int]] = {}

        def on_progress(d: dict) -> None:
            if job["_cancel"].is_set():
                raise yt_dlp.utils.DownloadCancelled()
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            seen[d.get("filename", "")] = (d.get("downloaded_bytes") or 0, total)
            got = sum(a for a, _ in seen.values())
            expected = max(sum(b for _, b in seen.values()),
                           0 if job["key"] == AUDIO else job["_option"]["size"])
            if expected:
                job["percent"] = max(job["percent"], min(99.0, round(got / expected * 100, 1)))
            job.update(status="downloading", speed=d.get("speed") or 0,
                       eta=(expected - got) / d["speed"] if expected and d.get("speed") else None)

        def on_postprocess(d: dict) -> None:
            if job["_cancel"].is_set():
                raise yt_dlp.utils.DownloadCancelled()
            job.update(status="processing", percent=99.0, eta=None)

        opts = {**self._base(), **ydl_format(job["_option"]),
                "outtmpl": str(temp).replace("%", "%%") + f"/%(title).{title_limit(temp)}B [{'MP3' if job['key'] == AUDIO else job['label']}].%(ext)s",
                "progress_hooks": [on_progress], "postprocessor_hooks": [on_postprocess]}
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(f"https://www.youtube.com/watch?v={job['video']}")

    def fetch_subtitle(self, job: dict, temp: Path) -> None:
        opts = {**self._base(), "skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
                "subtitleslangs": [job["_language"]], "subtitlesformat": "srt/vtt/best",
                "outtmpl": str(temp).replace("%", "%%") + "/subtitle.%(ext)s",
                "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}]}
        with self.engine.use() as yt_dlp, yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(f"https://www.youtube.com/watch?v={job['video']}")
