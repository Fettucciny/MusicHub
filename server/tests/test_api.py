"""The API end to end with fake sources (no network): share -> match -> download -> tag -> sync -> audio."""
from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from musichub_server import config, lyrics
from musichub_server.db import Database
from musichub_server.hub import Hub
from musichub_server.main import create_app
from musichub_server.sources import Downloaded, Unavailable

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
TOKEN = "t" * 32
H = {"Authorization": f"Bearer {TOKEN}"}


def tone(path: Path, codec: list[str]) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    *codec, str(path)], check=True)


class FakeNetEase:
    enabled = True

    def __init__(self):
        self.songs = {"1": {"source": "netease", "source_id": "1", "title": "晴天", "artist": "周杰伦",
                            "album": "叶惠美", "duration": 2, "track_no": 3, "year": 2003, "artwork_url": None},
                      "2": {"source": "netease", "source_id": "2", "title": "VIP Song", "artist": "Someone",
                            "album": "", "duration": 2, "track_no": None, "year": None, "artwork_url": None}}

    def search(self, query, limit=8):
        return [s for s in self.songs.values() if s["title"].lower() in query.lower()]

    def details(self, sid):
        if sid not in self.songs:
            raise Unavailable("NetEase: no such song")
        return dict(self.songs[sid])

    def playlist(self, pid):
        return "My NetEase list", [dict(s) for s in self.songs.values()]

    def album(self, aid):
        return self.playlist(aid)

    def resolve_short(self, url):
        return "https://music.163.com/song?id=1"

    def lyrics(self, sid):
        return "[00:00.00]故事的小黄花"

    def download(self, cand, dest):
        if cand["source_id"] == "2":
            raise Unavailable("NetEase: not playable with this account (VIP, region or removed)")
        path = dest.with_suffix(".flac")
        tone(path, ["-c:a", "flac"])
        return Downloaded(path, "flac")

    def account(self):
        return {"configured": True, "logged_in": True, "nickname": "me", "vip": True}

    def stream(self, sid):
        path = Path(__file__).parent / ".fake_stream.mp3"
        if not path.is_file():
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=330:duration=80", str(path)], check=True)
        return str(path)


class FakeYouTube:
    def search(self, query, source, limit=8):
        return [{"source": source, "source_id": "yt2", "title": "VIP Song", "artist": "Someone", "album": "",
                 "duration": 2, "artwork_url": None}] if "vip" in query.lower() else []

    def details(self, vid, source):
        return {"source": source, "source_id": vid, "title": "VIP Song", "artist": "Someone", "album": "",
                "duration": 2, "artwork_url": None}

    def playlist(self, pid, source):
        return "YT list", [self.details("yt2", source)]

    def download(self, cand, dest):
        path = dest.with_suffix(".m4a")
        tone(path, ["-c:a", "aac", "-b:a", "128k"])
        return Downloaded(path, "m4a")


class FakeBilibili:
    """Bilibili's API answers, from two videos: one with a single episode, one with three."""
    from musichub_server.sources.bilibili import Bilibili as _Real
    candidate = _Real.candidate
    details = _Real.details
    enabled = True

    def __init__(self):
        self.cfg = None

    def resolve_short(self, url):
        return "https://www.bilibili.com/video/BV1multi0000?p=2&share_source=copy"

    def video(self, vid):
        one = {"page": 1, "part": "", "duration": 2}
        if vid == "BV1single000":
            return {"bvid": vid, "title": "周杰伦 - 晴天 (Live)", "owner": "uploader", "pic": None, "year": 2020,
                    "duration": 2, "pages": [one]}
        return {"bvid": vid, "title": "演唱会全场", "owner": "Band", "pic": None, "year": 2021, "duration": 6,
                "pages": [{"page": 1, "part": "开场", "duration": 2}, {"page": 2, "part": "第二首歌", "duration": 2},
                          {"page": 3, "part": "安可", "duration": 2}]}

    def download(self, cand, dest):
        path = dest.with_suffix(".m4a")
        tone(path, ["-c:a", "aac", "-b:a", "128k"])
        return Downloaded(path, "m4a")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(lyrics, "lrclib", lambda *a, **k: (None, None))
    cfg = config.Config(token=TOKEN, data_dir=tmp_path / "data", music_dir=tmp_path / "music",
                        netease_api="http://fake", netease_cookie_file=tmp_path / "c.txt",
                        youtube_cookies=tmp_path / "y.txt", pot_provider="", workers=1)
    db = Database(cfg.db_path)
    hub = Hub(cfg, db, netease=FakeNetEase(), youtube=FakeYouTube(), apple=object(), start_workers=False,
              bilibili=FakeBilibili())
    with TestClient(create_app(cfg, hub)) as c:
        c.hub = hub
        yield c


def wait(client, pred, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        lib = client.get("/v1/library", headers=H).json()
        if pred(lib):
            return lib
        time.sleep(0.2)
    raise AssertionError(f"timed out: {lib}")


def test_auth(client):
    assert client.get("/health").json()["ok"]
    assert client.get("/v1/library").status_code == 401
    assert client.get("/v1/library", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_share_song_downloads_tags_and_serves(client):
    r = client.post("/v1/share", headers=H, json={"text": "分享周杰伦的单曲《晴天》: https://163cn.tv/x (来自@网易云音乐)"})
    assert r.status_code == 200
    lib = wait(client, lambda l: any(t["status"] == "ready" for t in l["tracks"]))
    t = next(t for t in lib["tracks"] if t["status"] == "ready")
    assert (t["title"], t["artist"], t["source"], t["codec"], t["phone_codec"]) == ("晴天", "周杰伦", "netease", "flac", "aac")
    assert t["has_lyrics"]
    row = client.hub.db.track(t["id"])
    assert Path(row["original_path"]).name == "03 晴天.flac" and Path(row["original_path"]).parent.name == "叶惠美"
    audio = client.get(f"/v1/tracks/{t['id']}/audio", headers=H)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mp4" and len(audio.content) > 1000
    ranged = client.get(f"/v1/tracks/{t['id']}/audio", headers={**H, "Range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100
    assert "小黄花" in client.get(f"/v1/tracks/{t['id']}/lyrics", headers=H).text
    # sharing it again doesn't download a second copy
    client.post("/v1/share", headers=H, json={"url": "https://music.163.com/song?id=1"})
    time.sleep(1)
    assert len([x for x in client.get("/v1/library", headers=H).json()["tracks"]]) == 1


def test_playlist_falls_back_to_next_source_and_syncs_incrementally(client):
    client.post("/v1/share", headers=H, json={"url": "https://music.163.com/#/playlist?id=9"})
    lib = wait(client, lambda l: len(l["tracks"]) == 2 and all(t["status"] in ("ready", "review") for t in l["tracks"]))
    assert len(lib["playlists"]) == 1 and lib["playlists"][0]["name"] == "My NetEase list"
    assert len(lib["playlists"][0]["track_ids"]) == 2
    vip = next(t for t in lib["tracks"] if t["title"] == "VIP Song")
    assert vip["source"] == "ytmusic" and vip["phone_codec"] == "aac"   # AAC original is sent as it is
    rev = lib["rev"]
    assert client.get(f"/v1/library?since={rev}", headers=H).json()["tracks"] == []
    pid = lib["playlists"][0]["id"]
    client.patch(f"/v1/playlists/{pid}", headers=H, json={"name": "Renamed", "track_ids": [vip["id"]]})
    client.patch(f"/v1/tracks/{vip['id']}", headers=H, json={"title": "VIP Song (edit)"})
    delta = client.get(f"/v1/library?since={rev}", headers=H).json()
    assert [p["name"] for p in delta["playlists"]] == ["Renamed"] and delta["playlists"][0]["track_ids"] == [vip["id"]]
    assert [t["title"] for t in delta["tracks"]] == ["VIP Song (edit)"]
    client.delete(f"/v1/tracks/{vip['id']}", headers=H)
    delta2 = client.get(f"/v1/library?since={delta['rev']}", headers=H).json()
    assert delta2["deleted_tracks"] == [vip["id"]] and delta2["playlists"][0]["track_ids"] == []


def test_failed_and_settings(client):
    client.put("/v1/settings", headers=H, json={"source_order": ["netease"]})
    client.post("/v1/share", headers=H, json={"url": "https://music.163.com/song?id=2"})
    lib = wait(client, lambda l: any(t["status"] == "failed" for t in l["tracks"]))
    assert "VIP" in lib["tracks"][0]["error"]
    assert client.put("/v1/settings", headers=H, json={"source_order": ["bogus"]}).status_code == 400
    bad = client.post("/v1/share", headers=H, json={"url": "https://example.com/"}).json()
    time.sleep(0.5)
    assert client.get(f"/v1/jobs/{bad['id']}", headers=H).json()["status"] == "failed"
    status = client.get("/v1/status", headers=H).json()
    assert status["source_order"] == ["netease"] and status["netease"]["vip"]


def test_youtube_cookies_upload(client):
    r = client.put("/v1/youtube/cookies", headers={**H, "Content-Type": "text/plain"},
                   content="# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tX\tY\n")
    assert r.status_code == 200 and client.hub.cfg.youtube_cookies.is_file()


def test_shared_source_comes_first(client):
    hub = client.hub
    assert hub.order_for({"source": "youtube", "source_id": "v"})[:2] == ["ytmusic", "youtube"]
    assert hub.order_for({"source": "ytmusic", "source_id": "v"})[0] == "ytmusic"
    assert hub.order_for({"source": "netease", "source_id": "1"})[0] == "netease"
    assert hub.order_for({"source": "apple", "source_id": "9"}) == hub.source_order()
    # a YouTube share is the video itself, never NetEase's copy of a song with the same name
    client.post("/v1/share", headers=H, json={"url": "https://www.youtube.com/watch?v=yt2"})
    lib = wait(client, lambda l: any(t["status"] in ("ready", "review") for t in l["tracks"]))
    t = lib["tracks"][0]
    assert (t["source"], t["source_id"]) == ("ytmusic", "yt2")


def test_other_length_is_not_sure(tmp_path):
    from musichub_server import match
    want = {"source": "apple", "title": "庸人自娱", "artist": "胡大墙", "duration": 194.4}
    assert match.same_length(want, {"duration": 195})
    assert not match.same_length(want, {"duration": 161})
    assert match.same_length({**want, "source": "youtube"}, {"duration": 161})


def test_clips_and_lyrics_search(client):
    client.post("/v1/share", headers=H, json={"url": "https://music.163.com/song?id=1"})
    lib = wait(client, lambda l: any(t["status"] == "ready" for t in l["tracks"]))
    t = lib["tracks"][0]
    assert t["origin_source"] == "netease"
    mine = client.get(f"/v1/tracks/{t['id']}/clip", headers=H)            # the 2 s download: all of it
    assert mine.status_code == 200 and mine.headers["content-type"] == "audio/mp4" and len(mine.content) > 1000
    orig = client.get(f"/v1/tracks/{t['id']}/clip/original", headers=H, params={"start": 40})
    assert orig.status_code == 200 and len(orig.content) > 10000         # 30 s of the 80 s stream
    assert client.get("/v1/clip/nowhere/x", headers=H).status_code == 404
    r = client.post(f"/v1/tracks/{t['id']}/lyrics/search", headers=H)
    assert r.status_code == 200 and "小黄花" in r.text


def test_clean_title():
    from musichub_server.lyrics import clean_title, is_synced
    assert clean_title("Without You — Acoustic Version (feat. Vicky Chen)") == "Without You"
    assert clean_title("我還年輕 我還年輕 (Livehouse)") == "我還年輕 我還年輕"
    assert clean_title("(Intro)") == "(Intro)"
    assert is_synced("[01:02.30]la") and not is_synced("la la")


def test_found_under_another_name(client):
    """Apple's English store calls it "Sunny Day" by "Jay Chou"; other stores call it 晴天 by 周杰伦."""
    hub = client.hub
    want = {"source": "apple", "source_id": "99", "title": "Sunny Day", "artist": "Jay Chou", "album": "Ye Hui Mei",
            "duration": 2, "aliases": [["晴天", "周杰伦"]]}
    tid = hub.db.add_track(want, None)
    hub.process_track(tid)
    t = hub.db.track(tid)
    assert (t["status"], t["source"], t["title"], t["artist"]) == ("ready", "netease", "晴天", "周杰伦")
    found = client.get(f"/v1/tracks/{tid}/candidates", headers=H).json()
    assert found["netease"] and found["netease"][0]["title"] == "晴天"


def test_search_add_and_discover(client):
    found = client.get("/v1/search", headers=H, params={"q": "晴天"}).json()
    assert found["netease"][0]["title"] == "晴天" and found["netease"][0]["library_id"] is None
    t = client.post("/v1/add", headers=H, json={"source": "netease", "source_id": "1"}).json()
    wait(client, lambda l: any(x["status"] == "ready" for x in l["tracks"]))
    found = client.get("/v1/search", headers=H, params={"q": "晴天"}).json()
    assert found["netease"][0]["library_id"] == t["id"]
    hub = client.hub
    hub.netease.daily = lambda: [hub.netease.details("1")]
    hub.netease.styles = lambda sid: [(1020, "流行-华语流行")]
    hub.netease.style_names = lambda: {1020: "C-Pop"}
    hub.netease.style_songs = lambda tag: [hub.netease.details("2"), hub.netease.details("1")]
    hub.youtube.radio = lambda vid, limit=15: []
    sections = client.get("/v1/discover", headers=H).json()
    assert not any(s["id"] == "daily" for s in sections)              # 晴天 is in the library already
    style = next(s for s in sections if s["id"] == "style:1020")      # the library's style
    assert style["title"] == "C-Pop" and [s["title"] for s in style["songs"]] == ["VIP Song"]
    assert not any(s["id"].startswith("artist:") for s in sections)
    # a whole song to listen to before adding it
    r = client.get("/v1/listen/netease/2", headers=H)
    assert r.status_code == 200 and len(r.content) > 50_000
    r = client.get("/v1/listen/netease/2", headers={**H, "Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100


def test_same_song_asked_for_at_once(tmp_path):
    """The player asks for the song queued next, then again on a skip: one file, both get it."""
    from concurrent.futures import ThreadPoolExecutor
    from musichub_server import clips
    src = tmp_path / "song.flac"
    tone(src, ["-c:a", "flac"])
    with ThreadPoolExecutor(4) as pool:
        outs = list(pool.map(lambda _: clips.make(tmp_path / "clips", "netease:7", str(src), 0.0, length=None),
                             range(4)))
    assert len(set(outs)) == 1 and outs[0].stat().st_size > 1000
    assert not list((tmp_path / "clips").glob("*.part.m4a"))


def test_for_you_starts_quickly(client):
    """YouTube Music's picks play from NetEase when NetEase has them; the first songs are made
    ahead; a song made already is served without asking its source again; nothing is converted."""
    hub = client.hub
    hub.db.add_track({"source": "ytmusic", "source_id": "seed", "title": "Seed", "artist": "Band",
                      "album": "", "duration": 2}, None)
    hub.db.q("UPDATE tracks SET status = 'ready', source = 'ytmusic', source_id = 'seed'")
    hub.netease.daily = lambda: []
    hub.netease.styles = lambda sid: []
    hub.youtube.radio = lambda vid, limit=15: [
        {"source": "ytmusic", "source_id": "yt2", "title": "VIP Song", "artist": "Someone", "album": "", "duration": 2},
        {"source": "ytmusic", "source_id": "yt9", "title": "Only Here", "artist": "Elsewhere", "album": "", "duration": 2}]
    sections = client.get("/v1/discover", headers=H).json()
    radio = next(s for s in sections if s["id"].startswith("radio:"))
    assert [(s["source"], s["source_id"]) for s in radio["songs"]] == [("netease", "2"), ("ytmusic", "yt9")]
    # made ahead in the background (the YouTube one can't be: the fake has no stream)
    end = time.time() + 30
    while not radio["songs"][0].get("ready") and time.time() < end:
        time.sleep(0.3)
        radio = next(s for s in client.get("/v1/discover", headers=H).json() if s["id"].startswith("radio:"))
    assert radio["songs"][0]["ready"] and not radio["songs"][1]["ready"]
    hub.netease.stream = lambda sid: (_ for _ in ()).throw(AssertionError("asked the source again"))
    r = client.get("/v1/listen/netease/2", headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"      # NetEase's MP3, as it was


def test_plays_choose_the_seeds_and_skips_are_left_out(client):
    """"Sounds like" follows the songs played most, any source (found on YouTube Music when it
    isn't from there); a song skipped within 15 s drops out of For You, also one already built."""
    hub = client.hub
    for sid, title in (("ne1", "Loved"), ("ne2", "Meh")):
        hub.db.add_track({"source": "netease", "source_id": sid, "title": title, "artist": title + " Band",
                          "album": "", "duration": 200}, None)
    hub.db.q("UPDATE tracks SET status = 'ready', source = origin_source, source_id = origin_id")
    ids = {r["title"]: r["id"] for r in hub.db.q("SELECT id, title FROM tracks")}
    hub.netease.daily = lambda: []
    hub.netease.styles = lambda sid: []
    hub.netease.search = lambda q, limit=8: []
    hub.youtube.search = lambda q, source, limit=8: [
        {"source": "ytmusic", "source_id": "ytLoved", "title": "Loved", "artist": "Loved Band", "duration": 200}]
    asked = []

    def radio(vid, limit=15):
        asked.append(vid)
        return [{"source": "ytmusic", "source_id": "r1", "title": "Bad One", "artist": "X", "album": "", "duration": 2},
                {"source": "ytmusic", "source_id": "r2", "title": "Good One", "artist": "Y", "album": "", "duration": 2}]
    hub.youtube.radio = radio
    plays = [{"kind": "play", "track_id": ids["Loved"], "source": "netease", "source_id": "ne1",
              "title": "Loved", "artist": "Loved Band"}] * 3
    plays += [{"kind": "skip", "track_id": ids["Meh"], "source": "netease", "source_id": "ne2",
               "title": "Meh", "artist": "Meh Band", "heard": 4}]
    assert client.post("/v1/plays", headers=H, json={"plays": plays}).json() == {"added": 4}
    sections = client.get("/v1/discover", headers=H, params={"refresh": True}).json()
    radios = [s for s in sections if s["id"].startswith("radio:")]
    assert [s["title"] for s in radios] == ["Sounds like Loved"] and asked == ["ytLoved"]
    assert radios[0]["subtitle"] == "You play this one a lot"
    assert [s["source_id"] for s in radios[0]["songs"]] == ["r1", "r2"]
    # skipped from For You: gone at once, and stays gone
    client.post("/v1/plays", headers=H, json={"plays": [
        {"kind": "skip", "source": "ytmusic", "source_id": "r1", "title": "Bad One", "artist": "X", "heard": 3}]})
    radios = [s for s in client.get("/v1/discover", headers=H).json() if s["id"].startswith("radio:")]
    assert [s["source_id"] for s in radios[0]["songs"]] == ["r2"]
    radios = [s for s in client.get("/v1/discover", headers=H, params={"refresh": True}).json()
              if s["id"].startswith("radio:")]
    assert [s["source_id"] for s in radios[0]["songs"]] == ["r2"]


def test_similar_songs_and_music_video(client):
    """The player's extras: songs like this one (not itself, NetEase's copy when there is one, marked
    when the library has it) and its video (the official one rather than a fan's)."""
    hub = client.hub
    hub.netease.search = lambda q, limit=8: []
    hub.youtube.radio = lambda vid, limit=15: [
        {"source": "ytmusic", "source_id": vid, "title": "Sunny", "artist": "Jay", "album": "", "duration": 200},
        {"source": "ytmusic", "source_id": "o1", "title": "Other One", "artist": "Band", "album": "", "duration": 2},
        {"source": "ytmusic", "source_id": "yt2", "title": "VIP Song", "artist": "Someone", "album": "", "duration": 2}]
    client.post("/v1/add", headers=H, json={"source": "ytmusic", "source_id": "yt2"})
    wait(client, lambda l: any(t["status"] == "ready" for t in l["tracks"]))
    got = client.get("/v1/similar", headers=H, params={"source": "ytmusic", "source_id": "sun1",
                                                        "title": "Sunny", "artist": "Jay"}).json()
    assert [s["source_id"] for s in got] == ["o1", "yt2"]
    assert got[0]["library_id"] is None and got[1]["library_id"]

    class FakeYT:
        def search(self, q, filter, limit):
            return [{"videoId": "fan1", "title": "Sunny cover by a fan", "artists": [{"name": "Fan"}], "duration": "3:20",
                     "videoType": "MUSIC_VIDEO_TYPE_UGC"},
                    {"videoId": "omv1", "title": "Jay - Sunny (Official MV)", "artists": [{"name": "Jay"}],
                     "duration": "3:22", "videoType": "MUSIC_VIDEO_TYPE_OMV"}]
    hub.youtube.yt = FakeYT()
    hub.youtube._cand = lambda r, source: __import__("musichub_server.sources.youtube", fromlist=["x"]).YouTube._cand(
        hub.youtube, r, source)
    mv = client.get("/v1/music_video", headers=H, params={"title": "Sunny", "artist": "Jay", "duration": 200}).json()
    assert mv["video_id"] == "omv1" and mv["thumbnail"].endswith("/omv1/hqdefault.jpg")
    assert client.get("/v1/video/bad id!", headers=H).status_code == 400



def wait_job(client, jid, status, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/v1/jobs/{jid}", headers=H).json()
        if job["status"] == status:
            return job
        time.sleep(0.2)
    raise AssertionError(f"job stayed {job['status']}: {job}")


def test_bilibili_video_and_episodes(client):
    """A video is its audio track; a video with episodes waits until one is picked."""
    j = client.post("/v1/share", headers=H, json={"text": "【晴天】 https://www.bilibili.com/video/BV1single000/"}).json()
    wait_job(client, j["id"], "done")
    lib = wait(client, lambda l: any(t["status"] == "ready" for t in l["tracks"]))
    t = lib["tracks"][0]
    assert (t["source"], t["source_id"], t["title"], t["artist"]) == ("bilibili", "BV1single000", "晴天 (Live)", "周杰伦")

    j = client.post("/v1/share", headers=H, json={"url": "https://b23.tv/abc"}).json()
    job = wait_job(client, j["id"], "choose")
    assert job["title"] == "演唱会全场" and job["choices"]["linked"] == 2
    assert [p["part"] for p in job["choices"]["pages"]] == ["开场", "第二首歌", "安可"]
    assert client.post(f"/v1/jobs/{j['id']}/choose", headers=H, json={"pages": []}).status_code == 400
    r = client.post(f"/v1/jobs/{j['id']}/choose", headers=H, json={"pages": [2]})
    assert r.status_code == 200
    wait_job(client, j["id"], "done")
    lib = wait(client, lambda l: sum(t["status"] == "ready" for t in l["tracks"]) == 2)
    t = next(t for t in lib["tracks"] if t["source_id"] == "BV1multi0000_p2")
    assert (t["title"], t["artist"], t["album"]) == ("第二首歌", "Band", "演唱会全场")
    assert client.post(f"/v1/jobs/{j['id']}/choose", headers=H, json={"pages": [3]}).status_code == 409


def test_lyrics_for_a_song_not_in_the_library(client, monkeypatch):
    from musichub_server import lyrics as lyr
    seen = {}

    def fake_find(meta, netease_id, netease, youtube=None, video_id=None):
        seen.update(meta=meta, netease_id=netease_id)
        return "[00:01.00]hello"
    monkeypatch.setattr(lyr, "find", fake_find)
    r = client.get("/v1/lyrics", params={"source": "netease", "source_id": "123", "title": "我还想她", "artist": "林俊杰"}, headers=H)
    assert r.status_code == 200 and r.text == "[00:01.00]hello"
    assert seen["netease_id"] == "123" and seen["meta"]["title"] == "我还想她"
    assert client.get("/v1/lyrics", headers=H).status_code == 400


def test_loudness_is_measured_and_kept(tmp_path):
    import shutil, subprocess
    from musichub_server import loudness
    from musichub_server.db import Database, track_json
    if shutil.which("ffmpeg"):
        tone = tmp_path / "tone.m4a"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                        "-af", "volume=0.5", str(tone)], check=True)
        v = loudness.measure(tone)
        assert v is not None and -35 < v < -20
    db = Database(tmp_path / "db.sqlite")
    tid = db.add_track({"title": "a", "artist": "b", "source": "netease", "source_id": "1"}, None)
    before = db.track(tid)
    db.set_loudness(tid, -8.5)
    after = db.track(tid)
    assert track_json(after)["loudness"] == -8.5
    assert after["rev"] > before["rev"] and after["updated_at"] == before["updated_at"]


def test_timed_lyrics_can_be_timed_again():
    from musichub_server import lyrics
    text = "[00:00.00] 作曲 : 高枫\n[00:14.08]\n[00:26.60]罗：你的双眼是否已经看见\n[ti:x]\n[00:32.65]最真的心它就在你身边"
    assert lyrics.untimed(text) == "罗：你的双眼是否已经看见\n最真的心它就在你身边"
    assert lyrics.is_live("只要有你(Live 2026)") and lyrics.is_live("晴天 现场版") and not lyrics.is_live("晴天")


def ready_song(client, sid="1"):
    tid = client.post("/v1/add", headers=H, json={"source": "netease", "source_id": sid}).json()["id"]
    wait(client, lambda l: any(t["id"] == tid and t["status"] in ("ready", "review") for t in l["tracks"]))
    return tid


def library_files(client):
    return sorted(p.name for p in client.hub.cfg.music_dir.rglob("*") if p.is_file())


def test_failed_replacement_keeps_the_song(client):
    client.put("/v1/settings", headers=H, json={"source_order": ["netease"]})
    tid = ready_song(client)
    client.post(f"/v1/tracks/{tid}/replace", headers=H, json={"source": "netease", "source_id": "2"})
    t = wait(client, lambda l: l["tracks"][0]["error"])["tracks"][0]
    assert t["status"] == "review" and t["source_id"] == "1"        # "failed" would take it off the phone
    assert client.get(f"/v1/tracks/{tid}/audio", headers=H).status_code == 200
    t = client.patch(f"/v1/tracks/{tid}", headers=H, json={"accept": True}).json()
    assert (t["status"], t["error"]) == ("ready", None)


def test_downloading_again_keeps_edits_and_the_file_name(client):
    tid = ready_song(client)
    client.patch(f"/v1/tracks/{tid}", headers=H, json={"title": "Sunny", "artist": "周杰伦", "album": "叶惠美"})
    client.post(f"/v1/tracks/{tid}/retry", headers=H)
    t = wait(client, lambda l: l["tracks"][0]["status"] == "ready")["tracks"][0]
    assert t["title"] == "Sunny" and library_files(client) == ["03 Sunny.flac"]
    client.post(f"/v1/tracks/{tid}/retry", headers=H)
    wait(client, lambda l: l["tracks"][0]["status"] == "ready")
    assert library_files(client) == ["03 Sunny.flac"]               # not "03 Sunny (2).flac"


def test_deleted_while_downloading_leaves_no_file(client):
    hub, real = client.hub, client.hub.netease.download

    def deleted_meanwhile(cand, dest):
        got = real(cand, dest)
        hub.delete(tid_of(), True)
        return got

    def tid_of():
        return hub.db.pending_tracks()[0]
    hub.netease.download = deleted_meanwhile
    tid = client.post("/v1/add", headers=H, json={"source": "netease", "source_id": "1"}).json()["id"]
    end = time.time() + 20
    while tid in hub._busy and time.time() < end:
        time.sleep(0.05)
    assert hub.db.track(tid) is None and library_files(client) == []
    assert not list(hub.tmp_dir.glob(f"{tid}*"))


def test_netease_down_does_not_fail_a_youtube_song(client):
    import httpx
    from musichub_server.sources.netease import NetEase
    real = NetEase(client.hub.cfg)
    real.http = httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused"))))
    client.hub.netease = real
    client.post("/v1/add", headers=H, json={"source": "ytmusic", "source_id": "yt2"})
    wait(client, lambda l: l["tracks"][0]["status"] == "ready")


def test_playlist_edit_keeps_songs_added_meanwhile(client):
    db = client.hub.db
    a, b, c = (db.add_track({"title": n}, None) for n in "abc")
    pid = db.add_playlist("p")
    db.set_playlist_tracks(pid, [a, b, c])          # the phone has seen a and b only, and takes b out
    client.patch(f"/v1/playlists/{pid}", headers=H, json={"track_ids": [a], "before": [a, b]})
    assert db.playlist_track_ids(pid) == [a, c]


def test_sync_never_skips_a_change(client):
    import threading
    db = client.hub.db
    tid, since, real = db.add_track({"title": "a"}, None), db.rev(), db.rev
    late = []

    def rev():      # a change arrives while the answer is being put together
        late.append(threading.Thread(target=db.update_track, args=(tid,), kwargs={"title": "b"}))
        late[0].start()
        time.sleep(0.2)
        return real()
    db.rev = rev
    got = db.changes(since)
    db.rev = real
    late[0].join()
    assert [t["title"] for t in db.changes(got["rev"])["tracks"]] == ["b"]


def test_fresh_youtube_cookies_survive_a_download(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import yt_dlp
    from musichub_server.sources.youtube import YouTube
    cookies = tmp_path / "y.txt"
    sent = []

    class Fake:
        def __init__(self, opts):
            self.file = Path(opts["cookiefile"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.file.write_text("rotated")

        def extract_info(self, url, download):
            if sent:
                cookies.write_text(sent[0])
            return {}
    monkeypatch.setattr(yt_dlp, "YoutubeDL", Fake)
    yt = YouTube.__new__(YouTube)
    yt.cfg = SimpleNamespace(youtube_cookies=cookies, pot_provider="")
    cookies.write_text("old")
    yt._ytdlp("u", {}, True)
    assert cookies.read_text() == "rotated"
    sent.append("fresh from the PC")
    yt._ytdlp("u", {}, True)
    assert cookies.read_text() == "fresh from the PC"


def test_old_for_you_is_shown_while_a_new_one_is_built(client):
    from musichub_server.discover import RETRY_S, Discover
    d = Discover(client.hub)
    d._build = lambda: ([{"id": "x", "songs": []}], False)
    assert d.sections()[0]["id"] == "x" and d._cache[0] - time.time() <= RETRY_S     # a section failed: soon again
    d._cache = (0, d._cache[1])
    built = []
    d._build = lambda: (time.sleep(0.3), built.append(1), ([{"id": "y", "songs": []}], True))[2]
    assert d.sections()[0]["id"] == "x" and not built
    end = time.time() + 5
    while not built and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.1)
    assert d.sections()[0]["id"] == "y"


def test_apple_song_plays_from_another_source(client):
    from types import SimpleNamespace
    song = {"source": "apple", "source_id": "99", "title": "晴天", "artist": "周杰伦", "album": "", "duration": 2}
    client.hub.apple = SimpleNamespace(details=lambda sid: dict(song, title=song["title"] if sid == "99" else "Nowhere"))
    assert client.get("/v1/listen/apple/99/loudness", headers=H).status_code == 404     # not made yet
    r = client.get("/v1/listen/apple/99", headers=H)
    assert r.status_code == 200 and len(r.content) > 1000
    assert client.hub._apple_as["99"] == ("netease", "1")
    assert client.get("/v1/listen/apple/99/loudness", headers=H).status_code == 200
    assert client.get("/v1/listen/apple/7", headers=H).status_code == 404
