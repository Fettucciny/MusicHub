from musichub_server import links, match


def test_youtube_links():
    assert links.parse("https://youtu.be/abc123?si=x") == links.Link("youtube", "song", "abc123", "https://youtu.be/abc123?si=x")
    l = links.parse("https://music.youtube.com/watch?v=XYZ&list=RDAMVM")
    assert (l.source, l.kind, l.id) == ("ytmusic", "song", "XYZ")
    l = links.parse("https://www.youtube.com/playlist?list=PL123")
    assert (l.source, l.kind, l.id) == ("youtube", "playlist", "PL123")
    l = links.parse("https://youtube.com/shorts/SHORT1")
    assert (l.kind, l.id) == ("song", "SHORT1")


def test_netease_links():
    l = links.parse("分享周杰伦的单曲《晴天》: https://music.163.com/song?id=186016&userid=1 (来自@网易云音乐)")
    assert (l.source, l.kind, l.id) == ("netease", "song", "186016")
    l = links.parse("https://music.163.com/#/playlist?id=24381616")
    assert (l.kind, l.id) == ("playlist", "24381616")
    l = links.parse("https://y.music.163.com/m/song?id=33894312&uct2=x")
    assert (l.kind, l.id) == ("song", "33894312")
    l = links.parse("分享单曲: https://163cn.tv/zA1b2C (来自@网易云音乐)")
    assert (l.source, l.kind) == ("netease", "short")


def test_apple_links():
    l = links.parse("https://music.apple.com/us/album/bohemian-rhapsody/1440650428?i=1440650711")
    assert (l.source, l.kind, l.id) == ("apple", "song", "1440650711")
    l = links.parse("https://music.apple.com/us/album/a-night-at-the-opera/1440650428")
    assert (l.kind, l.id) == ("album", "1440650428")
    l = links.parse("https://music.apple.com/us/playlist/todays-hits/pl.f4d106fed2bd41149aaacabb233eb5eb")
    assert (l.kind, l.id) == ("playlist", "pl.f4d106fed2bd41149aaacabb233eb5eb")


def test_text_and_unknown():
    assert links.parse("晴天 周杰伦") == links.Link("text", "query", "晴天 周杰伦")
    assert links.parse("https://example.com/x") is None
    assert links.parse("   ") is None


def test_match_prefers_studio_version():
    want = {"title": "晴天", "artist": "周杰伦", "duration": 269}
    studio = {"title": "晴天", "artist": "周杰伦", "duration": 269}
    live = {"title": "晴天 (Live)", "artist": "周杰伦", "duration": 300}
    other = {"title": "晴天", "artist": "某翻唱", "duration": 240}
    best, score = match.best(want, [live, other, studio])
    assert best is studio and score >= match.AUTO_ACCEPT
    assert match.score(want, live) < score and match.score(want, other) < score


def test_match_query_and_video_titles():
    assert match.score({"query": "晴天 周杰伦", "title": "晴天 周杰伦"}, {"title": "晴天", "artist": "周杰伦"}) >= match.AUTO_ACCEPT
    assert match.split_video_title("Queen – Bohemian Rhapsody (Official Video Remastered)") == ("Bohemian Rhapsody", "Queen")
    t, a = match.split_video_title("周杰伦 Jay Chou【晴天 Sunny Day】Official MV")
    assert t == "晴天 Sunny Day" and a.startswith("周杰伦")
    assert match.split_video_title("Some Song", "Artist - Topic") == ("Some Song", "Artist")
    assert match.score({"title": "Bohemian Rhapsody", "artist": "Queen"},
                       {"title": "Bohemian Rhapsody (Remastered 2011)", "artist": "Queen"}) >= match.REVIEW


def test_apple_playlist_page():
    import json
    from musichub_server.sources.apple import parse_playlist_page

    def track(i, title, artist, album, ms):
        return {"title": title, "duration": ms, "subtitleLinks": [{"title": artist}],
                "tertiaryLinks": [{"title": album}],
                "contentDescriptor": {"kind": "song", "identifiers": {"storeAdamID": str(i)}},
                "artwork": {"dictionary": {"url": "https://x/a.jpg/{w}x{h}bb.{f}"}}}

    data = {"data": [{"data": {"sections": [
        {"itemKind": "containerDetailHeaderLockup", "items": [{"title": "Favorite", "trackCount": 2}]},
        {"itemKind": "trackLockup", "items": [track(1, "晴天", "周杰伦", "叶惠美", 269000),
                                              track(2, "Song", "Artist", "Song - Single", 180500)]},
    ]}}]}
    html = f'<html><script type="application/json" id="serialized-server-data">{json.dumps(data)}</script></html>'
    name, songs, total = parse_playlist_page(html)
    assert (name, total, len(songs)) == ("Favorite", 2, 2)
    assert songs[0]["artist"] == "周杰伦" and songs[0]["duration"] == 269.0
    assert songs[1]["album"] == "Song" and songs[1]["artwork_url"] == "https://x/a.jpg/1200x1200bb.jpg"
    assert parse_playlist_page("<html></html>") == ("", [], None)


def test_apple_original_names():
    from musichub_server.sources.apple import _same_chinese, _vote
    assert _vote(["Frank Sinatra", "弗兰克・辛纳特拉", "法蘭克辛納屈", "フランク・シナトラ", "프랭크 시나트라"]) == "Frank Sinatra"
    assert _vote(["Daqiang Hu", "胡大墙", "胡大牆", "胡大墙", "胡大墙"]) == "胡大墙"
    assert _vote(["Barbra Streisand", "BARBRA STREISAND", "BARBRA STREISAND"]) == "Barbra Streisand"
    assert _vote(["KOYOTE", "???", "???"]) == "KOYOTE"
    assert _same_chinese("周杰伦", "周杰倫") and _same_chinese("萧敬腾", "蕭敬騰")
    assert not _same_chinese("弗兰克・辛纳特拉", "法蘭克辛納屈") and not _same_chinese("泰勒·斯威夫特", "泰勒絲")


def test_safe_file_names():
    from musichub_server.files import safe
    assert safe("ᅠ" * 200, "Untitled") == "Untitled"            # only invisible filler
    long = safe("恋" * 200, "x")
    assert len(long.encode()) <= 150 and set(long) == {"恋"}
    assert safe("a/b: c?", "x") == "a_b_ c_"


def test_sounds_like_leaves_out_the_seed():
    from musichub_server.discover import _key, _like
    seed = _key("Without You — Acoustic Version", "高爾宣")
    assert _like(_key("So Bad", "高爾宣OSN"), seed)
    assert _like(_key("Without You", "Someone"), seed)
    assert not _like(_key("離開我的依賴", "王艷薇"), seed)


def test_lyrics_line_up_with_what_was_heard():
    from musichub_server import align
    lines = ["作词 : 某人", "故事的小黄花", "从出生那年就飘着", "童年的荡秋千", "随记忆一直晃到现在"]
    # the transcript: line 2 misheard a little, line 3 not heard at all, credits never sung
    heard = []
    for text, start in (("故事的小黄花", 20.0), ("从出生那年就飘", 25.0), ("随记忆一直晃到现在", 40.0)):
        heard += [(c, start + i * 0.3) for i, c in enumerate(text)]
    times, share = align.line_times(lines, heard, 200.0)
    assert share == 0.6
    assert times[1] == 20.0 and times[2] == 25.0 and times[4] == 40.0
    assert 25.0 < times[3] < 40.0                     # between its neighbours
    assert times[0] == 17.0                           # before the first heard line
    lrc = align.to_lrc(lines, times)
    assert lrc.startswith(align.MARK) and "[00:20.00]故事的小黄花" in lrc
    assert align.language("故事的小黄花从出生那年就飘着童年的荡秋千") == "zh"
    assert align.language("きみの声が聞こえるよ ずっと待っていたよ") == "ja"
