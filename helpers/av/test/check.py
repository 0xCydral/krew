"""All checks, each in a process of its own, several at a time: check.py BINARY FOLDER [name…]"""
import array, base64, json, math, os, re, shutil, signal, struct, subprocess, sys, tempfile, threading, time, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helper import Fail, Helper, tone, mapping_exists
from files import SECRET, SECRET_URL

WINDOWS = os.name == "nt"
for _stream in (sys.stdout, sys.stderr):
    try: _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError): pass
BINARY = FOLDER = MEDIA = None
SLOW = float(os.environ.get("SLOW", "1"))   # sanitizers take their time
tests = {}
skip = {}                                    # name -> why, for checks this system cannot run

def test(f):
    tests[f.__name__] = f
    return f

def ok(what, *why):
    if not what: raise Fail(" ".join(str(w) for w in why) or "not so")

def near(a, b, by, what=""):
    ok(abs(a - b) <= by, what, a, "is not near", b)

def is_colour(c, want, by=40):
    ok(all(abs(x - y) <= by for x, y in zip(c, want)) and c[3] == 255, "colour", c, "not", want)

RED, BLUE = (255, 0, 0), (0, 0, 255)

def web():
    from files import Web
    return Web(MEDIA)

def play(who, url, id="p", **f):
    who.do("play", **{"id": id, "url": url, "at": 0, "loop": False, "quiet": False, "film": True, "w": 320, "h": 320, **f})

# ---- the player

@test
def film_plays():
    w, h = web(), Helper(BINARY, FOLDER)
    s = h.heard_from()
    play(h, w.url + "film.mp4")
    f = h.wait(on="film", key="play:p")
    if WINDOWS:
        ok(re.fullmatch(r"Local\\krew-av-\d+-\d+-[0-9a-f]{16}", f["path"]) and f["size"] > 64, "film", f)
    else:
        ok(f["path"].startswith(FOLDER) and os.stat(f["path"]).st_mode & 0o777 == 0o600)
    h.wait(on="frame", w=320, h=180)
    time.sleep(0.5)
    is_colour(h.colour("play:p", .25, .5), RED)
    is_colour(h.colour("play:p", .75, .5), BLUE)
    e = h.wait(on="end", id="p")
    ok(e["why"] == "")
    h.wait(on="dark", key="play:p")
    ts = h.all(on="time")
    near(ts[-1]["at"], 4, 0.15); near(ts[-1]["of"], 4, 0.15)
    ok(14 <= len(ts) <= 22, "times", len(ts))
    n = len(h.all(on="frame"))
    ok(n >= 100 / SLOW, "frames", n)
    pure, loud = tone(h.heard(s), 440)
    ok(pure > 0.98 and loud > 0.02, "tone", pure, loud)
    ok(len(w.asked) <= 3, w.asked)
    h.close()
    if WINDOWS:
        ok(not mapping_exists(f["path"]), "shared memory left behind", f["path"])
        ok(not [x for x in os.listdir(FOLDER) if x.startswith("krew")], "left behind", os.listdir(FOLDER))
    else:
        ok(not [x for x in os.listdir(FOLDER) if x.startswith("krew")], "left behind", os.listdir(FOLDER))

@test
def pause_seek_loop_volume():
    w, h = web(), Helper(BINARY, FOLDER)
    play(h, w.url + "film.mp4")
    h.wait(on="time", at=lambda a: a > 0.5)
    h.do("hold", id="p", on=True)
    at = h.wait(on="time", held=True)["at"]
    time.sleep(0.4)
    s, i = h.heard_from(), len(h.events)
    time.sleep(0.6)
    ok(tone(h.heard(s), 440)[1] < 1e-4, "sound while held")
    ok(not h.all(since=i, on="frame"), "pictures while held")
    h.mark()
    h.do("seek", id="p", to=3)               # a held film shows the new place
    near(h.wait(on="time", held=True)["at"], 3, 0.2)
    h.wait(on="frame")
    h.do("hold", id="p", on=False)
    h.wait(on="end", why="")
    # Round and round, from a place in the middle, with the volume down
    h.mark()
    play(h, w.url + "film.mp4", at=3.4, loop=True)
    near(h.wait(on="time")["at"], 3.4, 0.3)
    h.wait(on="time", at=lambda a: a < 1)
    h.wait(on="frame")
    s = h.heard_from(); time.sleep(0.5); full = tone(h.heard(s), 440)
    h.do("loud", id="p", to=50); time.sleep(0.4)
    s = h.heard_from(); time.sleep(0.5); half = tone(h.heard(s), 440)
    ok(full[0] > .9 and half[0] > .9)
    near(half[1] / full[1], 0.25, 0.05, "volume")
    h.do("loud", id="p", to=0); time.sleep(0.4)
    s = h.heard_from(); time.sleep(0.4); ok(tone(h.heard(s), 440)[1] < 1e-4)
    ok(not h.all(on="end"))
    h.do("stop", id="p")
    h.wait(on="dark")
    h.none(0.4, on="end")
    # Without sound, and without pictures
    h.mark(); play(h, w.url + "film.webm", film=False); h.wait(on="end", why="", timeout=4)
    # Back to the start after the end
    h.mark(); play(h, w.url + "mute.mp4"); h.wait(on="end", why=""); h.close()

@test
def many_formats():
    w, h = web(), Helper(BINARY, FOLDER)
    play(h, w.url + "film.webm", id="webm")
    play(h, w.url + "turned.mp4", id="turned", w=200, h=200)
    h.wait(on="frame", key="play:webm", w=320, h=180)
    h.wait(on="frame", key="play:turned", w=150, h=200)
    time.sleep(0.3)
    is_colour(h.colour("play:webm", .25, .5), RED); is_colour(h.colour("play:webm", .75, .5), BLUE)
    a, b = h.colour("play:turned", .5, .2), h.colour("play:turned", .5, .8)
    ok({a[0] > 200, b[0] > 200} == {True, False} and {a[2] > 200, b[2] > 200} == {True, False}, "not turned", a, b)
    h.wait(on="end", id="webm", why=""); h.wait(on="end", id="turned", why="")
    for name, hz, film in [("tone.ogg", 880, True), ("tone.mp3", 520, False), ("tone.wav", 700, False), ("film.mp4", 440, False)]:
        h.mark(); s = h.heard_from()
        play(h, w.url + name, film=film)
        h.wait(on="time", at=lambda a: a > 0.7)
        h.do("stop", id="p")
        time.sleep(0.2)
        got = h.heard(s)
        loud = [i for i, v in enumerate(got) if abs(v) > 0.01]
        ok(tone(got[loud[0]:loud[-1]], hz)[0] > 0.97, name, tone(got[loud[0]:loud[-1]], hz))
        ok(not h.all(on="frame"), "pictures of a sound")
    h.mark(); s = h.heard_from()
    play(h, w.url + "film.mp4", quiet=True)
    h.wait(on="time", at=lambda a: a > 0.5)
    ok(tone(h.heard(s), 440)[1] < 1e-4, "not quiet")
    h.close()

@test
def bad_files():
    w, h = web(), Helper(BINARY, FOLDER)
    bad = [w.url + x for x in ["none.mp4", "noise.mp4", "list.m3u8", "concat.txt", "tofile/film.mp4"]]
    bad += [SECRET_URL, SECRET, "concat:" + SECRET, "ftp://127.0.0.1/x", "", "http://127.0.0.1:1/x.mp4", "data:video/mp4,xx"]
    for i, url in enumerate(bad): play(h, url, id=f"bad{i}")
    for i, name in enumerate(["bent.mp4", "cut.webm"]): play(h, w.url + name, id=f"part{i}")      # as far as they go
    kinds = ["moved/", "norange/", "slow/", "breaks/"]
    for kind in kinds: play(h, w.url + kind + "film.webm", id=kind)
    for i, url in enumerate(bad): ok(h.wait(on="end", id=f"bad{i}", timeout=12)["why"], url, "went well?")
    for i in range(2): h.wait(on="end", id=f"part{i}", timeout=12)
    for kind in kinds:
        ok(h.wait(on="end", id=kind, timeout=12)["why"] == "", kind)
        ok(len(h.all(on="frame", key="play:" + kind)) > 20 / SLOW, kind, "frames")
    ok(not [a for a in w.asked if os.path.basename(SECRET) in a[0]])
    h.close()

@test
def waits_for_seen():
    w, h = web(), Helper(BINARY, FOLDER)
    h.auto = False
    play(h, w.url + "film.mp4", loop=True)
    h.wait(on="frame"); before = h.picture("play:p"); time.sleep(1)
    ok(len(h.all(on="frame")) == 1 and h.picture("play:p") == before, "changed under us")
    h.mark(); h.do("seen", key="play:p"); h.wait(on="frame", timeout=1)
    cpu = h.cpu(); time.sleep(0.5)
    h.close()

@test
def sounds():
    w, h = web(), Helper(BINARY, FOLDER)
    s = h.heard_from()
    h.do("sound", url=w.url + "tone.ogg", gain=100)
    time.sleep(1.2)
    ok(tone(h.heard(s)[24000:], 880)[0] > 0.97, "soundboard")
    time.sleep(1.5)
    for what in ["join", "leave", "mute", "unmute"]:
        s = h.heard_from(); h.do("chime", what=what); time.sleep(0.9)
        got = h.heard(s); peak = max(map(abs, got))
        ok(0.02 < peak < 0.7, what, peak)
        ok(max(map(abs, got[-2400:])) < 0.01, what, "does not end")
    s = h.heard_from(); h.do("chime", what="ring"); time.sleep(4)
    got = h.heard(s); ok(max(map(abs, got[96000:])) > 0.02, "ring goes on")
    h.do("chime", what="off"); time.sleep(0.4)
    s = h.heard_from(); time.sleep(0.5); ok(max(map(abs, h.heard(s))) < 1e-4, "ring ends")
    h.do("sound", url=w.url + "none.ogg", gain=100); h.do("sound", url=SECRET_URL, gain=100)
    time.sleep(0.3); h.do("devices"); h.wait(on="devices")
    h.close()

# ---- the microphone

@test
def recording():
    h = Helper(BINARY, FOLDER, mic="tone:440")
    # Windows lets recordings go straight into %TEMP%, as a new .ogg file; Linux into the runtime folder.
    stamp = f"{os.getpid()}-{int(time.time() * 1000)}"
    if WINDOWS:
        path = os.path.join(tempfile.gettempdir(), f"krew-av-rec-{stamp}.ogg")
        second = os.path.join(tempfile.gettempdir(), f"krew-av-rec-{stamp}-2.ogg")
    else:
        path = os.path.join(FOLDER, "say.ogg")
        second = path + "2"
    h.do("record", path=path)
    h.wait(on="level", to=lambda v: v > 40)
    time.sleep(2)
    h.do("recorded", keep=True)
    e = h.wait(on="recorded", path=path)
    near(e["secs"], 2.05, 0.4)
    wave = base64.b64decode(e["wave"])
    ok(8 <= len(wave) <= 256 and max(wave) > 60, "wave", len(wave), max(wave))
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,channels:format=duration", "-of", "json", path], capture_output=True, check=True)
    j = json.loads(p.stdout)
    ok(j["streams"][0]["codec_name"] == "opus" and not p.stderr, p)
    near(float(j["format"]["duration"]), e["secs"], 0.05, "duration")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "1", "-ar", "48000", "-"], capture_output=True, check=True)
    a = array.array("f"); a.frombytes(raw.stdout); ok(tone(a[9600:], 440)[0] > 0.95 and not raw.stderr)
    h.mark(); h.do("record", path=second); time.sleep(0.5); h.do("recorded", keep=False)
    h.none(0.4, on="recorded"); ok(not os.path.exists(second))
    n = len(h.events); time.sleep(0.5); ok(not h.all(since=n, on="level"), "level afterwards")
    if WINDOWS:
        def refused(bad, what):
            h.mark()
            h.do("record", path=bad)
            e = h.wait(on="trouble", timeout=3)
            ok(e.get("text") == "Could not write the recording.", what, e)
            time.sleep(0.2)
            ok(not h.all(on="level"), what, "started recording")
        sub = tempfile.mkdtemp(prefix="krew-av-sub-")
        sub_file = os.path.join(sub, "sub.ogg")
        outside = os.path.join(os.path.dirname(os.path.normpath(tempfile.gettempdir())), f"krew-av-outside-{stamp}.ogg")
        existing = os.path.join(tempfile.gettempdir(), f"krew-av-exists-{stamp}.ogg")
        kept = b"not a recording\n"
        try:
            with open(existing, "wb") as f: f.write(kept)
            refused(sub_file, "in a sub-folder")
            ok(not os.path.exists(sub_file), "made a recording in a sub-folder", sub_file)
            refused(outside, "outside the temporary folder")
            ok(not os.path.exists(outside), "made a file outside the temporary folder", outside)
            refused(existing, "over an existing file")
            with open(existing, "rb") as f: ok(f.read() == kept, "changed the existing file")
        finally:
            shutil.rmtree(sub, ignore_errors=True)
            for x in (existing, outside):
                if os.path.exists(x): os.remove(x)
    else:
        h.do("record", path="/nowhere/x.ogg"); h.wait(on="trouble")
    h.close()
    if WINDOWS:
        for x in (path, second):
            if os.path.exists(x): os.remove(x)

@test
def try_mic():
    """What is said comes back once, and then the microphone is let go of."""
    h = Helper(BINARY, FOLDER, mic="tone:440")
    h.do("mute", on=True); h.do("deaf", on=True)
    h.do("try", what="hear"); h.wait(on="level", to=lambda v: v > 40)
    time.sleep(1.5); ok(tone(h.heard(0), 1)[1] < 1e-4, "heard while speaking")
    s = h.heard_from(); h.do("try", what="play")
    near(h.wait(on="try", what="plays")["secs"], 2.1, 0.5)
    ok(h.wait(on="try", what="over")["heard"])
    got = h.heard(s); loud = [i for i in range(0, len(got) - 480, 480) if max(map(abs, got[i:i + 480])) > 0.05]
    near(len(loud) / 100, 1.6, 0.5, "how long it is"); ok(tone(got[loud[5]:loud[-5]], 440)[0] > 0.95, "it is something else")
    n = len(h.events); time.sleep(0.5); ok(not h.all(since=n, on="level"), "level afterwards")
    # Nothing gets through a gate that stays shut; and one may think better of it.
    h.do("input", device="tone:440", gain=100, gate=99, noise="off", echo=False, hold=False)
    h.mark(); h.do("try", what="hear"); time.sleep(0.5); h.do("try", what="play"); ok(not h.wait(on="try")["heard"])
    h.mark(); h.do("try", what="hear"); time.sleep(0.2); h.do("try", what="stop"); h.wait(on="try", what="over")
    h.do("try", what="stop"); h.do("try", what="play"); h.none(0.3, on="try")
    # A microphone that is not there ends it at once
    h.do("input", device="gone", gain=100, gate=1, noise="off", echo=False, hold=False)
    h.mark(); h.do("try", what="hear"); h.wait(on="trouble"); ok(not h.wait(on="try", what="over", timeout=2)["heard"])
    # By itself after a while; another microphone meanwhile does no harm
    h.do("input", device="beep:440", gain=100, gate=1, noise="off", echo=False, hold=False)
    h.mark(); h.do("try", what="hear"); time.sleep(3)
    h.do("input", device="tone:440", gain=100, gate=1, noise="off", echo=False, hold=False)
    ok(8 < h.wait(on="try", what="plays", timeout=13)["secs"] <= 10); h.do("try", what="stop"); ok(h.wait(on="try", what="over")["heard"])
    h.close()

# ---- calls

def server(**f):
    from server import Server
    return Server(**f)

def person(user, mic="quiet:", **f):
    h = Helper(BINARY, FOLDER, name="u" + user, mic=mic, **f)
    h.user = user
    return h

def join(h, s, room="500", kind="voice", own=False, up=True, session=None, id="c", group=None):
    h.do("call", id=id, kind=kind, endpoint=s.endpoint, server=room, channel="77", user=h.user, session=session or f"s{h.user}",
         token="tok-" + h.user, group=group or "77", own=own)
    if up: return h.wait(on="call", id=id, state="up")

def hears(h, *pitches, seconds=1.0, pure=0.93, tries=4):
    """The sound of the next second is made of these tones and nothing else."""
    for i in range(tries):                                  # what is still changing gets another chance
        s = h.heard_from(); time.sleep(seconds)
        got = h.heard(s)
        parts = [tone(got, hz)[0] for hz in pitches]
        if pitches and sum(parts) > pure and min(parts) > 0.5 / len(pitches) * pure: return tone(got, 1)[1]
        if not pitches and tone(got, 1)[1] < 1e-3: return 0
    raise Fail(f"{h.name} hears", parts, "of", pitches, "loud", tone(got, 1)[1])

def plain_call(modes):
    s = server(dave=0, modes=modes)
    a, b = person("1", "tone:440"), person("2", "tone:1000")
    ok(join(a, s)["secure"] is False)
    a.wait(on="talk", user="1", **{"is": True})
    join(b, s)
    ok(a.wait(on="talk", user="2", **{"is": True})["id"] == "c"); b.wait(on="talk", user="1", **{"is": True})
    full = hears(a, 1000); hears(b, 440)
    ok(a.wait(on="ping")["ms"] < 100)
    c = s.conn("500", "1")
    ok(c.mode == modes[0], c.mode); ok(c.speaking[:2] == [0, 1], c.speaking); ok(s.bad_packets == 0)
    return s, a, b, full

@test
def stream_loudness():
    """What somebody shows is as loud as it was set, whatever their voice is set to."""
    s = server(dave=0)
    a, b = person("1"), person("2", "tone:1000")
    join(a, s, kind="stream", id="s2"); join(b, s)
    full = hears(a, 1000)
    a.do("volume", user="2", to=0); time.sleep(0.3)
    near(hears(a, 1000) / full, 1, 0.1, "what they show went with the voice")
    a.do("volume", user="2", stream=True, to=50); time.sleep(0.3)
    near(hears(a, 1000) / full, 0.25, 0.05, "volume")
    a.do("volume", user="2", stream=True, to=0); time.sleep(0.3); hears(a)
    a.close(); b.close()

@test
def voices():
    """Each person's loudness as heard before our own volume, ten times a second while anybody speaks; zero once when quiet."""
    weak, strong = FOLDER + "/weak.f32", FOLDER + "/strong.f32"
    array.array("f", [0.05 * math.sin(2 * math.pi * 330 * i / 48000) for i in range(48000)]).tofile(open(weak, "wb"))
    array.array("f", [0.15 * math.sin(2 * math.pi * 550 * i / 48000) for i in range(48000)]).tofile(open(strong, "wb"))
    s = server(dave=0)
    a, b, c, d = person("1"), person("2"), person("3"), person("4")
    [join(x, s) for x in (a, b, c, d)]
    a.mark(); time.sleep(0.5)
    ok(not a.all(on="voices"), "voices while quiet", a.all(on="voices")[:2])
    b.do("input", device="wave:" + weak, gain=100, gate=1, noise="off", echo=False, hold=False)
    c.do("input", device="wave:" + strong, gain=100, gate=1, noise="off", echo=False, hold=False)
    time.sleep(1.0); a.mark(); time.sleep(1.5)
    evs = a.all(on="voices")
    ok(12 <= len(evs) <= 18, "voices a second", len(evs))
    ok(all(e["id"] == "c" and "1" not in e["all"] and e["all"].get("4") == 0 and {"2", "3"} <= set(e["all"]) for e in evs),
       "voices fields", evs[:2])
    last = evs[-1]["all"]
    ok(45 <= last["2"] <= 60 and 60 <= last["3"] <= 76 and last["3"] >= last["2"] + 8, "loudness not by strength", last)
    # Before the person's own loudness: turning user 2 down does not change what is shown for them.
    a.do("volume", user="2", to=0); time.sleep(0.6); a.mark(); time.sleep(0.8)
    evs = a.all(on="voices")
    ok(evs and evs[-1]["all"]["2"] >= 45 and evs[-1]["all"]["3"] >= 60, "own volume changed voices", evs[-1] if evs else None)
    a.do("volume", user="2", to=100)
    # Muted: one last event with every value 0, then nothing.
    b.do("mute", on=True); c.do("mute", on=True)
    a.wait(on="voices", all=lambda v: v.get("2") == 0 and v.get("3") == 0 and v.get("4") == 0, timeout=5)
    time.sleep(0.4); a.mark(); time.sleep(0.8)
    ok(not a.all(on="voices"), "voices after quiet", a.all(on="voices")[:2])
    # A stream call has none, though somebody is heard in it.
    s2 = server(dave=0)
    v, talk = person("5"), person("6", "tone:1000")
    join(v, s2, kind="stream", id="s5"); join(talk, s2)
    hears(v, 1000, seconds=1.0, pure=0.95)
    v.mark(); time.sleep(1.0)
    ok(not v.all(on="voices"), "voices for a stream", v.all(on="voices")[:2])
    [x.close() for x in (a, b, c, d, v, talk)]

@test
def call_plain():
    s, a, b, full = plain_call(["aead_aes256_gcm_rtpsize", "aead_xchacha20_poly1305_rtpsize"])
    a.do("volume", user="2", to=50); time.sleep(0.3)
    near(hears(a, 1000) / full, 0.25, 0.05, "volume")
    a.do("volume", user="2", to=100)
    a.do("volume", user="2", stream=True, to=0); time.sleep(0.3)
    near(hears(a, 1000) / full, 1, 0.1, "the voice went with what they show")
    a.do("volume", user="2", stream=True, to=100)
    b.mark(); a.mark(); a.do("mute", on=True)
    time.sleep(0.4); hears(b)
    ok([e["is"] for e in b.all(on="talk", user="1")] == [False], "no word of the end")
    ok([e["is"] for e in a.all(on="talk", user="1")] == [False])
    ok(s.conn("500", "1").audio[-1][4] == b"\xf8\xff\xfe", "no silence at the end")
    a.do("mute", on=False); hears(b, 440)
    a.do("deaf", on=True); time.sleep(0.4); hears(a); hears(b)
    a.do("deaf", on=False); hears(a, 1000)
    b.do("input", device="tone:1000", gain=100, gate=1, noise="off", echo=False, hold=True); time.sleep(0.5); hears(a)
    b.do("talk", on=True); hears(a, 1000)
    b.do("talk", on=False); time.sleep(0.4); hears(a)
    a.mark(); b.do("hang", id="c")
    e = b.wait(on="call", state="ended"); ok(e["why"] == "" and e["code"] == 0)
    time.sleep(0.3); ok("2" not in s.rooms["500"].conns)
    ok(a.memory()["Rss:"] and a.cpu() < 6 * SLOW)
    a.close(); b.close()
    ok(not s.rooms["500"].conns, "left without a word")

@test
def call_only_listening():
    """Who has not made a sound since they came hears the others all the same."""
    for dave in (0, 1):
        s = server(dave=dave)
        a, b = person("1"), person("2", "tone:1000")
        join(a, s); join(b, s)
        a.wait(on="talk", user="2", **{"is": True})
        hears(a, 1000)
        ok(not s.conn("500", "1").audio, "sent something itself")
        a.close(); b.close()

@test
def call_xchacha():
    s, a, b, _ = plain_call(["aead_xchacha20_poly1305_rtpsize"])
    a.close(); b.close()

def encrypted(s, room, user, n=20):
    got = [x[4] for x in s.conn(room, user).audio[-n:]]
    return sum(p.endswith(b"\xfa\xfa") for p in got) >= n - 5

@test
def call_encrypted():
    s = server()
    a, b, c = person("11", "tone:440"), person("22", "tone:1000"), person("33", "quiet:")
    ok(join(a, s)["secure"] is True)
    join(b, s)
    hears(a, 1000); hears(b, 440)
    room = s.rooms["500"]
    ok(room.epoch == 1 and room.leaves[0] and set(room.leaves) == {"11", "22"}, room.log)
    ok(encrypted(s, "500", "11") and encrypted(s, "500", "22"), "sent in the clear")
    join(c, s); hears(c, 440, 1000); hears(a, 1000)
    ok(room.epoch == 2 and len(room.leaves) == 3, room.log)
    c.do("hang", id="c"); c.wait(on="call", state="ended")
    time.sleep(0.5); ok(room.epoch == 3, room.log); hears(b, 440); hears(a, 1000)
    join(c, s, session="again"); hears(c, 440, 1000); ok(room.epoch == 4)
    a.do("hang", id="c"); time.sleep(0.6); hears(c, 1000); ok(room.epoch == 5, room.log)
    ok(encrypted(s, "500", "22") and all(x.invalids == 0 for x in room.conns.values()))
    [x.close() for x in (a, b, c)]

@test
def call_encryption_changes():
    s = server(); s.revoke_first = True
    a, b, c = person("11", "tone:440"), person("22", "tone:1000"), person("33")
    join(a, s); join(b, s); join(c, s)
    hears(c, 440, 1000); s.revoke_first = False
    room = s.rooms["500"]
    # Down to no encryption and up again, without a gap that lasts
    a.mark(); s.call(room.downgrade); ok(a.wait(on="call", state="up")["secure"] is False)
    hears(c, 440, 1000); ok(not encrypted(s, "500", "11"))
    a.mark(); s.call(room.upgrade); ok(a.wait(on="call", state="up")["secure"] is True)
    hears(c, 440, 1000); ok(encrypted(s, "500", "11") and encrypted(s, "500", "22"))
    # A commit and a welcome that arrive broken: each asks to be added anew
    c.do("hang", id="c"); time.sleep(0.5)
    s.spoil = "33"; join(c, s, session="z"); hears(c, 440, 1000)
    ok(s.conn("500", "33").invalids == 1, "invalid", s.conn("500", "33").invalids, room.log)
    c.do("hang", id="c"); time.sleep(0.5)
    s.spoil = "11"; join(c, s, session="zz"); hears(c, 440, 1000); hears(b, 440)
    ok(s.conn("500", "11").invalids == 1, room.log)
    [x.close() for x in (a, b, c)]

@test
def call_bad_line():
    s = server(); s.loss, s.reorder = 0.05, 0.15
    a, b = person("1", "tone:440"), person("2")
    join(a, s); join(b, s)
    hears(b, 440, seconds=2, pure=0.85)
    got = b.heard(b.heard_from() - 48000 * 8)
    quiet = sum(1 for i in range(0, len(got) - 480, 480) if max(map(abs, got[i:i + 480])) < 0.005)
    ok(quiet <= 2, "gaps", quiet)
    a.close(); b.close()

@test
def call_moves():
    s, t = server(), server(dave=0)
    a, b = person("1", "tone:440"), person("2", "tone:1000")
    join(a, s); join(b, s); hears(a, 1000)
    a.mark(); b.mark()
    a.do("call", id="c", kind="voice", endpoint=t.endpoint, server="500", channel="78", user="1", session="s1", token="tok-1", group="78", own=False)
    a.wait(on="call", state="again"); ok(a.wait(on="call", state="up")["secure"] is False)
    join(b, t); hears(a, 1000); hears(b, 440)
    end = time.monotonic() + 3 * SLOW
    while s.rooms["500"].conns: ok(time.monotonic() < end, "still at the old place"); time.sleep(0.02)
    ok(not a.all(on="call", state="ended"))
    a.close(); b.close()

@test
def call_resumes():
    s = server(beat=1000)
    a, b = person("1", "tone:440"), person("2", "tone:1000")
    join(a, s); join(b, s); hears(a, 1000)
    a.mark(); s.cut("500", "1")
    a.wait(on="call", state="again"); a.wait(on="call", state="up")
    c = s.conn("500", "1"); ok(c.resumes == 1 and len(s.identified) == 2)
    ok(c.beats and c.beats[-1]["seq_ack"] >= 0, c.beats)
    hears(a, 1000); hears(b, 440)
    a.mark(); s.kick("500", "1", 4015)           # the server crashed: resume, which it refuses with 4006, then anew
    a.wait(on="call", state="again"); a.wait(on="call", state="up")
    ok(len(s.identified) == 3); hears(a, 1000); hears(b, 440)
    a.close(); b.close()

@test
def call_ends():
    s = server()
    a, b, c = person("1"), person("2"), person("3")
    join(a, s); s.kick("500", "1", 4014)
    e = a.wait(on="call", state="ended"); ok(e["code"] == 4014 and e["why"])
    for x, code in ((b, 4017), (c, 4006)):
        s.refuse = code; join(x, s, up=False)
        e = x.wait(on="call", state="ended"); ok(e["code"] == code and e["why"], e)
    ok(b.wait(on="call", state="ended")["why"] != c.wait(on="call", state="ended")["why"])
    s.refuse = None; a.mark(); join(a, s, session="new")        # and it can call again
    a.do("hang", id="c"); a.do("call", id="c", kind="voice", endpoint=s.endpoint, server="500", channel="77", user="1", session="new2", token="tok-1", group="77", own=False, turn=9)
    e = a.wait(on="call", state="ended"); ok("turn" not in e, e); e = a.wait(on="call", state="joining", since=a.events.index(e)); ok(e["turn"] == 9, e)
    [x.close() for x in (a, b, c)]

@test
def call_nobody_there():
    s = server(); s.silent = True
    a, b = person("1"), person("2")
    class Gone: endpoint = "ws://127.0.0.1:1"
    join(a, Gone, up=False); join(b, s, up=False)
    e = a.wait(on="call", state="ended", timeout=30); ok(e["why"], e)
    t = time.monotonic(); b.do("hang", id="c"); b.wait(on="call", state="ended"); ok(time.monotonic() - t < 1, "slow to leave")
    ok(a.cpu() < 1 * SLOW)
    a.close(); b.close()

def speech(noise=0.002):
    """Somebody who says a few words between pauses, in a room with a little noise; and the noise alone."""
    import glob, random
    paths = [FOLDER + "/speech.f32", FOLDER + "/noise.f32"]
    files = sorted(glob.glob("/usr/share/sounds/alsa/*_*.wav"))
    if not files and not WINDOWS: return None
    r, said, spans = random.Random(1), array.array("f"), []
    if files:
        for f in files[:5]:
            a = array.array("f"); a.frombytes(subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-f", "f32le", "-ac", "1", "-ar", "48000", "-"], capture_output=True, check=True).stdout)
            said.extend(a); said.extend([0.0] * 48000)
    else:
        # Windows has no alsa samples; ffmpeg's flite speaks a few short lines for the gate to hear.
        for words in ["one two three", "hello there", "the quick brown fox", "testing one two", "good morning"]:
            said_pcm = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"flite=text='{words}':voice=slt",
                                       "-f", "f32le", "-ac", "1", "-ar", "48000", "-"], capture_output=True)
            if said_pcm.returncode != 0 or not said_pcm.stdout: return None
            a = array.array("f"); a.frombytes(said_pcm.stdout)
            said.extend(a); said.extend([0.0] * 48000)
    hiss = array.array("f", [r.gauss(0, noise) for _ in range(len(said))])
    array.array("f", [x + y for x, y in zip(said, hiss)]).tofile(open(paths[0], "wb"))
    array.array("f", [4 * x for x in hiss]).tofile(open(paths[1], "wb"))
    return ["wave:" + p for p in paths]

@test
def try_quiet_mic():
    """A microphone that is turned far down still lets the words through, and not the room."""
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    said, got = array.array("f"), {}
    said.frombytes(open(mics[0][5:], "rb").read())
    said = said[:48000 * 5]
    def go(name, by, **how):
        path = f"{FOLDER}/{name}.in"; array.array("f", [x * by for x in said]).tofile(open(path, "wb"))
        h = Helper(BINARY, FOLDER, name=name); h.do("input", device="wave:" + path, gain=100, gate=0, echo=True, hold=False, **how)
        h.do("try", what="hear"); time.sleep(5); s = h.heard_from(); h.do("try", what="play")
        h.wait(on="try", what="plays"); h.wait(on="try", what="over", timeout=12); x = h.heard(s); h.close()
        got[name] = sum(any(x[i:i + 960:7]) for i in range(0, len(x), 960)) / 50
    ts = [threading.Thread(target=go, args=x, kwargs=dict(noise=n)) for *x, n in (("loud", 0.5, "gentle"), ("quiet", 0.007, "gentle"), ("strong", 0.5, "strong"), ("strong_quiet", 0.007, "strong"), ("off", 0.5, "off"), ("off_quiet", 0.007, "off"))]
    [t.start() for t in ts]; [t.join() for t in ts]
    if len(got) < 6: raise Fail("one of them ended early", got)
    for a, b in (("loud", "quiet"), ("strong", "strong_quiet"), ("off", "off_quiet")): ok(got[a] > 1.5 and got[b] > 0.7 * got[a], "words are lost", got)

@test
def try_mic_desk():
    """With a real sound server both devices are open from beginning to end, and all of it is played."""
    from desk import Desk
    d = Desk(sinks=("speakers", "mic"))
    try:
        h = Helper(BINARY, FOLDER, desk=d); tones = []
        h.do("input", device="mic.monitor", gain=100, gate=1, noise="off", echo=False, hold=False); h.do("output", device="speakers", gain=100)
        array.array("f", [0.3 * math.sin(i * 440 * 2 * math.pi / 48000) for i in range(48000 * 8)]).tofile(open(FOLDER + "/tone.f32", "wb"))
        pcm = ["--format=float32le", "--rate=48000", "--channels=1", "--raw", "--latency-msec=20"]
        tones.append(subprocess.Popen(["pacat", "-d", "mic", *pcm, FOLDER + "/tone.f32"], env=d.env))
        tones.append(subprocess.Popen(["parec", "-d", "speakers.monitor", *pcm, FOLDER + "/out.f32"], env=d.env)); time.sleep(0.5)
        def both(when):
            ok(all('krew' in d.ctl("list", x) for x in ("sink-inputs", "source-outputs")), "a device is closed", when)
        h.do("try", what="hear"); h.wait(on="level", to=lambda v: v > 40); time.sleep(1); both("while speaking"); time.sleep(1)
        h.do("try", what="play"); secs = h.wait(on="try", what="plays")["secs"]; time.sleep(1); both("while hearing")
        h.wait(on="try", what="over"); time.sleep(0.5)
        [t.terminate() for t in tones]; [t.wait() for t in tones]; h.close()
        x = array.array("f"); x.frombytes(open(FOLDER + "/out.f32", "rb").read())
        loud = [i for i in range(0, len(x) - 960, 960) if max(x[i:i + 960]) > 0.05]
        near(len(loud) / 50, secs - 0.5, 0.2, "how much is played")
    finally: d.close()

@test
def try_mic_in_call():
    s = server(dave=0); a, b = person("1", "tone:440"), person("2", "tone:700")
    join(a, s); join(b, s); hears(b, 440); hears(a, 700)
    b.mark(); a.do("try", what="hear"); ok(not b.wait(on="talk", user="1", **{"is": False})["is"])
    time.sleep(0.3); hears(b); hears(a, 700)
    b.mark(); a.do("try", what="play"); a.wait(on="try", what="plays"); hears(a, 440, 700, seconds=0.5)
    ok(not b.all(on="talk", user="1", **{"is": True}), "the call hears it too")
    a.wait(on="try", what="over"); b.wait(on="talk", user="1", **{"is": True}); hears(b, 440); hears(a, 700)
    # Muted stays muted afterwards
    a.do("mute", on=True); a.mark(); a.do("try", what="hear"); time.sleep(0.6); a.do("try", what="play")
    ok(a.wait(on="try", what="over")["heard"]); b.mark(); b.none(0.6, on="talk", user="1", **{"is": True})
    a.close(); b.close()

@test
def voice_gate():
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    s = server(dave=0); a, b, c = person("1", mics[0]), person("2"), person("3", mics[1])
    for x in (a, c): x.do("input", device=mics[x is c], gain=100, gate=0, noise="strong", echo=False, hold=False)
    [join(x, s) for x in (a, b, c)]
    time.sleep(8)
    turns = [e["is"] for e in b.all(on="talk", user="1")]
    ok(turns.count(True) >= 2 and turns.count(False) >= 2, "talking", turns)
    ok(not b.all(on="talk", user="3"), "took noise for a voice")
    got = b.heard(b.heard_from() - 48000 * 8 * 6)
    loud = [max(map(abs, got[i:i + 480])) for i in range(0, len(got) - 480, 480)]
    ok(max(loud) > 0.1 and sum(v < 1e-4 for v in loud) > len(loud) // 8, "no words or no pauses", max(loud))
    c.do("input", device=mics[1], gain=100, gate=0, noise="off", echo=False, hold=False)      # the plain gate gets used to a noise
    time.sleep(1); b.mark(); b.none(1, on="talk", user="3", **{"is": True})
    [x.close() for x in (a, b, c)]

@test
def voice_treated():
    """A voice in a loud hiss, and in a quiet room: how much of its own high tones is left, and how much hiss between the words."""
    mics = {}
    for room, noise in (("alone", 0), ("quiet", 0.002), ("hiss", 0.012)):
        made = speech(noise)
        if not made: return print("no speech on this computer to try with")
        mics[room] = made[0] + "." + room; os.replace(made[0][5:], mics[room][5:])
    def high(x):      # what is above about 4 kHz: each sample less the mean of its neighbours
        return math.sqrt(sum((x[i] - (x[i - 2] + x[i - 1] + x[i + 1] + x[i + 2]) / 4) ** 2 for i in range(2, len(x) - 2, 3)) / max(1, len(x) // 3))
    def level(x): return math.sqrt(sum(v * v for v in x) / len(x)) if len(x) else 0
    got = {}
    def way(name, n, room, **how):
        s = server(dave=0); a, b = person(str(n), mics[room]), person(str(n + 1), "quiet:")
        a.do("input", device=mics[room], gain=100, gate=0, echo=False, hold=False, **how)
        join(a, s, room="7%d" % n); join(b, s, room="7%d" % n); time.sleep(9)
        x = b.heard(b.heard_from() - 48000 * 8 * 7); a.close(); b.close()
        parts = [x[i:i + 4800] for i in range(0, len(x) - 4800, 4800)]
        loud = sorted(parts, key=level)
        got[name] = (level(loud[-5]), sum(high(p) for p in loud[-10:]) / 10, level(loud[len(loud) // 10]), len([p for p in parts if level(p) < 1e-4]) / len(parts))
    ts = [threading.Thread(target=way, args=x, kwargs=k) for *x, k in (
        ("alone", 1, "alone", dict(noise="off")), ("strong", 3, "hiss", dict(noise="strong")), ("strong_quiet", 5, "quiet", dict(noise="strong")),
        ("gentle", 7, "hiss", dict(noise="gentle")), ("open", 9, "hiss", dict(noise="off", open=True)))]
    [t.start() for t in ts]; [t.join() for t in ts]
    if len(got) < 5: raise Fail("one of them ended early")
    ok(all(g[0] > 0.02 for g in got.values()), "no voice", got)
    ok(got["strong"][3] > 0.1 and got["strong_quiet"][3] > 0.1, "hiss between the words", got)
    ok(got["open"][3] == 0 and got["open"][2] > 0.005, "an open microphone fell silent", got)
    # Against the voice with no noise at all, for the hiss itself is full of high tones.
    for name, least in (("strong", 0.35), ("strong_quiet", 0.7), ("gentle", 0.5)):
        ok(got[name][1] > least * got["alone"][1], name, "the voice is dull", got)

@test
def echo_removal():
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    def back(echo):
        s = server(dave=0); a, b = person("1" if echo else "3", mics[0]), person("2" if echo else "4", "loop:")
        b.do("input", device="loop:", gain=100, gate=1, noise="off", echo=echo, hold=False)
        join(a, s); join(b, s); time.sleep(8)
        got = a.heard(a.heard_from() - 48000 * 8 * 5); a.close(); b.close()
        return tone(got, 1)[1]
    got = {}
    ts = [threading.Thread(target=lambda e=e: got.__setitem__(e, back(e))) for e in (True, False)]
    [t.start() for t in ts]; [t.join() for t in ts]
    ok(got[False] > 0.003, "no echo to remove", got)     # how loud depends on where in the words we listened
    ok(got[True] < got[False] / 10, "echo stays", got)

@test
def doubled_voices():
    """A stream that carries the call's voices as well is told of, once; one with only its own sound is not."""
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    said = array.array("f"); said.frombytes(open(mics[0][5:], "rb").read())
    game = [0.12 * math.sin(i * .0144) * math.sin(i * .00003) + 0.08 * math.sin(i * .0431) for i in range(len(said))]
    array.array("f", game).tofile(open(FOLDER + "/game.f32", "wb"))
    array.array("f", [0.5 * x + y for x, y in zip(said, game)]).tofile(open(FOLDER + "/both.f32", "wb"))
    def watch(own, stream):
        s = server(dave=0)
        a, b, c = person("1"), person("2"), person("3")
        join(a, s, room="501", id="v"); join(c, s, room="501"); join(b, s); join(a, s, kind="stream", id="s2")
        time.sleep(1.2)                   # the microphones are open now, so what they hear changes at once
        for who, wave in ((a if own else c, mics[0]), (b, "wave:" + FOLDER + stream)):
            who.do("input", device=wave, gain=100, gate=1, noise="off", echo=False, hold=False)
            time.sleep(0.4)
        return a, b, c
    # The helpers are named after the people, so one after the other.
    for own in (False, True):
        who = watch(own, "/both.f32")
        who[0].wait(on="echo", id="s2", user="2", timeout=20)
        if not own: who[0].none(3, on="echo")
        [x.close() for x in who]
    who = watch(False, "/game.f32")
    who[0].none(10, on="echo")
    [x.close() for x in who]

@test
def voice_bitrate():
    """A voice is sent at what the channel allows, and at 64 kbit/s when nobody says."""
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    s = server(dave=0)
    got = {}
    for rate in (None, 32000, 256000):
        a = person("1", mics[0])
        a.do("call", id="c", kind="voice", endpoint=s.endpoint, server="500", channel="77", user="1", session="s1", token="tok-1", group="77",
             own=False, **({"rate": rate} if rate else {}))
        a.wait(on="call", id="c", state="up")
        time.sleep(5)
        sizes = [len(p[4]) for p in s.conn("500", "1").audio if len(p[4]) > 20]
        ok(len(sizes) > 40, "little was said", len(sizes))
        got[rate] = sum(sizes) / len(sizes) * 8 * 50 / 1000
        a.close()
    ok(20 < got[32000] < 40 and 48 < got[None] < 80 and 180 < got[256000] < 290, "bitrates", got)

@test
def evened_voices():
    """With the switch on, a soft voice and a loud one are heard about as loud; without it as they are."""
    files = {}
    for name, amp in (("soft", 0.02), ("loud", 0.5)):
        files[name] = FOLDER + f"/{name}.f32"
        array.array("f", [amp * math.sin(2 * math.pi * 500 * i / 48000) for i in range(48000)]).tofile(open(files[name], "wb"))
    s = server(dave=0)
    heard = {}
    for name in files:
        a, b = person("1"), person("2", "wave:" + files[name])
        join(a, s); join(b, s)
        plain = hears(a, 500)
        a.do("even", on=True); time.sleep(4)
        heard[name] = plain, hears(a, 500, pure=0.85)
        a.do("even", on=False); time.sleep(2)
        near(hears(a, 500) / plain, 1, 0.05, "off is not as before")
        a.close(); b.close()
    before, after = heard["loud"][0] / heard["soft"][0], heard["loud"][1] / heard["soft"][1]
    ok(before > 15 and after < 3.5, "loud against soft", before, after, heard)

@test
def voice_buffer():
    """Clocks that differ, late and lost packets, in made-up time (voice_sim.cpp)."""
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(FOLDER, "voice_sim")
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "opus", "libsodium", "libcrypto"], capture_output=True, text=True, check=True).stdout.split()
    subprocess.run(["c++", "-std=c++20", "-O2", "-I", os.path.join(here, "../src"), *(os.path.join(here, f) for f in ("voice_sim.cpp", "../src/voice.cpp", "../src/rtp.cpp")),
                    *flags, "-o", out], check=True)
    r = subprocess.run([out], capture_output=True, text=True)
    ok(r.returncode == 0, r.stdout)

@test
def direct_sound_line():
    """What the ear gets of a sound straight from a friend, on lines that are uneven or that others use too, in made-up time (direct_sim.cpp)."""
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(FOLDER, "direct_sim")
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "opus", "libsodium", "libcrypto"], capture_output=True, text=True, check=True).stdout.split()
    subprocess.run(["c++", "-std=c++20", "-O2", "-I", os.path.join(here, "../src"), *(os.path.join(here, f) for f in ("direct_sim.cpp", "../src/direct_line.cpp", "../src/congestion.cpp", "../src/voice.cpp", "../src/rtp.cpp")),
                    *flags, "-lpthread", "-o", out], check=True)
    r = subprocess.run([out, "sound"], capture_output=True, text=True)
    ok(r.returncode == 0, r.stdout)

# ---- pictures in calls

def sees(h, key, red=(.1, .9), blue=(.9, .9)):
    end = time.monotonic() + 8
    while True:
        try:
            is_colour(h.colour(key, *red), RED, 60); is_colour(h.colour(key, *blue), BLUE, 60); return
        except Fail:
            if time.monotonic() > end: raise
            time.sleep(0.1)

@test
def camera():
    camera_checks(1)

@test
def own_camera():
    # What one shows is shown to oneself, asked for before or while it runs.
    s = server(dave=0); a = person("1"); join(a, s)
    a.do("look", id="c", user="1", on=True, w=320, h=320)
    a.do("camera", id="c", on=True, device="", w=640, h=360, fps=30)
    a.wait(on="frame", key="call:c:1", w=320, h=180); sees(a, "call:c:1")
    a.do("look", id="c", user="1", on=True, w=160, h=160); a.wait(on="frame", w=160, h=90); sees(a, "call:c:1")
    a.mark(); a.do("look", id="c", user="1", on=False); a.wait(on="dark", key="call:c:1")
    a.mark(); a.do("look", id="c", user="1", on=True, w=320, h=320); a.wait(on="frame", w=320, h=180)
    a.mark(); a.do("camera", id="c", on=False); a.wait(on="dark", key="call:c:1")
    a.close()

@test
def own_last():
    """Of pictures that come fast and then stop one sees the last oneself, though not every one is shown."""
    s = server(dave=0); a = person("1", env={"KREW_AV_TEST_STILL": "1"}); join(a, s)
    a.do("look", id="c", user="1", on=True, w=640, h=640)
    a.do("camera", id="c", on=True, device="", w=640, h=360, fps=60)
    a.wait(on="frame", key="call:c:1"); time.sleep(0.5)
    # The white square of the first two ends before this place, that of the third does not.
    is_colour(a.colour("call:c:1", 57.5 / 640, .5), (255, 255, 255), 60)
    a.close()

@test
def share_notes():
    """While something is shown it is noted what that costs, without anybody's name or number; before and after nothing is."""
    s = server(dave=0); a = person("1"); join(a, s); time.sleep(0.3)
    ok(not a.all(since=0, on="note"), "noted before anything was shown")
    a.do("look", id="c", user="1", on=True, w=320, h=320)
    a.do("camera", id="c", on=True, device="", w=640, h=360, fps=30)
    ok("begins:" in a.wait(on="note")["text"])
    e = a.wait(on="note", timeout=14, text=lambda t: "the window took" in t)
    all_ = [x["text"] for x in a.all(since=0, on="note")]
    print("note: " + all_[-1][:200])
    ok(all(re.match(r"\d\d:\d\d:\d\d ", t) for t in all_) and not any(re.search(r"\d{9}", t) for t in all_), all_)
    a.do("camera", id="c", on=False); a.wait(on="dark"); time.sleep(0.3); a.mark(); time.sleep(11)
    ok(not a.all(on="note"), "noted after it was over")
    a.close()

@test
def camera_plain():
    camera_checks(0)

def camera_checks(dave):
    s = server(dave=dave)
    a, b = person("1"), person("2")
    join(a, s); join(b, s)
    a.do("camera", id="c", on=True, device="", w=640, h=360, fps=30)
    ok(b.wait(on="video", user="1")["is"])
    ok(not b.films, "pictures nobody asked for")
    b.do("look", id="c", user="1", on=True, w=320, h=320)
    b.wait(on="film", key="call:c:1"); b.wait(on="frame", w=320, h=180)
    ok(a.wait(on="sharing", what="camera")["is"])
    sees(b, "call:c:1")
    b.mark(); n = len(b.events); time.sleep(1); n = len(b.all(since=n, on="frame"))
    ok(n >= 20 / SLOW, "pictures a second", n)
    ok(s.conn("500", "2").wants.get(str(s.conn("500", "1").ssrc + 1), 0) > 0 and s.conn("500", "2").wants["any"] > 0)
    b.do("look", id="c", user="1", on=True, w=160, h=160); b.wait(on="frame", w=160, h=90); sees(b, "call:c:1")
    # Nobody looks: nothing is sent
    b.do("look", id="c", user="1", on=False); b.wait(on="dark", key="call:c:1"); time.sleep(0.5)
    st = s.conn("500", "1").stats[s.conn("500", "1").ssrc + 1]; got = st["got"]; time.sleep(0.6); ok(st["got"] - got <= 2, "sent to nobody", st["got"] - got)
    b.mark(); b.do("look", id="c", user="1", on=True, w=320, h=320); b.wait(on="frame", timeout=3); sees(b, "call:c:1")
    # Packets get lost
    s.loss = 0.05; time.sleep(1); n = len(b.events); time.sleep(2); n = len(b.all(since=n, on="frame"))
    ok(n >= 25 / SLOW, "pictures with loss", n); sees(b, "call:c:1")
    ok((205, 1) in s.conn("500", "2").rtcp and getattr(s.conn("500", "1"), "repaired", 0) > 0, "nothing sent again")
    s.loss = 0
    a.mark(); b.mark(); a.do("camera", id="c", on=False)
    b.wait(on="dark", key="call:c:1"); ok(not a.wait(on="sharing", what="camera")["is"]); ok(not b.wait(on="video", user="1")["is"])
    a.close(); b.close()

@test
def other_codecs():
    """Streams put into packets by ffmpeg, as another program would send them."""
    import socket
    kinds = {"VP8": (105, ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-g", "15"]),
             "VP9": (107, ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-g", "15", "-strict", "experimental"]),
             "H265": (103, ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none:keyint=15:bframes=0:repeat-headers=1"]),
             "AV1": (101, ["-c:v", "libsvtav1", "-preset", "12", "-svtav1-params", "lookahead=0:pred-struct=1:keyint=15", "-strict", "experimental"]),
             "H264": (0, ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-g", "15", "-x264-params", "repeat-headers=1"])}
    s = server(dave=0); b = person("2"); join(b, s); c = s.conn("500", "2")
    make, socks, ids = [], [], {name: str(800 + i) for i, name in enumerate(kinds)}
    s.call(lambda: c.text(11, {"user_ids": list(ids.values())}))
    for i, (name, (_, args)) in enumerate(kinds.items()):
        kind = c.codecs[name]["payload_type"]
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); u.bind(("127.0.0.1", 0)); u.settimeout(15); socks.append(u)
        u.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
        cmd = ["ffmpeg", "-v", "error", "-re", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=15:d=6,drawbox=x=iw/2:w=iw/2:h=ih:color=blue:t=fill",
               "-pix_fmt", "yuv420p", *args, "-payload_type", str(kind), "-ssrc", str(9000 + 10 * i), "-f", "rtp", f"rtp://127.0.0.1:{u.getsockname()[1]}?pkt_size=1100"]
        if WINDOWS:
            # Windows hands out UDP ports in order, so two programs binding port 0 at once can collide.
            for attempt in range(6):
                p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=dict(os.environ, SVT_LOG="0"))
                time.sleep(0.15)
                if p.poll() is None: break
                err = p.stderr.read().decode("utf-8", "replace")
                p.stderr.close()
                if "bind failed" not in err: break
        else:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env=dict(os.environ, SVT_LOG="0"))
        make.append(p)
        s.call(lambda name=name, i=i: c.text(12, {"user_id": ids[name], "audio_ssrc": 0, "video_ssrc": 9000 + 10 * i,
                "streams": [{"type": "video", "ssrc": 9000 + 10 * i, "rtx_ssrc": 9001 + 10 * i, "quality": 100, "active": True}]}))
        b.do("look", id="c", user=ids[name], on=True, w=320, h=320)
        def go(u=u):
            try:
                while True:
                    p = u.recv(2000)
                    if not 192 <= p[1] <= 223: s.call(lambda: s._send(c, p[:12], p[12:]))
            except OSError: pass
        threading.Thread(target=go, daemon=True).start()
    bad, end = [], time.monotonic() + 8
    for name in kinds:
        try: b.wait(on="frame", key="call:c:" + ids[name], w=320, h=180, timeout=max(0.1, end - time.monotonic())); sees(b, "call:c:" + ids[name])
        except Fail as e: bad.append(name + ": " + str(e)[:200])
    [p.kill() for p in make]; [p.wait() for p in make]
    if WINDOWS:
        for p in make: p.stderr.close()
    ok(not bad, *bad)
    b.close()

@test
def screen_share():
    win = None
    w, h = (400, 300) if WINDOWS else (1280, 720)      # the test window on Windows is 400x300
    if WINDOWS:
        from window import TestWindow
        win = TestWindow(animate=True)                 # of a still window only one picture a second is sent
    try:
        s = server(); s.groups["900"] = 899
        a, b, c = person("1", env=({"KREW_AV_TEST_WINDOW": str(win.hwnd)} if WINDOWS else None)), person("2"), person("3")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, w=w, h=h, fps=30, sound=False,
             **({"source": f"w:{win.hwnd}"} if WINDOWS else {}))
        ok(a.wait(on="sharing", what="screen", id="mine")["is"])
        ok(s.identified[0]["streams"][0]["type"] == "screen")
        for x in (b, c):
            join(x, s, room="900", kind="stream", id="theirs", group="899"); x.wait(on="video", user="1", w=w, h=h)
            x.do("look", id="theirs", user="1", on=True, w=w, h=h)
        for x in (b, c): x.wait(on="frame", w=w, h=h); sees(x, "call:theirs:1")
        if WINDOWS: a.mark()
        s.cut("900", "1"); a.wait(on="call", state="again")
        if WINDOWS: a.wait(on="call", state="up")       # count pictures once the resume has finished
        n = len(b.events); time.sleep(1.5); ok(len(b.all(since=n, on="frame")) > 10 / SLOW, "stopped at a resume")
        b.mark(); a.do("hang", id="mine"); b.wait(on="dark"); b.wait(on="video", **{"is": False})
        [x.close() for x in (a, b, c)]
    finally:
        if win: win.close()

@test
def comes_back():
    """Who leaves a stream in which nothing moves and comes back sees it again soon: every time, and when the first key picture is lost."""
    slow = []
    def round(keys, times, pauses):
        win = desk = None
        s = server(); s.groups["900"] = 899; s.deaf_keys = keys; s.pauses = pauses
        if WINDOWS:
            from window import TestWindow
            win = TestWindow(title="krew-av still")
            env, source = {"KREW_AV_TEST_WINDOW": str(win.hwnd)}, {"source": f"w:{win.hwnd}", "w": 400, "h": 300}
        else:
            from desk import Desk
            desk = Desk(portal=["env", "PORTAL_STILL=1", tool("portal"), "yes"]); desk.env["KREW_AV_TEST_PORTAL"] = "1"
            env, source = None, {"w": 1280, "h": 720}
        a = b = None
        try:
            a, b = person("1", env=env, desk=desk), person("2")
            join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
            a.do("screen", id="mine", on=True, fps=30, sound=False, **source)
            ok(a.wait(on="sharing", what="screen", id="mine")["is"])
            for n in range(times):
                b.mark(); start = time.monotonic()
                b.do("call", id="s1", kind="stream", endpoint=s.endpoint, server="900", channel="77", user="2", session=f"n{n}", token="tok-2", group="899", own=False)
                b.do("look", id="s1", user="1", on=True, w=480, h=270)
                try: b.wait(on="frame", key="call:s1:1", timeout=10); took = time.monotonic() - start
                except Fail: took = 99
                if took > 1.5 * SLOW: slow.append((f"{keys} lost", n, took if took == 99 else int(took * 1000)))
                time.sleep((n * 7 % 10) / 10)          # at every moment of what goes on in there
                b.do("hang", id="s1")
                time.sleep((n * 3 % 5) / 10)
        finally:
            for x in (a, b):
                if x: x.close()
            s.close()
            if win: win.close()
            if desk: desk.close()
    round(0, 20, True); round(1, 20, True)
    ok(not slow, "came late, in ms:", slow)

# ---- the desktop

@test
def line_control():
    """The control of the line in made-up time (line_sim.cpp)."""
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(FOLDER, "line_sim" + (".exe" if WINDOWS else ""))
    subprocess.run(["c++", "-std=c++20", "-O2", "-I", os.path.join(here, "../src"), os.path.join(here, "line_sim.cpp"),
                    os.path.join(here, "../src/congestion.cpp"), "-o", out], check=True)
    r = subprocess.run([out], capture_output=True, text=True)
    ok(r.returncode == 0, r.stdout)

def tools():
    """The small C programs the tests need, built beside the results."""
    here, out = os.path.dirname(os.path.abspath(__file__)), os.path.dirname(MEDIA)
    if not WINDOWS:
        flags = subprocess.run(["pkg-config", "--cflags", "--libs", "libpipewire-0.3", "libsystemd"], capture_output=True, text=True, check=True).stdout.split()
        for made, cmd in {"portal": ["c++", "-std=c++20", "-O1", "-w", here + "/portal.cpp", "-pthread", *flags],
                          "camera.so": ["cc", "-shared", "-fPIC", "-O1", "-w", here + "/camera.c"]}.items():
            subprocess.run([*cmd, "-o", os.path.join(out, made)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=640x480,drawbox=x=iw/2:w=iw/2:h=ih:color=blue:t=fill",
                        "-frames:v", "1", "-pix_fmt", "yuvj420p", os.path.join(MEDIA, "still.jpg")], check=True)

def tool(name): return os.path.join(os.path.dirname(MEDIA), name)

@test
def sound_server():
    from desk import Desk
    d = Desk(sinks=("speakers", "mic"))
    try:
        w, h = web(), Helper(BINARY, FOLDER, desk=d)
        h.do("devices"); e = h.wait(on="devices")
        ok({x["id"] for x in e["outputs"]} == {"speakers", "mic"}, e)
        h.do("output", device="speakers", gain=100)
        listen = d.run("parec", "-d", "speakers.monitor", "--format=float32le", "--channels=1", "--rate=48000", "--latency-msec=50", stdout=open(FOLDER + "/out.f32", "wb"))
        time.sleep(0.3); play(h, w.url + "film.mp4"); h.wait(on="end", why="")
        ts = [(e["_t"], e["at"]) for e in h.all(on="time")]
        near(ts[-1][0] - ts[2][0], ts[-1][1] - ts[2][1], 0.25, "the clock")
        listen.terminate(); listen.wait()
        a = array.array("f"); a.frombytes(open(FOLDER + "/out.f32", "rb").read())
        loud = [i for i in range(0, len(a), 480) if max(map(abs, a[i:i + 480])) > 0.01]
        ok(loud, "nothing came out")
        near((loud[-1] - loud[0]) / 48000, 4, 0.15, "length")
        ok(tone(a[loud[0]:loud[-1]], 440)[0] > 0.98, "broken sound", tone(a[loud[0]:loud[-1]], 440))
        # The speakers are let go when nothing plays, and a device that is gone is no trouble
        end = time.monotonic() + 15
        while "krew" in d.ctl("list", "sink-inputs"):
            ok(time.monotonic() < end, "speakers kept open"); time.sleep(0.3)
        # A microphone: a tone into one sink, whose monitor is listened to
        tone_file = FOLDER + "/say.f32"
        array.array("f", [0.3 * math.sin(2 * math.pi * 600 * i / 48000) for i in range(48000 * 6)]).tofile(open(tone_file, "wb"))
        d.run("pacat", "-d", "mic", "--format=float32le", "--channels=1", "--rate=48000", tone_file); time.sleep(0.5)
        h.do("input", device="mic.monitor", gain=100, gate=1, noise="off", echo=False, hold=False)
        h.do("record", path=d.dir + "/say.ogg"); time.sleep(2); h.do("recorded", keep=True); h.wait(on="recorded")
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", d.dir + "/say.ogg", "-f", "f32le", "-ac", "1", "-ar", "48000", "-"], capture_output=True, check=True)
        a = array.array("f"); a.frombytes(raw.stdout); ok(len(a) > 60000 and tone(a[24000:-4800], 600)[0] > 0.97, "microphone", len(a), tone(a[24000:-4800], 600))
        time.sleep(0.5); ok("krew" not in d.ctl("list", "source-outputs"), "microphone kept open")
        # The sound server dies under us
        play(h, w.url + "film.mp4", loop=True); time.sleep(0.7); d.ps[-1].poll(); [p.kill() for p in d.ps if p.args[-1] == "pipewire-pulse.conf"]
        time.sleep(1.5); c = h.cpu(); time.sleep(1); ok(h.cpu() - c < 0.5 * SLOW, "busy without a sound server")
        h.close()
    finally: d.close()

@test
def screen_and_its_sound():
    from desk import Desk
    d = Desk(portal=[tool("portal"), "yes"], sinks=("speakers",))
    try:
        d.env.update(KREW_AV_TEST_PORTAL="1", KREW_AV_TEST_SINK=d.sink("speakers"))
        s, w = server(), web(); s.groups["900"] = 899
        a, b = person("1", desk=d), person("2")
        a.do("output", device="speakers", gain=100)
        join(a, s, room="900", kind="stream", own=True, group="899"); join(b, s, room="900", kind="stream", group="899")
        music = FOLDER + "/music.f32"
        array.array("f", [0.2 * math.sin(2 * math.pi * 700 * i / 48000) for i in range(48000 * 15)]).tofile(open(music, "wb"))
        d.run("pacat", "-d", "speakers", "--format=float32le", "--channels=1", "--rate=48000", music)
        play(a, w.url + "film.mp4", film=False, loop=True)        # our own sound, which must not be in it
        a.do("screen", id="c", on=True, w=1280, h=720, fps=30, sound=True)
        ok(a.wait(on="sharing")["is"]); b.wait(on="video", user="1")
        b.do("look", id="c", user="1", on=True, w=640, h=640)
        b.wait(on="frame", w=640, h=360); sees(b, "call:c:1")
        hears(b, 700, pure=0.95)
        ok(2 in s.conn("900", "1").speaking, s.conn("900", "1").speaking)
        ok(tone(b.heard(b.heard_from() - 48000 * 8), 440)[0] < 0.01, "our own sound is in it")
        ok(not b.all(on="talk"), "a stream does not talk")
        a.mark(); d.portal.send_signal(signal.SIGUSR1)             # ended from the desktop's side
        e = a.wait(on="sharing"); ok(not e["is"] and e["why"] == ""); b.wait(on="dark"); time.sleep(0.5); hears(b)
        a.mark(); a.do("screen", id="c", on=True, w=1280, h=720, fps=30, sound=False); ok(a.wait(on="sharing")["is"])
        a.do("screen", id="c", on=False); ok(not a.wait(on="sharing", **{"is": False})["is"])
        a.close(); b.close()
    finally: d.close()

def tone_player(device, hz, *extra):
    """A sine of our own (test/tone.py) under cmd.exe, so its parent is cmd.exe and not our python."""
    here = os.path.dirname(os.path.abspath(__file__))
    args = [sys.executable, os.path.join(here, "tone.py"), device, str(hz), "--amp", "0.01", *extra]
    p = subprocess.Popen(subprocess.list2cmdline(["cmd.exe", "/d", "/c", *args]), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", creationflags=0x08000000)
    line = p.stdout.readline()
    if not line:
        err = p.stderr.read()
        raise Fail(f"the tone player of {hz} Hz did not start: {err[:400]}")
    return p, json.loads(line)

def stop_tones(procs):
    for p in procs:
        if p.poll() is None:
            try:
                p.stdin.write("stop\n"); p.stdin.flush(); p.stdin.close()
            except OSError:
                pass
    for p in procs:
        try:
            p.wait(timeout=4)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            try: p.wait(timeout=3)
            except subprocess.TimeoutExpired: pass
        for s in (p.stdin, p.stdout, p.stderr):
            try: s.close()
            except OSError: pass

def sounding(h, seconds=1.0):
    at = h.heard_from()
    time.sleep(seconds)
    return h.heard(at)

def heard_within(h, pitches, within, pure=0.9):
    """How long until half a second of sound is these tones and nothing else; fails after `within`."""
    began = time.monotonic(); end = began + within
    while True:
        at = h.heard_from(); time.sleep(0.45); got = h.heard(at)
        parts = [tone(got, hz)[0] for hz in pitches]
        if sum(parts) > pure and min(parts) > 0.5 / len(pitches) * pure:
            return time.monotonic() - began
        if time.monotonic() + 0.45 > end:
            raise Fail(f"{h.name} does not hear {pitches} within {within}s: {parts} loud {tone(got, 1)[1]}")

def close_helper(h):
    if h is None: return
    if h.p.poll() is None: h.close()
    else:
        try: h.log.close()
        except OSError: pass

def sound_choosing():
    """Windows: which programs a share takes the sound of, on a made-up process table."""
    h = Helper(BINARY, FOLDER)
    try:
        h.mark(); h.do("sound_choose")
        e = h.wait(on="sound_choose", timeout=5)
        ok(e["ok"], "the choosing of programs:", e.get("why"))
    finally:
        h.close()

def breaks(pcm, hz):
    """Where a tone does not go on evenly, in hundredths of a second: too soft, or its phase jumped. `hz` must not be a whole number
    of swings in a hundredth of a second, or a cut of some whole hundredths would not be heard."""
    import cmath
    turn = [cmath.exp(-2j * math.pi * hz * i / 48000) for i in range(480)]
    part = [sum(a * b for a, b in zip(pcm[i:i + 480], turn)) / 240 * cmath.exp(-2j * math.pi * hz * i / 48000) for i in range(0, len(pcm) - 479, 480)]
    usual = sorted(map(abs, part))[len(part) // 2]
    if usual < 1e-4: return list(range(len(part)))
    return [i for i in range(1, len(part)) if abs(part[i]) < 0.8 * usual or abs(part[i - 1]) >= 0.8 * usual and abs(cmath.phase(part[i] / part[i - 1])) > 0.25]

class Stalls:
    """Knows when the computer of the test itself stood still, for which no program can do anything: a thread before all others that
    wants to wake every 5 ms, and notes when it did not for 30."""
    def __init__(self): self.at, self.over = [], False; threading.Thread(target=self._go, daemon=True).start()
    def _go(self):
        import ctypes
        ctypes.windll.kernel32.SetThreadPriority(ctypes.c_void_p(-2), 15); last = time.monotonic()
        while not self.over:
            time.sleep(0.005); now = time.monotonic()
            if now - last > 0.03: self.at.append((last, now))
            last = now
    def told(self, broken, began):
        """The breaks that came with none of them, or within half a second after."""
        return [i for i in broken if not any(a - 0.1 <= began + i / 100 <= b + 0.5 for a, b in self.at)]

def where(broken):
    """The breaks that lie together as one: from when, and for how long."""
    runs = []
    for i in broken:
        if runs and i - runs[-1][1] < 10: runs[-1][1] = i
        else: runs.append([i, i])
    return ", ".join(f"{a / 100:.2f} s for {(b - a + 1) * 10} ms" for a, b in runs[:20]) or "none"

def hurry(pid):
    """A process and those it started, and this test: before everything that has no hurry."""
    done = subprocess.run(["powershell", "-NoProfile", "-Command", f"$a = @({pid}, {os.getpid()}); do {{ $n = $a.Count; $a = @($a) + @(Get-CimInstance Win32_Process | ? {{ $_.ParentProcessId -eq {pid} }} | % {{ $_.ProcessId }}) | sort -Unique }} while ($a.Count -ne $n); $a | % {{ (Get-Process -Id $_).PriorityClass = 'High' }}"], capture_output=True, text=True)
    ok(done.returncode == 0 and not done.stderr.strip(), "priority", done.stderr[-300:])

def stream_sound_whole():
    """Windows: the sound of a shared screen has no holes, also while programs come and go and a game takes the whole computer."""
    HEARD, _ = OUTPUTS
    probe = Helper(BINARY, FOLDER)
    try: probe.do("devices"); devices = probe.wait(on="devices")
    finally: probe.close()
    heard = next((d for d in devices["outputs"] if HEARD.lower() in d["name"].lower()), None)
    ok(heard, "KREW_AV_TEST_OUTPUT names no output")
    from window import TestWindow
    win = TestWindow(title="krew-av whole sound", x=80, y=80)
    src = os.path.join(FOLDER, "sound_source.txt")
    with open(src, "w") as f: f.write("m:\n")
    s = server(); s.groups["900"] = 899
    a = b = None; tones = []; busy = []
    try:
        a = person("1", env={"KREW_AV_TEST_WINDOW": f"{win.hwnd}", "KREW_AV_TEST_SOUND": heard["id"], "KREW_AV_TEST_SOUND_SOURCE": src}, decoy=True); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=5, sound=True)
        ok(a.wait(on="sharing", what="screen", id="mine", timeout=6)["is"])
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1", timeout=6)
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        A, _ = tone_player(HEARD, 710); tones.append(A)
        hears(b, 710, seconds=1.0, pure=0.95); time.sleep(1)
        found, parts, stalls = {}, [], Stalls()
        def listen(name, during):
            began = time.monotonic(); at = b.heard_from(); during(); parts.append((name, began, at, (b.heard_from() - at) / 8 / 48000))
        def look(name, began, at, n):
            every = breaks(b.heard(at, n), 710); found[name] = stalls.told(every, began)
            if len(every) > len(found[name]): print(f"note: {len(every) - len(found[name])} breaks while the computer itself stood still", flush=True)
            print(f"note: {name}: {len(found[name])} breaks: {where(found[name])}", flush=True)
        def come_and_go():
            for hz in (1100, 1300, 1700, 1900, 2300):
                p, _ = tone_player(HEARD, hz); time.sleep(1.6); stop_tones([p]); time.sleep(0.8)
        def game(above=0):
            for _ in range((os.cpu_count() or 4) + 1): busy.append(subprocess.Popen([sys.executable, "-c", "while True: pass"], creationflags=above))
            time.sleep(12)
            for p in busy: p.kill()
        listen("nothing else", lambda: time.sleep(8 if SLOW < 6 else 60 * SLOW))
        listen("programs come and go", come_and_go)
        listen("the computer is busy", game)
        # The game's own sound does not wait for the game, and neither does the computer of who listens; all else here does.
        for h in (tones[0].pid, b.p.pid): hurry(h)
        listen("a game goes before everything else", lambda: game(0x8000))      # ABOVE_NORMAL_PRIORITY_CLASS
        stalls.over = True
        for p in parts: look(*p)
        with open(os.path.join(FOLDER, "u1.log"), errors="replace") as f: said = [l.strip() for l in f if "ran dry" in l or "left out" in l]
        if said: print(f"note: {len(said)} times: {said[:6]}", flush=True)
        ok(all(len(x) <= 1 for x in found.values()), "the sound has holes", {k: len(v) for k, v in found.items()})
    finally:
        for p in busy: p.kill()
        stop_tones(tones)
        for h in (a, b): close_helper(h)
        s.close(); win.close()

def stream_sound_clocks():
    """Windows: the clock of the sound card and ours go apart, one way or the other, and nothing of a shared sound is missing or left out."""
    HEARD, _ = OUTPUTS
    probe = Helper(BINARY, FOLDER)
    try: probe.do("devices"); devices = probe.wait(on="devices")
    finally: probe.close()
    heard = next((d for d in devices["outputs"] if HEARD.lower() in d["name"].lower()), None)
    ok(heard, "KREW_AV_TEST_OUTPUT names no output")
    from window import TestWindow
    win = TestWindow(title="krew-av clocks", x=80, y=80)
    src = os.path.join(FOLDER, "sound_source.txt")
    with open(src, "w") as f: f.write("m:\n")
    s = server(); tones, all_, pairs = [], [], []
    try:
        A, _ = tone_player(HEARD, 710); tones.append(A)
        for i, (wrong, room) in enumerate(((-1000, "900"), (1000, "910"))):
            s.groups[room] = int(room) - 1
            a = person(str(2 * i + 1), env={"KREW_AV_TEST_WINDOW": f"{win.hwnd}", "KREW_AV_TEST_SOUND": heard["id"], "KREW_AV_TEST_SOUND_SOURCE": src, "KREW_AV_TEST_CLOCK": str(wrong)}, decoy=True); all_.append(a)
            b = person(str(2 * i + 2)); all_.append(b); pairs.append((wrong, a, b))
            join(a, s, room=room, kind="stream", own=True, id="mine", group=str(int(room) - 1))
            a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=5, sound=True)
            ok(a.wait(on="sharing", what="screen", id="mine", timeout=6)["is"])
            join(b, s, room=room, kind="stream", id="theirs", group=str(int(room) - 1))
            b.wait(on="video", user=a.user, timeout=6)
            b.do("look", id="theirs", user=a.user, on=True, w=400, h=300)
        for _, _, b in pairs: hears(b, 710, seconds=1.0, pure=0.95)
        time.sleep(1); stalls = Stalls(); time.sleep(0.2); began = time.monotonic(); at = [b.heard_from() for _, _, b in pairs]
        time.sleep(110)                                # at 1000 millionths a tenth of a second
        stalls.over = True
        took = [b.heard(k, 109) for (_, _, b), k in zip(pairs, at)]      # all of it before any is looked at: that work would hold up our own Discord
        found, dry = [], []
        for (wrong, a, b), pcm in zip(pairs, took):
            found.append(breaks(pcm, 710))
            with open(os.path.join(FOLDER, a.name + ".log"), errors="replace") as f: said = [l.strip() for l in f if "ran dry" in l or "left out" in l]
            dry += said
            print(f"note: a clock {wrong} millionths wrong: {len(found[-1])} breaks: {where(found[-1])}; {said[:4]}", flush=True)
        own = [stalls.told(x, began) for x in found]
        print(f"note: the computer itself stood still {len(stalls.at)} times, {max([b - a for a, b in stalls.at] or [0]) * 1000:.0f} ms at most; apart from that: {[where(x) for x in own]}", flush=True)
        # One packet that our own Discord sends late is bridged, which is seen here as a hundredth of a second or two. A clock leaves out 50 ms and more.
        ok(all(len(x) <= 4 and not any(i + 1 in x and i + 2 in x for i in x) for x in own), "the sound has holes", [len(x) for x in own])
        ok(stalls.at or not dry, "a program's sound ran dry or was cut", dry)
    finally:
        stop_tones(tones)
        for h in all_: close_helper(h)
        s.close(); win.close()

def stream_sound_large():
    """Windows: the same beside a large picture, straight from a friend and by Discord, on a line that is not perfect, and with a game beside it."""
    import directkit
    HEARD, _ = OUTPUTS
    probe = Helper(BINARY, FOLDER)
    try: probe.do("devices"); devices = probe.wait(on="devices")
    finally: probe.close()
    heard = next((d for d in devices["outputs"] if HEARD.lower() in d["name"].lower()), None)
    ok(heard, "KREW_AV_TEST_OUTPUT names no output")
    src = os.path.join(FOLDER, "sound_source.txt")
    with open(src, "w") as f: f.write("m:\n")
    plain = directkit.Helper
    directkit.Helper = lambda *a, **k: plain(*a, **k, decoy=k.get("name") == "p0")     # as in person(..., decoy=True)
    os.environ["DIRECT_WINDOW"] = os.environ.get("SOUND_WINDOW", "1920x1080")
    r = None; tones = []; busy = []
    try:
        r = directkit.StreamRoom(BINARY, FOLDER, group=11, line=True, env={"KREW_AV_TEST_SOUND": heard["id"], "KREW_AV_TEST_SOUND_SOURCE": src})
        a, b = r.parties; r.net.rate[0], r.net.rtt = 60e6, 0.03
        w, h = map(int, os.environ["DIRECT_WINDOW"].split("x"))
        A, _ = tone_player(HEARD, 710); tones.append(A)
        r.share(sound=True, w=w, h=h, fps=60)
        b.h.do("look", id="theirs", user="1", on=True, w=w, h=h)
        r.wait_way(b, "direct", timeout=20)
        end = time.monotonic() + 5
        while not (r.watch(b) or {}).get("sound") and time.monotonic() < end: time.sleep(0.1)
        ok(r.watch(b)["sound"], "no sound directly", r.watch(b))
        time.sleep(3); found, parts = {}, []
        def listen(name, during):
            since = len(b.h.events); at = b.h.heard_from(); during(); parts.append((name, since, len(b.h.events), at, (b.h.heard_from() - at) / 8 / 48000))
        def look(name, since, until, at, n):
            found[name] = breaks(b.h.heard(at, n), 710); events = b.h.events[since:until]
            ways = [w["way"] for e in events if e["on"] == "direct" for w in e["watches"]]
            print(f"note: {name}: {len(found[name])} breaks: {where(found[name])}, by {[x for i, x in enumerate(ways) if not i or ways[i - 1] != x]}, {sum(e['on'] == 'frame' for e in events) / n:.0f} pictures a second", flush=True)
        def game():
            for _ in range((os.cpu_count() or 4) + 1): busy.append(subprocess.Popen([sys.executable, "-c", "while True: pass"]))
            time.sleep(8)
            for p in busy: p.kill()
        def lossy():
            r.net.loss = 0.02; time.sleep(8); r.net.loss = 0
        listen("direct", lambda: time.sleep(8))
        listen("direct, 2 % lost", lossy)
        def others():                                  # somebody else fills the line for a while, and leaves it again
            for rtt, secs in ((0.03, 2), (0.19, 11), (0.03, 5)): r.net.rtt = rtt; time.sleep(secs)
        listen("direct, others use the line", others)
        listen("direct, busy", game)
        r.net.cut(True); time.sleep(4)
        listen("by Discord", lambda: time.sleep(8))
        listen("by Discord, busy", game)
        for p in parts: look(*p)
        ok(all(len(x) <= 2 for x in found.values()), "the sound has holes", {k: len(v) for k, v in found.items()})
    finally:
        directkit.Helper = plain
        for p in busy: p.kill()
        stop_tones(tones)
        if r: r.close()

def others_stay_loud():
    """Windows: a call does not turn down what other programs play."""
    import loud
    meter = loud.Meter(); h = None
    for name in filter(None, OUTPUTS):                      # the one of them that is the system's own
        tone, _ = tone_player(name, 710); time.sleep(1)
        if meter.loudest(0.5) > 1e-3: break
        stop_tones([tone])
    def share(during):
        """How loud the other program is while that is open, beside how loud it is alone, before and after it."""
        before = meter.loudest(1); ok(before > 1e-3, "the tone is not on the system's own output", before)
        it = during(); time.sleep(3); now = meter.loudest(1); it.close(); time.sleep(3)
        after = meter.loudest(1); ok(0.9 < after / before < 1.1, "the tone does not come back", before, after)
        return now / before
    try:
        left = {"by its id": share(lambda: loud.Silence(loud.COMMUNICATIONS, loud.OTHER, by_id=True)), "for calls": share(lambda: loud.Silence(loud.COMMUNICATIONS, loud.OTHER))}
        print("note: of another program is left, while a program plays on the device " + ", ".join(f"{k} {v:.2f}" for k, v in left.items()), flush=True)
        ok(left["for calls"] < 0.5, "this Windows turns nobody down, so nothing can be tried")
        def call():
            nonlocal h
            h = Helper(BINARY, FOLDER, env={"KREW_TEST_MACHINE": "1"}); h.do("input", device="default", gain=100, gate=1, noise="off", echo=False, hold=False)
            h.do("output", device="default", gain=100); s = server(); h.user = "1"; join(h, s, id="v"); return h
        now = share(call)
        print(f"note: in a call of Krew {now:.2f}", flush=True)
        ok(0.9 < now < 1.1, "a call turns other programs down", now)
        said = open(os.path.join(FOLDER, "a.log"), errors="replace").read()
        ok("microphone: " not in said and "speakers: " not in said, "a device did not open", said[-600:])
    finally:
        stop_tones([tone]); close_helper(h); meter.close()

# The two outputs that stream_sound may play on, each named by a part of its name.
OUTPUTS = tuple(os.environ.get(x, "").strip() for x in ("KREW_AV_TEST_OUTPUT", "KREW_AV_TEST_OTHER_OUTPUT"))

def stream_sound():
    """Windows: a shared window takes its own program's sound; a shared screen only programs on heard outputs."""
    from helper import helper_pid, process_cpu
    HEARD, OTHER = OUTPUTS
    probe = Helper(BINARY, FOLDER)
    try:
        probe.do("devices"); devices = probe.wait(on="devices")
    finally:
        probe.close()
    def output(sub):
        for d in devices["outputs"]:
            if sub.lower() in d["name"].lower(): return d
        return None
    heard, other = output(HEARD), output(OTHER)
    listed = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tone.py"), "--list"],
                            capture_output=True, text=True)
    wave_names = json.loads(listed.stdout) if listed.returncode == 0 and listed.stdout.strip() else []
    ok(heard and other and heard["id"] != other["id"], "KREW_AV_TEST_OUTPUT and KREW_AV_TEST_OTHER_OUTPUT do not name two outputs")
    ok(len(wave_names) >= 2, "Windows plays on only these of them:", wave_names)
    from window import TestWindow
    first = TestWindow(title="krew-av sound one", x=80, y=80)
    second = TestWindow(title="krew-av sound two", x=520, y=80)
    src = os.path.join(FOLDER, "sound_source.txt")
    def set_source(text):
        tmp = src + ".tmp"
        with open(tmp, "w") as f: f.write(text + "\n")
        os.replace(tmp, src)
    set_source("m:")                                   # what a screen share hears; only a test can choose it
    s = server(); s.groups["900"] = 899
    env_a = {"KREW_AV_TEST_WINDOW": f"{first.hwnd},{second.hwnd}", "KREW_AV_TEST_SOUND": heard["id"],
             "KREW_AV_TEST_SOUND_SOURCE": src}
    a = b = None
    tones = []
    try:
        a = person("1", env=env_a, decoy=True); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{first.hwnd}", w=400, h=300, fps=1, sound=True)
        ok(a.wait(on="sharing", what="screen", id="mine", timeout=6)["is"])
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1", timeout=6)
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        b.wait(on="frame", w=400, h=300, timeout=6)
        A, ai = tone_player(HEARD, 700, "--window"); tones.append(A)
        B, _ = tone_player(OTHER, 1500); tones.append(B)
        # A screen: the program on the heard output is heard, the one on the other output is not.
        hears(b, 700, seconds=1.0, pure=0.95)
        got = sounding(b, 1.0)
        ok(tone(got, 700)[0] > 0.9 and tone(got, 1500)[0] < 0.03 and tone(got, 700)[1] > 0.001,
           "a screen share did not take just the heard output", tone(got, 700), tone(got, 1500))
        # A program started later is heard within 2 s, and let go of after it ends.
        C, _ = tone_player(HEARD, 2300, "--seconds", "7"); tones.append(C)
        took = heard_within(b, (700, 2300), within=2.0)
        print(f"note: a program started later is heard after {took:.2f}s", flush=True)
        C.wait(timeout=15)
        ended = time.monotonic(); deadline = ended + 2.5
        while True:
            got = sounding(b, 0.4)
            if tone(got, 2300)[0] < 0.03 and tone(got, 700)[0] > 0.9: break
            ok(time.monotonic() < deadline, "a program that ended was still heard", tone(got, 2300), tone(got, 700))
        print(f"note: a program that ended is let go of after {time.monotonic() - ended:.2f}s", flush=True)
        # A window of A: only A, though C plays on the heard output as well.
        C2, _ = tone_player(HEARD, 2300); tones.append(C2)
        hears(b, 700, 2300, seconds=1.0, pure=0.9)
        set_source(f"w:{ai['hwnd']}")
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{second.hwnd}", w=400, h=300, fps=1, sound=True)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=6)
        ok(sh["is"] and sh["why"] == "", sh)
        hears(b, 700, seconds=1.0, pure=0.95)
        got = sounding(b, 1.0)
        ok(tone(got, 2300)[0] < 0.03 and tone(got, 1500)[0] < 0.03 and tone(got, 700)[0] > 0.9,
           "a window share took another program's sound", tone(got, 700), tone(got, 2300), tone(got, 1500))
        # Back to the screen: C comes back with it. Changing the source changes the sound.
        set_source("m:")
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{first.hwnd}", w=400, h=300, fps=1, sound=True)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=6)
        ok(sh["is"] and sh["why"] == "", sh)
        hears(b, 700, 2300, seconds=1.0, pure=0.9)
        # A parent on the heard output that started a child on the other output: taking the parent's
        # whole tree would bring that child along. The parent is lost, the clean child on the heard
        # output is still taken, and the child on the other output never is.
        P, pi = tone_player(HEARD, 900, "--window", "--spawn", f"{OTHER},1500", "--spawn", f"{HEARD},600")
        tones.append(P)
        hears(b, 700, 2300, 600, seconds=1.0, pure=0.9)
        got = sounding(b, 1.0)
        ok(tone(got, 600)[0] > 0.2 and tone(got, 900)[0] < 0.03 and tone(got, 1500)[0] < 0.03,
           "a tree holding a child on another output was taken, or its clean child was lost",
           tone(got, 600), tone(got, 900), tone(got, 1500), tone(got, 700), tone(got, 2300))
        # The same for a window of that parent: only its clean child is heard.
        set_source(f"w:{pi['hwnd']}")
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{second.hwnd}", w=400, h=300, fps=1, sound=True)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=6)
        ok(sh["is"] and sh["why"] == "", sh)
        hears(b, 600, seconds=1.0, pure=0.95)
        got = sounding(b, 1.0)
        ok(tone(got, 600)[0] > 0.8 and max(tone(got, 900)[0], tone(got, 1500)[0], tone(got, 700)[0], tone(got, 2300)[0]) < 0.03,
           "a tainted window did not fall back to its clean child alone", tone(got, 600), tone(got, 900), tone(got, 1500),
           tone(got, 700), tone(got, 2300))
        set_source("m:")
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{first.hwnd}", w=400, h=300, fps=1, sound=True)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=6)
        ok(sh["is"] and sh["why"] == "", sh)
        stop_tones([P]); tones.remove(P)
        hears(b, 700, 2300, seconds=1.0, pure=0.9)
        got = sounding(b, 1.0)
        ok(max(tone(got, 600)[0], tone(got, 900)[0], tone(got, 1500)[0]) < 0.03,
           "a child outlived the parent that started it", tone(got, 600), tone(got, 900), tone(got, 1500))
        # Six programs at once on the heard output: little of a core. Nobody looks at the picture, so
        # the video encoder is quiet and the number is the sound's.
        b.do("look", id="theirs", user="1", on=False)
        for hz in (1100, 1300, 1700, 1900):
            p, _ = tone_player(HEARD, hz); tones.append(p)
        time.sleep(1.6)                                # a scan or two, until all six are taken
        pid = helper_pid(a.p.pid)
        ok(pid, "the helper under cmd.exe was not found")
        from helper import named_threads_cpu
        c0, t0, th0 = process_cpu(pid), time.monotonic(), named_threads_cpu(pid)
        time.sleep(5.0)
        used, secs, th1 = process_cpu(pid) - c0, time.monotonic() - t0, named_threads_cpu(pid)
        sound_used = sum(th1.get(n, 0.0) - th0.get(n, 0.0) for n in ("av-dsound", "av-desktop"))
        print(f"note: six programs take {sound_used / secs * 100:.2f}% of a core for sound ({used / secs * 100:.2f}% whole helper)", flush=True)
        ok(sound_used / secs < 0.04, "too much of a core with six programs", sound_used / secs)
        # Sound off: silence at once, while all six still play.
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{second.hwnd}", w=400, h=300, fps=1, sound=False)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=6)
        ok(sh["is"] and sh["why"] == "", sh)
        deadline = time.monotonic() + 3.0
        while True:
            got = sounding(b, 0.5)
            if tone(got, 1)[1] < 0.0005 and max(map(abs, got), default=0.0) < 0.003: break
            ok(time.monotonic() < deadline, "sound off was not silence", tone(got, 1)[1], max(map(abs, got), default=0.0))
        a.do("screen", id="mine", on=False)
        a.wait(on="sharing", what="screen", **{"is": False})
    finally:
        stop_tones(tones)
        close_helper(a); close_helper(b)
        first.close(); second.close()

@test
def sound_choices():
    """Linux: only streams on an output the person listens with are taken; a moved stream follows; Discord and other outputs are left out."""
    from desk import Desk
    d = Desk(sinks=("speakers", "other", "cable"))
    try:
        d.ctl("set-default-sink", "speakers")
        s = server(); s.groups["900"] = 899
        a, b = person("1", desk=d), person("2")
        join(a, s, room="900", kind="stream", own=True, group="899")
        join(b, s, room="900", kind="stream", group="899")
        a.do("output", device="speakers", gain=100)
        def tone_to(name, sink, hz, extra=()):
            path = FOLDER + "/" + name + ".f32"
            array.array("f", [0.1 * math.sin(2 * math.pi * hz * i / 48000) for i in range(48000 * 25)]).tofile(open(path, "wb"))
            where = ["-d", sink] if sink else []
            return d.run("pacat", *where, "--format=float32le", "--channels=1", "--rate=48000", *extra, path)
        # On the default sink (speakers) without a -d target: WirePlumber 0.4 sometimes puts back a
        # moved stream that asked for a sink by name.
        p700 = tone_to("s700", None, 700)
        p1500 = tone_to("s1500", "other", 1500)
        a.do("screen", id="c", on=True, w=320, h=180, fps=30, sound=True)
        ok(a.wait(on="sharing")["is"]); b.wait(on="video", user="1", timeout=6)
        hears(b, 700, seconds=1.0, pure=0.95)
        got = sounding(b, 0.8)
        ok(tone(got, 700)[0] > 0.9 and tone(got, 1500)[0] < 0.03, "not only the chosen output", tone(got, 700), tone(got, 1500))
        spk, oth = d.sink("speakers"), d.sink("other")
        time.sleep(0.3)
        inputs = [l.split() for l in d.ctl("list", "short", "sink-inputs").splitlines() if l.strip()]
        id700 = next(int(x[0]) for x in inputs if x[1] == spk)
        def move(sink, index):
            # PipeWire's pactl wants the sink's name (a number is taken for a name and does nothing),
            # and WirePlumber sometimes drops a move, so look until the stream is really there.
            for _ in range(30):
                d.ctl("move-sink-input", str(id700), sink)
                time.sleep(0.1)
                rows = [l.split() for l in d.ctl("list", "short", "sink-inputs").splitlines() if l.strip()]
                if any(x[0] == str(id700) and x[1] == index for x in rows): return
            raise Fail(f"the sink input did not move to {sink}")
        # Moved to an output not listened with: let go of; moved back: taken again.
        move("other", oth)
        hears(b, seconds=1.0, pure=0.95)
        move("speakers", spk)
        hears(b, 700, seconds=1.0, pure=0.95)
        # A chosen output that is a virtual sink is heard too.
        p2300 = tone_to("s2300", "cable", 2300)
        time.sleep(0.3)
        a.do("output", device="cable", gain=100)
        hears(b, 2300, seconds=1.0, pure=0.95, tries=8)
        got = sounding(b, 0.8)
        ok(tone(got, 2300)[0] > 0.9 and tone(got, 700)[0] < 0.03 and tone(got, 1500)[0] < 0.03, "virtual output not heard alone",
           tone(got, 2300), tone(got, 700), tone(got, 1500))
        for p in (p700, p1500, p2300):
            p.terminate(); p.wait()
        # With no output chosen, the server's default sink is heard.
        d.ctl("set-default-sink", "other")
        p1500 = tone_to("s1500b", "other", 1500)
        p2300 = tone_to("s2300b", "cable", 2300)
        a.do("output", device="", gain=100)
        hears(b, 1500, seconds=1.0, pure=0.95, tries=8)
        got = sounding(b, 0.8)
        ok(tone(got, 1500)[0] > 0.9 and tone(got, 2300)[0] < 0.03, "default sink not heard alone",
           tone(got, 1500), tone(got, 2300))
        for p in (p1500, p2300):
            p.terminate(); p.wait()
        # Official Discord is left out, on the heard output too.
        d.ctl("set-default-sink", "speakers")
        p700 = tone_to("s700c", "speakers", 700)
        time.sleep(0.3)
        a.do("output", device="speakers", gain=100)
        hears(b, 700, seconds=1.0, pure=0.95, tries=8)
        for program in ("Discord", "vesktop.bin", "krew-av"):    # and so are other programs with the call's voices
            p1900 = tone_to("s1900", "speakers", 1900, ("--property=application.process.binary=" + program,))
            time.sleep(0.8)
            got = sounding(b, 0.8)
            ok(tone(got, 1900)[0] < 0.03 and tone(got, 700)[0] > 0.9, program, "was taken", tone(got, 1900), tone(got, 700))
            p1900.terminate(); p1900.wait()
        a.do("screen", id="c", on=False); a.wait(on="sharing", **{"is": False})
        a.close(); b.close()
    finally:
        d.close()

def game_sound(path, seconds, amp=0.25):
    """What is like no other moment of itself, as a game: noise whose colour and loudness change. Stereo floats."""
    import random
    r, y, out = random.Random(7), 0.0, array.array("f")
    for i in range(int(seconds * 48000)):
        y += (0.15 + 0.1 * math.sin(i * .0002)) * (r.gauss(0, 1) - y)
        v = max(-1, min(1, amp * y * (1 + 0.5 * math.sin(i * .00013)))); out.append(v); out.append(v)
    out.tofile(open(path, "wb"))

def loud_of(pcm): return math.sqrt(sum(x * x for x in pcm) / max(1, len(pcm)))

def said_in_log(name, words):
    with open(os.path.join(FOLDER, name + ".log"), errors="replace") as f: return [l.strip() for l in f if words in l]

def end_players(*all):
    if WINDOWS: return stop_tones(list(all))
    for p in all:
        if os.getpgid(p.pid) == p.pid: os.killpg(p.pid, 15)      # a shell with others in it
        else: p.terminate()
        p.wait()

def once_heard(a, b, c, mics, tone_on, again_on, game_on):
    """What a share does with a program that plays again what goes to another output: `a` shares, `b` watches, `c` speaks in the call.
    The three start a player: a tone on the output of the call, what `a` plays again on this or the other one, and a game on the one or the other."""
    def pure(seconds): got = sounding(b, seconds); return tone(got, 700)[0]
    t = tone_on(700)
    hears(b, 700, seconds=1.0, pure=0.95)
    # On the very output the call goes to nobody can play it again. Such a program, a game with its own talk, is left alone.
    talk = again_on(False)
    c.do("input", device=mics[0], gain=100, gate=1, noise="off", echo=False, hold=False)
    voices = []
    while len(voices) < 10 and (not voices or voices[-1] > 0.9): voices.append(pure(1.5))
    ok(voices[-1] < 0.9, "the voices do not come through in the test itself", voices, "the call plays", loud_of(a.heard(max(0, a.heard_from() - 8 * 48000 * 5))))
    for _ in range(4): pure(1.5)
    ok(not said_in_log("u1", "again,"), "a program on the call's own output was left out")
    end_players(talk)
    # On another output it is one that treats the sound: heard at first, and then left out for good, while the tone goes on.
    again = again_on(True); began = time.monotonic()
    while not said_in_log("u1", "plays the call again,"): ok(time.monotonic() - began < 20, "nobody noticed that the call is in the share"); time.sleep(0.1)
    print(f"note: left out after {time.monotonic() - began:.1f}s", flush=True)
    time.sleep(1.0)
    least = min(pure(1.5) for _ in range(6))
    ok(least > 0.97, "the call is still heard in the share", least)
    end_players(again, t)
    # The same with a game and no word in the call: it is sent once.
    c.do("input", device="quiet:", gain=100, gate=1, noise="off", echo=False, hold=False)
    time.sleep(3)
    g = game_on(False); time.sleep(2.5); alone = loud_of(sounding(b, 2.0))
    twice = game_on(True); began = time.monotonic()
    while not said_in_log("u1", "plays another one again,"): ok(time.monotonic() - began < 20, "nobody noticed that the game is in the share twice"); time.sleep(0.1)
    print(f"note: the game is sent once after {time.monotonic() - began:.1f}s", flush=True)
    time.sleep(1.0); now = loud_of(sounding(b, 2.0))
    ok(alone > 1e-4 and 0.6 < now / alone < 1.4, "the game is not sent just once", alone, now)
    # The game ends; what is left alone is heard again. Not the last of the game, which is still under way.
    end_players(g); began = time.monotonic(); time.sleep(1.5)
    while loud_of(sounding(b, 0.5)) < alone / 3: ok(time.monotonic() - began < 20, "what is left alone stays silent")
    print(f"note: what is left alone is heard after {time.monotonic() - began:.1f}s", flush=True)
    end_players(twice)

@test
def sound_once():
    """Linux: a program that plays the call or a game again on another output is left out of a share, and no other is."""
    from desk import Desk
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    d = Desk(sinks=("speakers", "cable"))
    try:
        d.ctl("set-default-sink", "speakers")
        s = server(); s.groups["900"] = 899
        a, b, c = person("1", desk=dict_env(d, KREW_AV_TEST_ALSO="cable", KREW_AV_TEST_OURS="speakers")), person("2"), person("3")
        join(a, s, id="v"); join(c, s, id="v")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899"); join(b, s, room="900", kind="stream", group="899")
        a.do("screen", id="mine", on=True, w=320, h=180, fps=5, sound=True)
        ok(a.wait(on="sharing")["is"]); b.wait(on="video", user="1", timeout=6)
        game = FOLDER + "/game.f32"; game_sound(game, 45)
        flat = ["--format=float32le", "--rate=48000", "--latency-msec=30"]
        def play(sink, path, channels=1): return d.run("pacat", "-d", sink, *flat, f"--channels={channels}", path)
        def tone_on(hz):
            path = FOLDER + "/tone.f32"; array.array("f", [0.1 * math.sin(2 * math.pi * hz * i / 48000) for i in range(48000 * 90)]).tofile(open(path, "wb")); return play("speakers", path)
        def again_on(other): return d.run("sh", "-c", f"tail -c 38400 -f '{a.sound}' | pacat -d {'cable' if other else 'speakers'} {' '.join(flat)} --channels=2", start_new_session=True)
        # The second one starts later in the file by as much as it starts later itself, but for 60 ms.
        began = [0]
        def game_on(other):
            if not other: began[0] = time.monotonic(); return play("speakers", game, 2)
            cut = FOLDER + "/later.f32"; at = max(0, int((time.monotonic() + 0.1 - began[0] - 0.3) * 48000)) * 8
            open(cut, "wb").write(open(game, "rb").read()[at:]); return play("cable", cut, 2)
        once_heard(a, b, c, mics, tone_on, again_on, game_on)
        for x in (a, b, c): x.close()
    finally: d.close()

def dict_env(d, **more):
    """The desk with a little more in its surroundings."""
    import types
    return types.SimpleNamespace(env=dict(d.env, **more))

def sound_once_windows():
    """Windows: a program that plays the call or a game again on another output is left out of a share, and no other is."""
    HEARD, OTHER = OUTPUTS
    mics = speech()
    if not mics: return print("no speech on this computer to try with")
    probe = Helper(BINARY, FOLDER)
    try: probe.do("devices"); devices = probe.wait(on="devices")
    finally: probe.close()
    ids = [next((d["id"] for d in devices["outputs"] if n.lower() in d["name"].lower()), None) for n in OUTPUTS]
    ok(all(ids) and ids[0] != ids[1], "KREW_AV_TEST_OUTPUT and KREW_AV_TEST_OTHER_OUTPUT do not name two outputs")
    from window import TestWindow
    win = TestWindow(title="krew-av once", x=80, y=80); src = os.path.join(FOLDER, "sound_source.txt")
    with open(src, "w") as f: f.write("m:\n")
    s = server(); s.groups["900"] = 899
    a = b = c = None; players = []
    try:
        a = person("1", env={"KREW_AV_TEST_WINDOW": f"{win.hwnd}", "KREW_AV_TEST_SOUND": ids[0], "KREW_AV_TEST_ALSO": ids[1], "KREW_AV_TEST_SOUND_SOURCE": src}, decoy=True)
        b, c = person("2"), person("3")
        join(a, s, id="v"); join(c, s, id="v")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899"); join(b, s, room="900", kind="stream", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=5, sound=True)
        ok(a.wait(on="sharing", what="screen", id="mine", timeout=6)["is"]); b.wait(on="video", user="1", timeout=6)
        live = FOLDER + "/game.f32"; whole = FOLDER + "/whole.f32"; game_sound(whole, 45, amp=2.0); open(live, "wb").close()
        # What the players may do is little (tone.py), so the voices use all of it and the tone beside them a tenth.
        said = array.array("f"); said.frombytes(open(mics[0][5:], "rb").read()); loudest = f"{max(map(abs, said)):.4f}"
        def put(p): players.append(p[0]); return p[0]
        def again_on(other): return put(tone_player(OTHER if other else HEARD, 0, "--follow", a.sound, "--loudest", loudest, "--late", "0.1"))
        def game_on(other):
            # Both follow a file that grows as time goes by, the second a little behind.
            if not other:
                def grow():
                    pcm, began, at = open(whole, "rb").read(), time.monotonic(), 0
                    with open(live, "ab", buffering=0) as f:
                        while at < len(pcm): to = min(len(pcm), int((time.monotonic() - began) * 48000) * 8); f.write(pcm[at:to]); at = to; time.sleep(0.01)
                threading.Thread(target=grow, daemon=True).start()
            return put(tone_player(OTHER if other else HEARD, 0, "--follow", live, "--late", "0.2" if other else "0.05"))
        once_heard(a, b, c, mics, lambda hz: put(tone_player(HEARD, hz, "--amp", "0.001")), again_on, game_on)
    finally:
        stop_tones(players)
        for h in (a, b, c): close_helper(h)
        s.close(); win.close()

@test
def screen_refused():
    from desk import Desk
    d = Desk(portal=[tool("portal"), "no"])
    try:
        d.env.update(KREW_AV_TEST_PORTAL="1")
        s, a, b = server(), person("1", desk=d), person("2", env={"KREW_AV_TEST_PORTAL": "1"})
        for x in (a, b):
            join(x, s, room="9" + x.user, kind="stream", own=True); x.do("screen", id="c", on=True, w=1280, h=720, fps=30, sound=False)
            e = x.wait(on="sharing"); ok(not e["is"] and bool(e["why"]) == (x is b), e)    # no is no news; no portal is
        a.close(); b.close()
    finally: d.close()

def screen_refused_windows():
    """Nobody chose a window: no KREW_AV_TEST_WINDOW means no screen."""
    s, a = server(), person("1")
    join(a, s, room="900", kind="stream", own=True, id="mine")
    a.do("screen", id="mine", on=True, w=1280, h=720, fps=30, sound=False)
    e = a.wait(on="sharing", what="screen", id="mine")
    ok(not e["is"] and e["why"] == "Nothing was chosen.", e)
    a.close()

def window_colours(h, key, left, right, timeout=6):
    end = time.monotonic() + timeout
    while True:
        try:
            is_colour(h.colour(key, .25, .5), left, 60); is_colour(h.colour(key, .75, .5), right, 60); return
        except Fail:
            if time.monotonic() > end: raise
            time.sleep(0.05)

def choosing():
    """The panel's list: two windows of our own with names, sizes and colours; closing one; off leaves nothing."""
    from window import TestWindow, GREEN as WGREEN, YELLOW as WYELLOW
    a = TestWindow(title="krew-av test one", x=80, y=80)
    b = TestWindow(left=WGREEN, right=WYELLOW, title="krew-av test two", x=520, y=80)
    try:
        h = Helper(BINARY, FOLDER, env={"KREW_AV_TEST_WINDOW": f"{a.hwnd},{b.hwnd}"})
        try:
            h.mark()
            h.do("screens", on=True, w=200, h=200)
            e = h.wait(on="screens", timeout=5)
            ok(e["asks"] is False, e)
            items = {x["id"]: x for x in e["items"]}
            ka, kb = f"w:{a.hwnd}", f"w:{b.hwnd}"
            ok(set(items) == {ka, kb}, items)
            for key, title in ((ka, "krew-av test one"), (kb, "krew-av test two")):
                it = items[key]
                ok(it["kind"] == "window" and it["name"] == title, it)
                ok(it["app"] and not it["app"].lower().endswith(".exe"), it)
                ok(it["w"] == 400 and it["h"] == 300, it)
            films = {}
            for key, left, right in ((ka, RED, BLUE), (kb, (0, 255, 0), (255, 255, 0))):
                films[key] = h.wait(on="film", key="pick:" + key, timeout=5)["path"]
                fr = h.wait(on="frame", key="pick:" + key, timeout=6)
                ok(0 < fr["w"] <= 200 and 0 < fr["h"] <= 200 and fr["w"] % 2 == 0 and fr["h"] % 2 == 0, fr)
                ok((fr["w"], fr["h"]) == (200, 150), fr)
                window_colours(h, "pick:" + key, left, right)
            h.mark()
            a.close()
            e = h.wait(on="screens", timeout=5)
            ok([x["id"] for x in e["items"]] == [kb], e)
            h.wait(on="dark", key="pick:" + ka, timeout=5)
            h.wait(on="frame", key="pick:" + kb, timeout=5)
            h.mark()
            h.do("screens", on=False)
            h.wait(on="dark", key="pick:" + kb, timeout=5)
            h.none(2.5, on="frame")
            h.none(0.2, on="screens")
            h.forget_films()
            for path in films.values(): ok(not mapping_exists(path), "shared memory left behind", path)
        finally:
            h.close()
    finally:
        a.close(); b.close()

def window_silent():
    """Windows does not tell of every picture it captured. A share goes on all the same, and does not stand still for good."""
    from window import TestWindow
    win = TestWindow(animate=True)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": str(win.hwnd), "KREW_AV_LOSE_ARRIVALS": "1"}); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
        a.wait(on="sharing", what="screen", id="mine", **{"is": True})
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1"); b.do("look", id="theirs", user="1", on=True, w=400, h=300); b.wait(on="frame")
        # What the capture gives, not how often the same picture is sent again: the bar has to go on moving.
        looks, end = [], time.monotonic() + 4
        while time.monotonic() < end:
            looks.append(tuple(b.colour("call:theirs:1", x / 32 + 1 / 64, .5)[1] > 128 for x in range(32))); time.sleep(0.1)
        moves = sum(x != y for x, y in zip(looks, looks[1:]))
        print("window_silent: it moved", moves, "times in", len(looks), "looks", flush=True)
        ok(moves > len(looks) // 3, "the picture stood still", moves, "of", len(looks))
        a.close(); b.close()
    finally:
        win.close()

def window_rests():
    """A stream that nobody can see is not fetched: its sound and the voices go on, so does a share of one's own, and it is back at once."""
    from window import TestWindow
    theirs, own = TestWindow(animate=True), TestWindow(title="krew-av own", x=520, animate=True)
    try:
        s = server(); s.groups.update({"900": 899, "901": 899})
        a = person("1", "tone:1000", env={"KREW_AV_TEST_WINDOW": str(theirs.hwnd)}); b = person("2", env={"KREW_AV_TEST_WINDOW": str(own.hwnd)})
        join(a, s); join(b, s)
        for x, win, room in ((a, theirs, "900"), (b, own, "901")):
            join(x, s, room=room, kind="stream", own=True, id="mine", group="899")
            x.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
            x.wait(on="sharing", what="screen", id="mine", **{"is": True})
        look = lambda x, user, rest: x.do("look", id="theirs", user=user, on=True, w=400, h=300, rest=rest)
        for x, user, room in ((b, "1", "900"), (a, "2", "901")):
            join(x, s, room=room, kind="stream", id="theirs", group="899"); x.wait(on="video", user=user); look(x, user, False); x.wait(on="frame")
        back = []
        for n in range(6):
            look(b, "1", True); time.sleep(0.6 + n * 0.17)
            b.mark(); a.mark(); hears(b, 1000, seconds=1.5)
            ok(not b.all(on="frame", key="call:theirs:1"), "pictures came all the same", len(b.all(on="frame", key="call:theirs:1")))
            ok(len(a.all(on="frame", key="call:theirs:2")) > 10 / SLOW, "one's own share stood still", len(a.all(on="frame", key="call:theirs:2")))
            sees(b, "call:theirs:1")                          # the last picture is still there
            b.mark(); start = time.monotonic(); look(b, "1", False); b.wait(on="frame", key="call:theirs:1"); back.append(int((time.monotonic() - start) * 1000))
            sees(b, "call:theirs:1")
        print("note: back after", back, "ms", flush=True)
        ok(max(back) < 1500 * SLOW, "came back late, in ms:", back)
        a.close(); b.close()
    finally:
        theirs.close(); own.close()

def window_share():
    """A window of the test's own, shared into a call by source: the colours arrive, closing it ends sharing."""
    from window import TestWindow
    win = TestWindow()
    try:
        s, b = server(), person("2")
        a = person("1", env={"KREW_AV_TEST_WINDOW": str(win.hwnd)})
        s.groups["900"] = 899
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
        ok(a.wait(on="sharing", what="screen", id="mine", **{"is": True})["is"])
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1", w=400, h=300)
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        b.wait(on="frame", w=400, h=300)
        sees(b, "call:theirs:1")
        win.close()
        e = a.wait(on="sharing", what="screen", id="mine", **{"is": False})
        b.wait(on="dark", key="call:theirs:1")
        a.close(); b.close()
    finally:
        win.close()

def window_change():
    """Sharing another source while live: the other side sees its colours and new size, and the video never ends."""
    from window import TestWindow, GREEN as WGREEN, YELLOW as WYELLOW
    first = TestWindow(title="krew-av change one", x=80, y=80)
    second = TestWindow(width=640, height=360, left=WGREEN, right=WYELLOW, title="krew-av change two", x=520, y=80)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": f"{first.hwnd},{second.hwnd}"}); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{first.hwnd}", w=400, h=300, fps=30, sound=False)
        ok(a.wait(on="sharing", what="screen", id="mine", **{"is": True})["is"])
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1", w=400, h=300)
        b.do("look", id="theirs", user="1", on=True, w=640, h=360)
        b.wait(on="frame", w=400, h=300)
        sees(b, "call:theirs:1")
        a.mark(); b.mark()
        a.do("screen", id="mine", on=True, source=f"w:{second.hwnd}", w=640, h=360, fps=30, sound=False)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=5)
        ok(sh["is"] is True and sh["why"] == "", sh)
        b.wait(on="video", user="1", w=640, h=360, timeout=5)
        b.wait(on="frame", w=640, h=360, timeout=5)
        window_colours(b, "call:theirs:1", (0, 255, 0), (255, 255, 0), timeout=5)
        # A source that is not there leaves the old source running and says why with is true.
        a.mark(); b.mark()
        a.do("screen", id="mine", on=True, source="w:4294967295", w=640, h=360, fps=30, sound=False)
        sh = a.wait(on="sharing", what="screen", id="mine", timeout=5)
        ok(sh["is"] is True and sh["why"] == "That window is not there any more.", sh)
        b.wait(on="frame", key="call:theirs:1", timeout=3)
        window_colours(b, "call:theirs:1", (0, 255, 0), (255, 255, 0), timeout=4)
        ok(not a.all(on="sharing", **{"is": False}), "sharing ended", a.all(on="sharing"))
        ok(not b.all(on="dark", key="call:theirs:1"), "video ended")
        ok(not b.all(on="video", user="1", **{"is": False}), "video ended")
        ok(not a.all(on="call", state="ended") and not b.all(on="call", state="ended"), "call ended")
        b.mark(); time.sleep(0.6); ok(len(b.all(on="frame", key="call:theirs:1")) >= 1, "stopped after the change")
        a.do("screen", id="mine", on=False)
        a.wait(on="sharing", what="screen", **{"is": False})
        b.wait(on="dark")
        a.close(); b.close()
    finally:
        first.close(); second.close()

def window_encoders():
    """The graphics card encodes; when it breaks in the middle, or there is none, the processor goes on and nobody misses a second."""
    from window import TestWindow
    win = TestWindow(animate=True)
    try:
        for name, env in (("card", {}), ("breaks", {"KREW_AV_CARD_BREAKS": "25"}), ("none", {"KREW_AV_NO_CARD": "1"})):
            s = server(); s.groups["900"] = 899
            a = person("1", env={"KREW_AV_TEST_WINDOW": str(win.hwnd), "KREW_AV_LOG": "1", **env}); b = person("2")
            join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
            a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
            a.wait(on="sharing", what="screen", id="mine", **{"is": True})
            join(b, s, room="900", kind="stream", id="theirs", group="899")
            b.wait(on="video", user="1"); b.do("look", id="theirs", user="1", on=True, w=400, h=300)
            b.wait(on="frame"); times = []
            end = time.monotonic() + 3
            while time.monotonic() < end:
                b.mark(); b.wait(on="frame", timeout=1.5); times.append(time.monotonic())
            gap = max(y - x for x, y in zip(times, times[1:]))
            sees(b, "call:theirs:1")
            said = open(a.log.name, encoding="utf-8", errors="replace").read()
            used = re.findall(r"encoding \S+ at \d+ kbit with (\S+)", said)
            print(f"window_encoders {name}: {used}, longest gap {gap * 1000:.0f} ms, {len(times) / 3:.0f} a second", flush=True)
            hard = [u for u in used if re.match("h264_(nvenc|amf|mf)$", u)]
            if name == "none": ok(used and not hard, used)
            if name == "breaks" and hard: ok(used[-1] not in hard, used)
            ok(gap < 0.7 and len(times) > 40 / SLOW, name, gap, len(times))
            a.close(); b.close()
    finally:
        win.close()

def window_codecs():
    """One's screen goes out in the best codec that everybody there takes, and in another at once when somebody comes who does not."""
    from window import TestWindow
    win = TestWindow(animate=True)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": str(win.hwnd)}); b = person("2")
        a.do("screens", on=True, w=160, h=90)  # the panel: the card is looked at
        time.sleep(1.5)
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screens", on=False)
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
        a.wait(on="sharing", what="screen", id="mine", **{"is": True})
        def sent():
            """The codec by the payload type of the last picture's packet."""
            c = s.conn("900", "1"); kinds = {x["payload_type"]: n for n, x in c.codecs.items()}
            return kinds.get(getattr(c, "last_type", None))
        def watch(h):
            join(h, s, room="900", kind="stream", id="theirs", group="899")
            h.wait(on="video", user="1"); h.do("look", id="theirs", user="1", on=True, w=400, h=300); h.wait(on="frame"); sees(h, "call:theirs:1")
        def becomes(name, *who):
            end = time.monotonic() + 5
            while sent() != name and time.monotonic() < end: time.sleep(0.05)
            ok(sent() == name, "sent", sent(), "not", name)
            time.sleep(0.3)
            for h in who: h.mark(); h.wait(on="frame", timeout=3); sees(h, "call:theirs:1")
            print("window_codecs:", name, "seen by", len(who), flush=True)
        watch(b)
        can = [n for n, x in s.conn("900", "1").codecs.items() if x["type"] == "video" and x.get("encode")]
        print("window_codecs: this computer encodes", can, flush=True)
        if len(can) > 1:
            becomes(can[0], b)
            d = person("3", env={"KREW_AV_NO_DECODE": can[0]}); watch(d)
            becomes(can[1], b, d)
            e = person("4", env={"KREW_AV_NO_DECODE": "AV1,H265"}); watch(e)
            becomes("H264", b, d, e)
            e.do("hang", id="theirs"); becomes(can[1], b, d)
            d.do("hang", id="theirs"); becomes(can[0], b)
            d.close(); e.close()
        a.close(); b.close()
    finally:
        win.close()

def window_still():
    """Back and forth between two windows in which nothing moves: each time the one picture there is arrives."""
    from window import TestWindow, GREEN as WGREEN, YELLOW as WYELLOW
    first = TestWindow(title="krew-av still one", x=80, y=80)
    second = TestWindow(left=WGREEN, right=WYELLOW, title="krew-av still two", x=520, y=80)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": f"{first.hwnd},{second.hwnd}"}); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{first.hwnd}", w=400, h=300, fps=30, sound=False)
        a.wait(on="sharing", what="screen", id="mine", **{"is": True})
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1")
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        b.wait(on="frame"); window_colours(b, "call:theirs:1", RED, BLUE)
        late = []
        for turn in range(12):
            win, left, right = ((second, (0, 255, 0), (255, 255, 0)), (first, RED, BLUE))[turn % 2]
            a.mark(); start = time.monotonic()
            a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=400, h=300, fps=30, sound=False)
            try:
                a.wait(on="sharing", what="screen", id="mine", timeout=4)
                window_colours(b, "call:theirs:1", left, right, timeout=4)
            except Fail: late.append((turn, round(time.monotonic() - start, 1)))
        ok(not late, "the new window was not seen", late)
        a.close(); b.close()
    finally:
        first.close(); second.close()

def window_bad_source():
    """A source that is not there, or not in the list, is refused; no source is nothing chosen."""
    from window import TestWindow
    listed = TestWindow(x=80, y=80)
    other = TestWindow(x=520, y=80)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": str(listed.hwnd)})
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{other.hwnd}", w=400, h=300, fps=30, sound=False)
        e = a.wait(on="sharing", what="screen")
        ok(not e["is"] and e["why"] == "That window is not there any more.", e)
        gone = TestWindow(x=520, y=80); gone_hwnd = gone.hwnd; gone.close()
        a.mark()
        a.do("screen", id="mine", on=True, source=f"w:{gone_hwnd}", w=400, h=300, fps=30, sound=False)
        e = a.wait(on="sharing", what="screen")
        ok(not e["is"] and e["why"] == "That window is not there any more.", e)
        a.mark()
        a.do("screen", id="mine", on=True, w=400, h=300, fps=30, sound=False)
        e = a.wait(on="sharing", what="screen")
        ok(not e["is"] and e["why"] == "Nothing was chosen.", e)
        a.close()
    finally:
        listed.close(); other.close()

def window_auto():
    """w 0: as large as the source is, at most 3840x2160, even numbers."""
    from window import TestWindow
    win = TestWindow(width=401, height=301, x=80, y=80)
    try:
        s = server(); s.groups["900"] = 899
        a = person("1", env={"KREW_AV_TEST_WINDOW": str(win.hwnd)}); b = person("2")
        join(a, s, room="900", kind="stream", own=True, id="mine", group="899")
        a.do("screen", id="mine", on=True, source=f"w:{win.hwnd}", w=0, h=0, fps=30, sound=False)
        ok(a.wait(on="sharing", what="screen", id="mine", **{"is": True})["is"])
        join(b, s, room="900", kind="stream", id="theirs", group="899")
        b.wait(on="video", user="1", w=400, h=300)
        b.do("look", id="theirs", user="1", on=True, w=400, h=300)
        b.wait(on="frame", w=400, h=300)
        sees(b, "call:theirs:1")
        a.do("screen", id="mine", on=False)
        a.wait(on="sharing", what="screen", **{"is": False})
        b.wait(on="dark")
        a.close(); b.close()
    finally:
        win.close()

@test
def asks():
    """On Linux the desktop's own portal asks: there is no list, only asks true."""
    h = Helper(BINARY, FOLDER)
    h.mark()
    h.do("screens", on=True, w=200, h=200)
    e = h.wait(on="screens", timeout=5)
    ok(e["asks"] is True and e["items"] == [], e)
    h.do("screens", on=False)
    time.sleep(0.3)
    ok(not h.all(on="film"), "films without a list")
    h.close()

@test
def screen_not_chosen():
    from desk import Desk
    for how in ("early", "waits"):
        d = Desk(portal=[tool("portal"), how])
        try:
            d.env.update(KREW_AV_TEST_PORTAL="1")
            s, a = server(), person("1", desk=d)
            join(a, s, room="91", kind="stream", own=True); a.do("screen", id="c", on=True, w=1280, h=720, fps=30, sound=False)
            if how == "waits":                                     # thought better of it while the desktop still asks
                time.sleep(1.5); ok(not a.all(on="sharing"), "answered for the person"); a.mark()
                at = time.monotonic(); a.do("screen", id="c", on=False); a.wait(on="sharing"); ok(time.monotonic() - at < 3, "held up", time.monotonic() - at)
            else: e = a.wait(on="sharing"); ok(not e["is"] and e["why"] == "", e)
            a.close()
        finally: d.close()

@test
def real_cameras():
    s = server()
    # The sanitizer insists on being the first thing loaded
    asan = subprocess.run(["cc", "-print-file-name=libasan.so"], capture_output=True, text=True).stdout.strip()
    first = os.path.realpath(asan) + ":" if b"libasan" in open(BINARY, "rb").read() else ""
    b = person("2"); join(b, s)
    a = person("1", env={"LD_PRELOAD": first + tool("camera.so"), "FAKE_JPEG": MEDIA + "/still.jpg"}); join(a, s)
    for kind in ("yuyv", "mjpeg", "nv12"):
        a.mark(); b.mark()
        a.do("camera", id="c", on=True, device="/dev/fake-" + kind, w=640, h=480, fps=30)
        ok(a.wait(on="sharing", **{"is": True}))
        b.do("look", id="c", user="1", on=True, w=640, h=480); b.wait(on="frame", w=640, h=480); sees(b, "call:c:1")
        if kind == "nv12": ok(a.wait(on="sharing", **{"is": False})["why"], "pulled out in silence")
        else: a.do("camera", id="c", on=False); a.wait(on="sharing", **{"is": False})
        b.wait(on="dark")
    for path in ("/dev/none", "/etc/passwd", "/dev/../etc/passwd", "/dev/null"):
        a.mark(); a.do("camera", id="c", on=True, device=path, w=640, h=480, fps=30); e = a.wait(on="sharing"); ok(not e["is"] and e["why"], path)
    a.close(); b.close()

@test
def call_junk():
    """A server gone mad: odd JSON, odd MLS messages, odd packets under the right key."""
    s = server(); a, b = person("1", "tone:440"), person("2")
    join(a, s); join(b, s); hears(b, 440)
    a.do("camera", id="c", on=True, device="", w=320, h=180, fps=30); b.do("look", id="c", user="1", on=True, w=320, h=180); b.wait(on="frame")
    r = s.random; c = s.conn("500", "2"); x = s.conn("500", "1").ssrc
    odd = [None, -1, 1e300, "", "x" * 3000, [], {}, [[]], True, "99999999999999999999999", {"a": {"b": []}}]
    keys = ["user_id", "user_ids", "ssrc", "streams", "video_ssrc", "audio_ssrc", "transition_id", "protocol_version", "epoch", "secret_key", "mode", "heartbeat_interval"]
    def go():
        for i in range(1500):
            op = r.choice([3, 5, 6, 9, 11, 12, 13, 15, 18, 20, 21, 22, 24, 99, None, -5])
            c.text(op, r.choice([r.choice(odd), {r.choice(keys): r.choice(odd) for _ in range(4)}]), False)
            s.frame(c.writer, 1, r.randbytes(r.randrange(60)))
        for i in range(400): s.frame(c.writer, 2, bytes([0, 0, r.choice([25, 27, 29, 30, 7])]) + r.randbytes(r.randrange(200)))
    def packets():
        for i in range(1500):
            kind = r.choice([103, 104, 120, 101, 105, 107, 109, 111, 35, 200 - 128, 77])
            head = struct.pack(">BBHII", r.choice([0x80, 0x90, 0xB0, 0x9F]), kind | r.choice([0, 128]), r.randrange(65536), r.randrange(1 << 32), r.choice([x, x + 1, x + 2, 5]))
            head += r.randbytes(4 * (head[0] & 15)) + (struct.pack(">HH", 0xBEDE, r.randrange(4)) if head[0] & 16 else b"")
            s._send(c, head, r.randbytes(r.randrange(1100)))
            s._send(c, struct.pack(">BBHI", 0x80 | r.randrange(32), r.randrange(200, 208), r.randrange(20), x), r.randbytes(r.randrange(100)))
            s.udp.sendto(r.randbytes(r.randrange(100)), c.addr)
    s.call(go)
    for _ in range(4): s.call(packets); time.sleep(0.2)
    b.mark(); s.cut("500", "2"); b.do("hang", id="c"); b.wait(on="call", state="ended")
    join(b, s, session="well")
    try: hears(b, 440)                                     # none the worse for it
    except Fail as e:
        g = s.rooms["500"]
        raise Fail(e, g.log[-12:], g.leaves, g.changes, g.epoch, g.waiting, {k: v for k, v in (g.round or {}).items() if k != "message"})
    if SLOW == 1: ok(b.memory()["Private_Dirty:"] < 120000, b.memory())
    a.close(); b.close()

# ---- the program itself

@test
def idle_and_odd_input():
    h = Helper(BINARY, FOLDER)
    time.sleep(1); c = h.cpu(); time.sleep(3)
    ok(h.cpu() - c <= 0.03 * SLOW, "idle work", h.cpu() - c)
    for line in [b"\n", b"{\n", b"[]\n", b"null\n", b'{"do":5}\n', b'{"do":"nothing","x":[1,{"y":null}]}\n', b"[" * 100000 + b"\n", b'{"do":"play"}\n',
                 b'{"do":"call"}\n', b'{"do":"call","id":"x"}\n', b'{"do":"hang","id":"none"}\n', b'{"do":"seek","id":"p","to":1e999}\n', b"\xff\xfe\0\n",
                 b'{"do":"look","id":1,"user":[],"w":-5}\n', b'{"do":"volume","user":"1","to":-1e30}\n', b'{"do":"recorded","keep":true}\n', b'{"do":"camera","id":"q","on":true}\n']:
        h.raw(line)
    h.mark(); h.do("devices")
    e = h.wait(on="devices"); ok(all(isinstance(e[k], list) for k in ("inputs", "outputs", "cameras")))
    h.raw(b"x" * 5000000 + b"\n"); h.mark(); h.do("devices"); h.wait(on="devices")
    if SLOW == 1: ok(h.memory()["Private_Dirty:"] < 30000, h.memory())
    h.close()

def windows_sandbox_checks(pid):
    """What Windows offers in place of NoNewPrivs: a one-process job, no child processes, and the policies sandbox.cpp sets."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetProcessMitigationPolicy.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
    k32.GetProcessMitigationPolicy.restype = wintypes.BOOL
    k32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    k32.IsProcessInJob.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(0x1000 | 0x0400, False, pid)
    ok(h, "cannot open the helper process", ctypes.get_last_error())
    try:
        job = wintypes.BOOL()
        ok(k32.IsProcessInJob(h, None, ctypes.byref(job)) and job.value, "not in a job of its own")
        for policy, want, what in ((3, 3, "strict handle check"), (6, 1, "extension points"), (10, 3, "image load")):
            v = ctypes.c_uint32()
            ok(k32.GetProcessMitigationPolicy(h, policy, ctypes.byref(v), ctypes.sizeof(v)), "no", what, ctypes.get_last_error())
            ok(v.value & want == want, what, bin(v.value))
    finally:
        k32.CloseHandle(h)

@test
def without_the_test_doors():
    """As Krew starts it: nothing of the tests works, it says nothing, and it is shut in."""
    s, w = server(), web()
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    if not WINDOWS:
        env.update(XDG_RUNTIME_DIR=FOLDER, DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent")
    for k in ("KREW_AV_TEST", "KREW_AV_LOG", "PULSE_SERVER", "PIPEWIRE_REMOTE", "KREW_AV_TEST_WINDOW"): env.pop(k, None)
    home = os.path.join(os.path.dirname(os.path.abspath(__file__)), "must-not-exist.ogg")      # not a place it may write to
    lines = [{"do": "play", "id": "p", "url": w.url + "tone.ogg"}, {"do": "record", "path": home}, {"do": "sound", "url": w.url + "tone.ogg", "gain": 100},
             {"do": "call", "id": "far", "kind": "voice", "endpoint": "ws://192.0.2.1", "server": "1", "channel": "1", "user": "1", "session": "s", "token": "tok-1"},
             {"do": "call", "id": "near", "kind": "voice", "endpoint": s.endpoint, "server": "1", "channel": "1", "user": "1", "session": "s", "token": "tok-1"}]
    if WINDOWS:
        # A voice call opens the microphone unless muted; on Windows that would be the real one.
        lines.insert(0, {"do": "mute", "on": True})
    p = subprocess.Popen([BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    p.stdin.write(b"".join(json.dumps(x).encode() + b"\n" for x in lines)); p.stdin.flush()
    time.sleep(4)
    if WINDOWS: windows_sandbox_checks(p.pid)
    else: status = open(f"/proc/{p.pid}/status").read()
    out, err = p.communicate(timeout=10); said = [json.loads(x) for x in out.splitlines()]
    ok([e for e in said if e["on"] == "end" and e["why"]], "played from http", said); ok(not w.asked, w.asked)
    ok(not os.path.exists(home), "wrote where it must not")
    ok([e for e in said if e["on"] == "trouble" and e.get("text") == "Could not write the recording."], said)
    ok(not [e for e in said if e.get("id") == "far" and e.get("state") == "up"])
    ok(err == b"" and p.returncode == 0, err, p.returncode)
    if WINDOWS:
        ok(not [e for e in said if e["on"] == "level"], "the microphone was opened", said)
    else:
        ok("NoNewPrivs:\t1" in status)

@test
def ends_with_its_parent():
    if WINDOWS:
        # The middle program holds its own pipe open to the helper; killing it closes the helper's input.
        code = ("import os, subprocess, sys, time\n"
                "r, w = os.pipe()\n"
                f"p = subprocess.Popen([{BINARY!r}], stdin=r)\n"
                "print(p.pid, flush=True)\n"
                "time.sleep(60)\n")
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                             env=dict(os.environ, KREW_AV_TEST="1"))
        line = ""
        while not line.strip().isdigit():
            line = p.stdout.readline()
            if not line: raise Fail("the middle program said nothing")
        pid = int(line); time.sleep(0.5); p.kill(); p.wait()
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; k32.OpenProcess.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]; k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]; k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]; k32.TerminateProcess.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k32.OpenProcess(0x00100000 | 0x1000, False, pid)       # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not h: return                                          # already gone
        try:
            r = k32.WaitForSingleObject(h, 5000)
            code_out = wintypes.DWORD()
            k32.GetExitCodeProcess(h, ctypes.byref(code_out))
            if r != 0:
                k32.TerminateProcess(h, 1)
                raise Fail("still there", pid)
            ok(code_out.value == 0, "ended with", code_out.value)
        finally:
            k32.CloseHandle(h)
        return
    code = f"import subprocess,time,sys\np=subprocess.Popen([{BINARY!r}],stdin=subprocess.PIPE)\nprint(p.pid,flush=True)\ntime.sleep(60)"
    r, w = os.pipe()                          # keeps the helper's input open after its parent has died
    p = subprocess.Popen([sys.executable, "-c", code.replace("subprocess.PIPE", str(r))], stdout=subprocess.PIPE, pass_fds=[r],
                         env=dict(os.environ, XDG_RUNTIME_DIR=FOLDER, KREW_AV_TEST="1"))
    line = b""
    while not line.strip().isdigit(): line = p.stdout.readline()
    pid = int(line); time.sleep(0.5); p.kill(); p.wait()
    for _ in range(40):
        time.sleep(0.1)
        try:
            if open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "Z": return
        except OSError: return
    os.kill(pid, 9)
    raise Fail("still there")

@test
def overlan_pipe():
    """The snapshot from a made-up Overlan service: absent, wrong version, garbage, then right."""
    from overlan import OverlanFake, make_state
    folder = os.path.join(FOLDER, "ovl")
    os.makedirs(folder, exist_ok=True)
    me = (1, "Me", "127.0.0.2")
    members = [{"id": 2, "name": "AkiraRub", "address": "127.0.0.3", "online": True, "path": "direct", "rtt": 81, "loss": 0, "jitter": 2},
               {"id": 3, "name": "Bao", "address": "127.0.0.4", "online": False, "path": "relay", "rtt": None, "loss": 5, "jitter": 3}]
    fake = OverlanFake(folder)
    path = fake.path
    fake.close()
    h = None
    try:
        # Without a made-up one named, a test finds none, also where a real one is installed.
        h = Helper(BINARY, folder, name="none")
        h.do("overlan", now=True)
        ok(h.wait(on="overlan_probe", timeout=5)["why"] == "none in this test", "a test reached for the real service")
        h.close()
        h = Helper(BINARY, folder, name="ovl", env={"KREW_AV_TEST_OVERLAN": path, "KREW_AV_TEST_OVERLAN_EVERY_MS": "100"})
        h.do("overlan", now=True)
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], "found a service that is not there", e)
        # Watching: still nothing, then a wrong version, then garbage, then the right one.
        h.mark()
        h.do("overlan")
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], e)
        fake = OverlanFake(folder, state=make_state(me, members), path=path)
        fake.hello_version = 2
        time.sleep(0.5)
        h.mark()
        h.do("overlan", now=True)
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], "took another version", e)
        fake.hello_version = 1
        fake.garbage = True
        h.mark()
        h.do("overlan", now=True)
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], "took garbage", e)
        fake.garbage = False
        # The watch looks again by itself within its retry time.
        end = time.monotonic() + 3
        good = None
        while time.monotonic() < end and good is None:
            h.mark()
            h.do("overlan")
            try:
                e = h.wait(on="overlan_probe", timeout=1)
                if e["ok"]: good = e
            except Fail:
                pass
            time.sleep(0.05)
        ok(good is not None, "the watch never found the service")
        ok(good["self"] == "127.0.0.2" and good["self_id"] == 1, good)
        ok(len(good["members"]) == 2, good)
        a, b = good["members"]
        ok((a["id"], a["name"], a["address"], a["online"], a["path"], a["rtt"], a["loss"], a["jitter"]) == (2, "AkiraRub", "127.0.0.3", True, "direct", 81, 0, 2), a)
        ok((b["id"], b["online"], b["path"], b["rtt"], b["loss"]) == (3, False, "relay", -1, 5), b)
        ok(good["generation"] >= 1, good)
        # Only the snapshot request was ever sent.
        ok(fake.requests, "no request reached the service")
        for r in fake.requests:
            ok(json.loads(r) == {"id": 1, "command": {"type": "get_state"}}, r)
        # An answer that is not the state is not taken.
        fake.state = {"hello": "world"}
        h.mark()
        h.do("overlan", now=True)
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], "took a state that was none", e)
        # What it says must not lead outside: no address of the internet and no "any" is believed.
        for mine, other in (("0.0.0.0", "127.0.0.3"), ("8.8.8.8", "127.0.0.3"), ("127.0.0.2", "8.8.8.8"), ("127.0.0.2", "224.0.0.1")):
            fake.set_state(make_state((1, "Me", mine), [dict(members[0], address=other)]))
            h.mark()
            h.do("overlan", now=True)
            e = h.wait(on="overlan_probe", timeout=5)
            ok(not e["ok"] and not e["members"], "believed an address outside", mine, other, e)
        # The service goes away: absent again, at once and in the watch.
        fake.close()
        h.mark()
        h.do("overlan", now=True)
        e = h.wait(on="overlan_probe", timeout=5)
        ok(not e["ok"], e)
        end = time.monotonic() + 3
        gone = False
        while time.monotonic() < end and not gone:
            h.mark()
            h.do("overlan")
            e = h.wait(on="overlan_probe", timeout=1)
            gone = not e["ok"]
            time.sleep(0.05)
        ok(gone, "the watch still had the service after it closed")
        # Nothing of the chat or of the outside address is written down.
        h.close()
        log = open(h.log.name, "rb").read()
        ok(b"SECRET-CHAT-SENTINEL" not in log and b"203.0.113" not in log, "chat or outside address in the log")
        h = None
    finally:
        if h is not None:
            try: h.close()
            except Exception: pass
        try: fake.close()
        except Exception: pass


@test
def direct_hello():
    """Two helpers in one stream call find each other over Overlan; who is who is asked once."""
    import socket
    from directkit import StreamRoom, loopback
    from overline import PORTS
    folder = os.path.join(FOLDER, "dhello")
    os.makedirs(folder, exist_ok=True)
    r = StreamRoom(BINARY, folder, count=2, group=1)
    spy = None
    try:
        a, b = r.parties
        ask_a = a.h.wait(on="direct_ask", id="mine", timeout=8)
        ask_b = b.h.wait(on="direct_ask", id="theirs", timeout=8)
        ok((ask_a["member"], ask_a["overlan"], ask_a["user"]) == (2, "Friend2", "2"), ask_a)
        ok((ask_b["member"], ask_b["overlan"], ask_b["user"]) == (1, "Friend1", "1"), ask_b)
        r.wait_peer(a, "2", ok=False)
        r.answer(a, 2, "2", True)
        r.answer(b, 1, "1", True)
        e = r.wait_peer(a, "2", ok=True)
        p = [x for x in e["peers"] if x["user"] == "2"][0]
        ok((p["member"], p["name"], p["path"], p["rtt"], p["loss"]) == (2, "Friend2", "direct", 40, 0), p)
        r.wait_peer(b, "1", ok=True)
        ok(len(a.h.all(on="direct_ask")) == 1 and len(b.h.all(on="direct_ask")) == 1, "asked more than once")

        # A member of the network who is not in the call hears only that this PC runs Krew.
        spy_addr = loopback(9, group=1)[-1]
        spy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        spy.bind((spy_addr, PORTS[3]))
        spy.settimeout(0.3)
        a.set_members(a.members + [{"id": 9, "name": "Spy", "address": spy_addr, "online": True, "path": "direct", "rtt": 10, "loss": 0}])
        def heard(party):
            end = time.monotonic() + 2.6
            while time.monotonic() < end:
                try: p, who = spy.recvfrom(4096)
                except socket.timeout: continue
                if who[0] == party.address: return p, who
            raise Fail("the member not in the call got no hello")
        hello, port_a = heard(a)
        ok(hello[:4] == b"KD\x01\x01" and len(hello) == 75, hello[:8], len(hello))
        ok(b"Friend1" not in hello[4:] and b"900" not in hello[4:], "readable hello")

        # Nor can that member send it on as their own: to neither of the two is "Spy" ever anybody.
        b.set_members(b.members + [{"id": 9, "name": "Spy", "address": spy_addr, "online": True, "path": "direct", "rtt": 10, "loss": 0}])
        port_b = heard(b)[1]
        for _ in range(3):
            for who in (port_a, port_b): spy.sendto(hello, who)
            time.sleep(0.1)
        time.sleep(0.4)
        for who in (a, b):
            ok(not any(p["member"] == 9 for e in who.h.all(on="direct") for p in e["peers"]), "a hello sent on by another was believed")
            ok(not who.h.all(on="direct_ask", member=9), "asked about a hello sent on by another")

        # Another call on the same network has another key: neither reads the other's hello.
        folder2 = os.path.join(folder, "other")
        os.makedirs(folder2, exist_ok=True)
        r2 = StreamRoom(BINARY, folder2, count=1, group=2, server_id="901", channel="88", names=["c"], overlan_names=["Other"],
                        users=["3"], env=None)
        try:
            c = r2.parties[0]
            c.set_members([{"id": 1, "name": "Friend1", "address": a.address, "online": True, "path": "direct", "rtt": 40, "loss": 0},
                           {"id": 2, "name": "Friend2", "address": b.address, "online": True, "path": "direct", "rtt": 40, "loss": 0}])
            a.set_members(a.members + [{"id": 3, "name": "Other", "address": c.address, "online": True, "path": "direct", "rtt": 40, "loss": 0}])
            time.sleep(1.6)
            e = r.wait_direct(a, timeout=1)
            ok(not any(p["member"] == 3 for p in e["peers"]), "read a hello from another call", e)
            ce = r2.wait_direct(c, timeout=1)
            ok(not ce["peers"], "another call read our hello", ce)
            ok(not c.h.all(on="direct_ask"), "asked about another call")
            # Out of the call, nothing more is said to the network, and Overlan is not asked either.
            a.h.do("hang", id="mine")
            a.h.wait(on="call", id="mine", state="ended", timeout=5)
            time.sleep(0.5)
            spy.settimeout(0)
            try:
                while True: spy.recvfrom(4096)
            except OSError: pass
            spy.settimeout(0.3)
            asked = len(a.fake.requests)
            end = time.monotonic() + 4.5             # the other one goes on greeting, every two seconds
            while time.monotonic() < end:
                try: _, who = spy.recvfrom(4096)
                except socket.timeout: continue
                ok(who[0] != a.address, "a hello after the call")
            ok(len(a.fake.requests) == asked, "asked Overlan after the call")
        finally:
            r2.close()
    finally:
        if spy is not None: spy.close()
        r.close()


QEMU = "10.0.2.15"                             # what it gives its guest; the host is 10.0.2.2

def direct_unasked():
    """Windows' firewall asks nothing about the socket on a real address."""
    import directkit, winreg
    from overline import PORTS
    me, friend = QEMU, "10.0.2.2"
    def rules():
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules") as k:
            every = [winreg.EnumValue(k, i)[1] for i in range(winreg.QueryInfoKey(k)[1])]
        return [r for r in every if os.path.basename(BINARY).lower() in r.lower()]
    before, was = rules(), directkit.loopback
    directkit.loopback = lambda n, group=1: [me, friend][:n]
    folder = os.path.join(FOLDER, "dunasked")
    os.makedirs(folder, exist_ok=True)
    r = None
    try:
        r = directkit.StreamRoom(BINARY, folder, count=2, group=1)
        time.sleep(3)
        bound = subprocess.run(["netstat", "-an", "-p", "udp"], capture_output=True, text=True).stdout
        ok(rules() == before, "the firewall asked, and blocks until it is answered", rules())
        ok(any(f"{me}:{p} " in bound for p in PORTS), "not bound to one of the ports", bound)
    finally:
        directkit.loopback = was
        if r: r.close()


@test
def direct_known():
    """What the program remembered is used without asking again."""
    from directkit import StreamRoom
    folder = os.path.join(FOLDER, "dknown")
    os.makedirs(folder, exist_ok=True)
    known = {0: [{"member": 2, "user": "2", "ok": True}], 1: [{"member": 1, "user": "1", "ok": True}]}
    r = StreamRoom(BINARY, folder, count=2, group=3, direct_known=known)
    try:
        a, b = r.parties
        r.wait_peer(a, "2", ok=True)
        r.wait_peer(b, "1", ok=True)
        time.sleep(0.3)
        ok(not a.h.all(on="direct_ask") and not b.h.all(on="direct_ask"), "asked although it was known")
    finally:
        r.close()

def gaps(h, key, since):
    """When pictures were shown since then, and the longest time between two."""
    at = [e["_t"] for e in h.all(since=since, on="frame", key=key)]
    return len(at), max((b - a for a, b in zip(at, at[1:])), default=99)

def looks_right(h, key):
    """The made-up screen of Linux has a red and a blue half; the window that stands for it on Windows moves in many colours."""
    if not WINDOWS: return sees(h, key)
    w, hh, px = h.picture(key)
    ok(len(set(px[k] for k in range(0, len(px), 997))) > 8, "an empty picture")

@test
def direct_watch():
    """A shared screen comes straight from Krew to Krew, whole on a bad line, and Discord carries nothing twice."""
    from directkit import StreamRoom
    r = StreamRoom(BINARY, FOLDER, group=4, line=True)
    try:
        a, b = r.parties
        r.net.rate[0], r.net.rtt = 20e6, 0.08
        r.share()
        b.h.wait(on="frame", key="call:theirs:1", timeout=6)
        w = r.wait_way(b, "direct")
        time.sleep(1)                             # what was under way, and Discord's word to the encoder
        looks_right(b.h, "call:theirs:1")
        n, i, t = r.by_discord(), len(b.h.events), time.monotonic()
        time.sleep(4)
        shown, gap = gaps(b.h, "call:theirs:1", i)
        rate = shown / (time.monotonic() - t)
        ok(rate >= 52 / SLOW, "pictures a second", rate)      # Discord's share has 30
        ok(gap < 0.15 * SLOW, "stood still for", gap)
        ok(r.by_discord() - n <= 2, "sent by Discord as well", r.by_discord() - n)
        w = r.watch(b)
        ok(w["fps"] == 60 and (WINDOWS or (w["w"], w["h"]) == (1280, 720)), w)
        near(w["rtt"], 82, 25, "round trip")
        # Six packets of a hundred get lost: what is seen stays whole.
        r.net.loss = 0.06
        time.sleep(1.5)
        i, t, before = len(b.h.events), time.monotonic(), r.watch(b)
        time.sleep(4)
        shown, gap = gaps(b.h, "call:theirs:1", i)
        rate = shown / (time.monotonic() - t)
        ok(rate >= 50 / SLOW, "pictures a second with loss", rate)
        ok(gap < 0.4 * SLOW, "stood still with loss for", gap)
        w = r.watch(b)
        ok(w["way"] == "direct" and w["asked"] + w["repaired"] > before["asked"] + before["repaired"], w)
        looks_right(b.h, "call:theirs:1")
        ok(r.net.biggest <= 1228, "a packet Overlan may have to split", r.net.biggest)
        ok(not [e for e in b.h.all(since=0, on="dark")], "went dark")
        print("note: with loss %.0f pictures a second, longest gap %.0f ms, held %d ms" % (rate, gap * 1000, w["held"]))
        # Looked away: nothing is sent any more, and its encoder goes.
        b.h.do("look", id="theirs", user="1", on=False)
        time.sleep(1)
        n = r.net.sent[0]
        time.sleep(1)
        ok(r.net.sent[0] - n < 2000, "sent to nobody", r.net.sent[0] - n)
    finally:
        r.close()

@test
def direct_falls():
    """The direct way dies: Discord's pictures are there within two seconds and nothing goes dark; it comes back when it is good."""
    from directkit import StreamRoom
    r = StreamRoom(BINARY, FOLDER, group=5, line=True)
    film = "call:theirs:1"
    try:
        a, b = r.parties
        r.net.rate[0], r.net.rtt = 20e6, 0.08
        r.share()
        r.wait_way(b, "direct")
        time.sleep(1.5)
        i, n = len(b.h.events), r.by_discord()
        r.net.cut(True)
        time.sleep(4)
        shown, gap = gaps(b.h, film, i)
        ok(gap < 2.0 * SLOW, "stood still for", gap)
        ok(shown > 30 / SLOW and r.by_discord() > n + 20, "nothing from Discord", shown, r.by_discord() - n)
        w = r.watch(b)
        ok(w["way"] in ("discord", "trying"), w)
        looks_right(b.h, film)
        # The way is good again: ten seconds later the pictures come directly, and nobody sees it happen.
        i, t = len(b.h.events), time.monotonic()
        r.net.cut(False)
        r.wait_way(b, "direct", timeout=30, since=i)
        ok(time.monotonic() - t > 9, "back at once", time.monotonic() - t)
        back = time.monotonic() - t
        time.sleep(1.5)
        shown, over = gaps(b.h, film, i)
        ok(over < 0.6 * SLOW, "stood still on the way back for", over)
        # Overlan itself goes: that is the third change, so it stays with Discord.
        i = len(b.h.events)
        b.fake.set_status("offline")
        time.sleep(3)
        shown, last = gaps(b.h, film, i)
        ok(last < 1.5 * SLOW, "stood still without Overlan for", last)
        ok(shown > 40 / SLOW, "pictures without Overlan", shown)
        i = len(b.h.events)
        b.fake.set_status("connected")
        time.sleep(14)
        ok(not any(w["way"] == "direct" for e in b.h.all(since=i, on="direct") for w in e["watches"]), "direct again after three changes")
        ok(not b.h.all(since=0, on="dark") and not b.h.all(since=0, on="video", **{"is": False}), "it looked like an end")
        looks_right(b.h, film)
        print("note: cut: longest gap %.1f s; back after %.1f s with a gap of %.2f s; Overlan gone: %.1f s" % (gap, back, over, last))
    finally:
        r.close()

@test
def direct_ends():
    """Who shares stops, or their helper is gone: it ends as it does at Discord, and without Overlan all is as it was."""
    from directkit import StreamRoom
    r = StreamRoom(BINARY, FOLDER, group=6, line=True)
    try:
        a, b = r.parties
        r.net.rate[0], r.net.rtt = 20e6, 0.05
        r.share()
        r.wait_way(b, "direct")
        time.sleep(1)
        a.h.do("screen", id="mine", on=False)
        a.h.wait(on="sharing", id="mine", **{"is": False})
        b.h.wait(on="video", user="1", timeout=3, **{"is": False})
        b.h.wait(on="dark", key="call:theirs:1", timeout=3)
        # Sharing again: the way there is found again without a question.
        a.h.mark(); b.h.mark()
        r.share()
        r.wait_way(b, "direct")
        a.h.do("hang", id="mine")
        b.h.wait(on="dark", key="call:theirs:1", timeout=4)
        a.h.wait(on="call", id="mine", state="ended", timeout=5)
    finally:
        r.close()

@test
def direct_many():
    """Three watch over one line of 20 Mbit/s; then the way to one of them gets thin, which costs the others nothing."""
    from directkit import StreamRoom
    r = StreamRoom(BINARY, FOLDER, count=4, group=7, line=True, env={"KREW_AV_TEST_DIRECT_FILL": "1"})
    try:
        a, *watching = r.parties
        r.net.rate[0], r.net.rtt = 20e6, 0.06
        r.share()
        for b in watching: r.wait_way(b, "direct", timeout=25)
        def measure(seconds):
            marks, went, t = [len(b.h.events) for b in watching], dict(r.net.went), time.monotonic()
            time.sleep(seconds)
            span = time.monotonic() - t
            return ([len(b.h.all(since=i, on="frame")) / span for b, i in zip(watching, marks)],
                    [(r.net.went.get((0, j), 0) - went.get((0, j), 0)) * 8e-6 / span for j in (1, 2, 3)])
        time.sleep(5)
        shown, rate = measure(5)
        ok(min(shown) >= 50 / SLOW, "pictures a second", shown, rate)
        ok(9 < sum(rate) < 20.5, "of 20 Mbit/s", rate)
        one = "alike %s a second, %s Mbit/s" % ([round(x) for x in shown], [round(x, 1) for x in rate])
        r.net.rate[0] = 45e6                      # room for all, but not to the last one
        r.net.thin[0, 3] = 4e6
        time.sleep(18)
        shown, rate = measure(5)
        ok(min(rate[:2]) > 1.6 * rate[2] and rate[2] < 4.1, "the thin one holds the others down", rate)
        ok(min(shown[:2]) >= 50 / SLOW and shown[2] >= 24 / SLOW, "pictures a second", shown)
        ok(all(r.watch(b)["way"] == "direct" for b in watching), [r.watch(b) for b in watching])
        print("note: %s; one thin: %s a second, %s Mbit/s" % (one, [round(x) for x in shown], [round(x, 1) for x in rate]))
        # A limit of the user's own holds for all together.
        a.h.do("direct_limits", most=12, relay=False)
        time.sleep(3)
        shown, rate = measure(4)
        ok(sum(rate) < 12.5, "more than the user's limit", rate)
    finally:
        r.close()

@test
def direct_sound():
    """The sound of the screen comes along, whole on a bad line; when the way is cut it goes on by Discord."""
    from desk import Desk
    from directkit import StreamRoom
    d = Desk(portal=[tool("portal"), "yes"], sinks=("speakers",))
    r = None
    try:
        d.env.update(KREW_AV_TEST_PORTAL="1", KREW_AV_TEST_SINK=d.sink("speakers"))
        r = StreamRoom(BINARY, FOLDER, group=9, line=True, desk=d)
        a, b = r.parties
        a.h.do("output", device="speakers", gain=100)
        r.net.rate[0], r.net.rtt = 20e6, 0.08
        music = FOLDER + "/music.f32"
        array.array("f", [0.2 * math.sin(2 * math.pi * 700 * i / 48000) for i in range(48000 * 60)]).tofile(open(music, "wb"))
        d.run("pacat", "-d", "speakers", "--format=float32le", "--channels=1", "--rate=48000", music)
        r.share(sound=True)
        hears(b.h, 700, pure=0.9)
        r.wait_way(b, "direct")
        end = time.monotonic() + 5
        while not (r.watch(b) or {}).get("sound") and time.monotonic() < end: time.sleep(0.1)
        ok(r.watch(b)["sound"], "no sound directly", r.watch(b))
        time.sleep(1)
        loud = str(r.s.conn("900", "1").ssrc)
        ok(r.s.conn("900", "2").wants.get(loud) == 0, "Discord's sound is still asked for", r.s.conn("900", "2").wants)
        hears(b.h, 700, pure=0.97)
        r.net.loss = 0.06
        time.sleep(2)
        at = b.h.heard_from()
        time.sleep(4)
        pcm = b.h.heard(at)
        pure = tone(pcm, 700)[0]
        # A little less than before the loss, for while the pictures are held longer it plays 0.3 % slower.
        ok(pure > 0.94, "with loss it is only so pure:", pure)
        step = 480
        level = [max(abs(v) for v in pcm[k:k + step]) for k in range(0, len(pcm) - step, step)]
        holes = sum(v < 0.1 for v in level)
        ok(holes <= 1, "holes in the sound", holes)
        r.net.loss = 0
        r.net.cut(True)
        time.sleep(3)
        hears(b.h, 700, pure=0.9)
        ok(not r.watch(b)["sound"], r.watch(b))
        print("note: with loss %.3f of the sound is the tone, %d holes in 4 s" % (pure, holes))
    finally:
        if r: r.close()
        d.close()

@test
def direct_thin():
    """A line too thin for anything good: Discord's stream, and no going to and fro."""
    from directkit import StreamRoom
    r = StreamRoom(BINARY, FOLDER, count=2, group=8, line=True, env={"KREW_AV_TEST_DIRECT_FILL": "1"})
    try:
        a, b = r.parties
        r.net.rate[0], r.net.rtt = 1.5e6, 0.06
        r.share()
        time.sleep(26)
        ways = [w["way"] for e in b.h.all(since=0, on="direct") for w in e["watches"]]
        ok(ways and ways[-1] == "discord" and sum(x != y for x, y in zip(ways, ways[1:])) <= 5, ways)
        i = len(b.h.events)
        time.sleep(2)
        ok(len(b.h.all(since=i, on="frame")) >= 40 / SLOW, "pictures by Discord")
    finally:
        r.close()

# ---- running them

def run_one(name):
    """In a process of its own; "passed" on its last line is the only way to pass."""
    if not WINDOWS: signal.alarm(int(75 * SLOW))
    try:
        tests[name]()
        print("passed", flush=True)
    except BaseException:
        traceback.print_exc(limit=-3)
        sys.stderr.flush()
    os._exit(0)

def main():
    global BINARY, FOLDER, MEDIA
    BINARY, top = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    MEDIA = os.path.join(top, "media")
    if WINDOWS:
        skip.update({"sound_server": "needs Linux's desktop (PulseAudio and PipeWire)",
                     "screen_and_its_sound": "needs Linux's desktop (portal, PipeWire and PipeWire-Pulse)",
                     "sound_choices": "needs Linux's desktop (PulseAudio and PipeWire)",
                     "real_cameras": "needs Linux's desktop (V4L2 cameras and LD_PRELOAD)",
                     "direct_sound": "needs Linux's desktop (PipeWire and its portal)",
                     "asks": "needs Linux's desktop (the portal asks)",
                     "screen_not_chosen": "needs Linux's desktop (the portal asks)",
                     "try_mic_desk": "needs Linux's desktop (PulseAudio)"})
        tests["screen_refused"] = screen_refused_windows
        tests["window_silent"] = window_silent
        tests["window_rests"] = window_rests
        tests["window_share"] = window_share
        tests["choosing"] = choosing
        tests["window_change"] = window_change
        tests["window_still"] = window_still
        tests["window_encoders"] = window_encoders
        tests["window_codecs"] = window_codecs
        tests["window_bad_source"] = window_bad_source
        tests["window_auto"] = window_auto
        tests["sound_choosing"] = sound_choosing
        tests["stream_sound"] = stream_sound
        tests["sound_once"] = sound_once_windows
        tests["others_stay_loud"] = others_stay_loud
        if os.environ.get("KREW_TEST_MACHINE") != "1" or not OUTPUTS[0]: skip["others_stay_loud"] = "opens the system's own microphone and output: only on a machine for tests, with KREW_TEST_MACHINE=1"
        tests["stream_sound_whole"] = stream_sound_whole
        tests["stream_sound_large"] = stream_sound_large
        tests["stream_sound_clocks"] = stream_sound_clocks
        import socket
        tests["direct_unasked"] = direct_unasked
        if QEMU not in socket.gethostbyname_ex(socket.gethostname())[2]: skip["direct_unasked"] = "only in the Windows made for tests: elsewhere it would send into a real network"
        if not all(OUTPUTS): skip["sound_once"] = skip["stream_sound_clocks"] = skip["stream_sound_large"] = skip["stream_sound_whole"] = skip["stream_sound"] = "plays on two real outputs: name them in KREW_AV_TEST_OUTPUT and KREW_AV_TEST_OTHER_OUTPUT"
    if not shutil.which("c++"): skip["line_control"] = skip["voice_buffer"] = skip["direct_sound_line"] = "no c++ here; it says the same on every computer"
    elif WINDOWS: skip["voice_buffer"] = skip["direct_sound_line"] = "needs opus to build with; it says the same on every computer"
    if sys.argv[3:4] == ["--one"]:
        FOLDER = os.path.join(top, sys.argv[4])
        os.makedirs(FOLDER, exist_ok=True)
        return run_one(sys.argv[4])
    if not os.path.exists(os.path.join(MEDIA, "concat.txt")):
        from files import make
        os.makedirs(MEDIA, exist_ok=True)
        make(MEDIA)
    tools()
    if WINDOWS:
        from window import capture_refused
        why = capture_refused()
        if why: os.environ["KREW_AV_TEST_PICTURE"] = "1"      # the others only need something to be seen
        if why: skip.update(dict.fromkeys(("screen_share", "comes_back", "window_silent", "window_rests", "window_share", "window_change", "window_still", "window_encoders", "window_codecs", "window_auto", "direct_watch", "direct_many", "direct_falls"), why))
    explicit = bool(sys.argv[3:])
    names = sys.argv[3:] or list(tests)
    default_jobs = min(4, max(2, (os.cpu_count() or 4) // 4)) if WINDOWS else 10
    room, passed = threading.Semaphore(int(os.environ.get("JOBS", default_jobs))), []
    heavy_room = threading.Semaphore(1) if WINDOWS else None
    heavy = {"other_codecs", "camera", "own_camera", "own_last", "camera_plain", "call_junk", "screen_share", "window_share",
             "choosing", "window_change", "window_still", "window_encoders", "window_codecs", "window_bad_source", "window_auto", "sound_once", "others_stay_loud", "stream_sound", "stream_sound_whole", "stream_sound_large", "stream_sound_clocks"}
    def go(name):
        if name in skip:
            print(f"skip {name} ({skip[name]})", flush=True)
            return
        locked = WINDOWS and (name in heavy or name == "window_silent")
        if locked: heavy_room.acquire()
        try:
            with room:
                _run(name)
        finally:
            if locked: heavy_room.release()
    def _run(name):
        t = time.monotonic()
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), BINARY, top, "--one", name], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        if WINDOWS:
            try:
                out, _ = p.communicate(timeout=75 * SLOW)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
                out, _ = p.communicate()
                out += f"stopped after {int(75 * SLOW)}s\n"
        else:
            out, _ = p.communicate()
        good, why = out.rstrip().endswith("passed"), out + (f"stopped by signal {-p.returncode}\n" if p.returncode < 0 else "")
        folder = os.path.join(top, name)
        for log in sorted(x for x in os.listdir(folder) if x.endswith(".log")) if os.path.isdir(folder) else []:
            text = open(os.path.join(folder, log), errors="replace").read()
            if "Sanitizer" in text or "runtime error" in text:
                good, why = False, why + text[-6000:]
            if "tok-" in text or "secret_key" in text:
                good, why = False, why + "a secret in " + log
        name_said = " (left out: no speech on this computer to try with)" if "no speech on" in why else ""
        notes = re.findall(r"^note: (.*)$", why, re.M)
        if notes: name_said += " [" + "; ".join(notes) + "]"
        left = re.findall(r"^left out: (.*)$", why, re.M)
        if left: name_said += " (left out: " + "; ".join(left) + ")"
        print(("ok   " if good else "FAIL ") + f"{name} ({time.monotonic() - t:.1f}s)" + name_said + ("" if good else "\n" + why), flush=True)
        if good:
            passed.append(name)
            shutil.rmtree(folder)            # sound takes room; what failed is kept
    def run(names):
        ts = [threading.Thread(target=go, args=(n,)) for n in names]
        [t.start() for t in ts]
        [t.join() for t in ts]
    if WINDOWS and not explicit:
        # The audio and frame-rate checks get the machine to themselves; video encoders go after them,
        # and one video encoder check at a time.
        timing = [n for n in ("film_plays", "pause_seek_loop_volume", "sounds", "echo_removal", "voice_gate") if n in names]
        run(timing)
        run([n for n in names if n not in timing])
    elif not explicit:
        # Streams at full rate would starve the checks of sound, and each other: they come last, a few at a time.
        late = [["direct_many", "direct_thin"], ["direct_falls", "direct_watch", "direct_ends"], ["direct_sound"]]
        run([n for n in names if not any(n in group for group in late)])
        for group in late: run(group)
    else:
        run(names)
    ran = [n for n in names if n not in skip]
    print(f"{len(passed)} of {len(ran)} passed" + "".join(f"\nskip: {n} ({skip[n]})" for n in names if n in skip)
          + "".join(f"\nnot: {n}" for n in ran if n not in passed))
    sys.exit(len(passed) != len(ran))

if __name__ == "__main__":
    main()
