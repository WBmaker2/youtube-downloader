import http.client
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from downloader import (TEMP_PREFIX, Downloader, UserError, build_options, friendly_error,
                        parse_video_id, subtitle_language, unique_path)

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
    dl.cancel(job["id"])
    dl.hold.set()
    assert wait(dl, job["id"])["status"] == "cancelled"
    dl.stop()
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
