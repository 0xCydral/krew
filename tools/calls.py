#!/usr/bin/env python3
"""Runs a built Krew with its krew-av in calls, unseen and unheard, and checks what the others in the call
see and hear, and what Krew shows.

    tools/calls.py path/to/krew FOLDER [ONLY THESE RUNS]

Discord is tools/fake_discord.py, its voice servers are helpers/av/test/server.py. The microphone, the speakers, the camera and
the screen are made up: nothing of this computer's is touched. FOLDER keeps the pictures.
"""
import ctypes, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time, traceback, urllib.request, zlib

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "helpers", "av", "test"))
import check as av
from files import Web, make
from helper import Helper, tone
from overlan import OverlanFake, make_state
from overline import Net
from server import Server

WINDOWS = os.name == "nt"
if WINDOWS:
    import window
    from window import TestWindow

app, shots = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.makedirs(shots, exist_ok=True)
work = tempfile.TemporaryDirectory(prefix="krew-calls-")
helper = os.path.join(os.path.dirname(app), "krew-av.exe" if WINDOWS else "krew-av")
failed = []
ME, ANA = "1000001", "1000002"
HALL, ROOM, DM = "2000", "2004", "3001"
RED, BLUE = (255, 0, 0), (0, 0, 255)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pixels(path):
    """A picture Krew took: width, height, and what gives the colour of a place."""
    data = open(path, "rb").read()
    at, idat = 8, b""
    while at < len(data):
        n, kind = struct.unpack(">I4s", data[at:at + 8])
        part = data[at + 8:at + 8 + n]
        if kind == b"IHDR":
            w, h, _, colour = struct.unpack(">IIBB", part[:10])
        if kind == b"IDAT":
            idat += part
        at += 12 + n
    k = {2: 3, 6: 4}[colour]
    raw, rows, last = zlib.decompress(idat), [], bytes(w * k)
    for y in range(h):
        f, row = raw[y * (w * k + 1)], bytearray(raw[y * (w * k + 1) + 1:(y + 1) * (w * k + 1)])
        for i in range(w * k):
            a, b, c = row[i - k] if i >= k else 0, last[i], last[i - k] if i >= k else 0
            if f == 1: row[i] = (row[i] + a) & 255
            elif f == 2: row[i] = (row[i] + b) & 255
            elif f == 3: row[i] = (row[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                row[i] = (row[i] + min((abs(p - a), 0, a), (abs(p - b), 1, b), (abs(p - c), 2, c))[2]) & 255
        rows.append(bytes(row))
        last = rows[-1]
    return w, h, lambda x, y: tuple(rows[y][x * k:x * k + 3])


def share(path, colour, box=None):
    """How much of a picture, or of a part of it, has about this colour."""
    w, h, at = pixels(path)
    x0, y0, x1, y1 = box or (0, 0, w, h)
    spots = [at(x, y) for y in range(y0, y1, 6) for x in range(x0, x1, 6)]
    return sum(all(abs(a - b) < 60 for a, b in zip(s, colour)) for s in spots) / len(spots)


def changed(one, two, box):
    """How much of a part of two pictures differs."""
    w, h, first = pixels(one)
    _, _, second = pixels(two)
    x0, y0, x1, y1 = box
    spots = [(x, y) for y in range(y0, y1, 3) for x in range(x0, x1, 3)]
    return sum(any(abs(a - b) > 24 for a, b in zip(first(x, y), second(x, y))) for x, y in spots) / len(spots)


class Run:
    """One run of the program with servers of its own. `told` answers what it says to the gateway."""

    def __init__(self, name, play, told=None, media=None, ears=None, dave=1, extra_env=None):
        self.name, self.checks, self.play = name, [], play
        self.extra_env = extra_env or {}
        self.port, self.log = free_port(), os.path.join(work.name, f"{name}.log")
        self.home = os.path.join(work.name, name)
        self.window = TestWindow() if WINDOWS and name in ("screens", "zoom", "leave", "loudness", "share", "beside", "again", "small", "whole", "rested", "watch", "large") or WINDOWS and name.startswith("own") else None
        # As wide as the picture of Linux' made-up screen, so that all stands in the same place, and always moving.
        if WINDOWS and name.startswith("straight"): self.window = TestWindow(width=640, height=360, busy=True)
        if self.window and name == "rested": self.window.close(); self.window = TestWindow(animate=True)
        self.other = TestWindow(left=window.BLUE, right=window.RED, x=520) if WINDOWS and name == "share" else None
        os.makedirs(os.path.join(self.home, "config", "krew"), exist_ok=True)
        self.voice, self.web = Server(dave=dave), Web(media) if media else None
        self.heard = os.path.join(self.home, "heard.f32")
        open(self.heard, "wb").close()
        prefs = {"ears": {"input": "tone:440", "output": "raw:" + self.heard, "gate": 1, "clean": False, "echo": False, **(ears or {})}}
        if WINDOWS and name != "beside":
            prefs["notify"] = False
        if name in ("whole", "rested"):
            prefs["keep"] = False
        json.dump(prefs, open(os.path.join(self.home, "config", "krew", "prefs.json"), "w"))
        open(os.path.join(self.home, "play"), "w").write("\n".join(l.strip().replace("shot ", f"shot {os.path.join(shots, name)}-") for l in play.strip().split("\n")))
        self.told, self.over, self.others = told, threading.Event(), []
        self.discord = subprocess.Popen([sys.executable, os.path.join(here, "fake_discord.py"), str(self.port), self.log, "calls"])
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.1).close()
                break
            except OSError:
                time.sleep(0.05)
        self.lines = []
        threading.Thread(target=self.follow, daemon=True).start()

    def check(self, what, good, more=""):
        self.checks.append(("ok    " if good else "WRONG ") + f"{self.name}: {what}" + ("" if good else f"   {more}"))
        if not good:
            failed.append(what)

    def follow(self):
        f = open(self.log)
        rest = ""
        while not self.over.is_set():
            rest += f.read()
            *whole, rest = rest.split("\n")
            for l in map(json.loads, whole):
                self.lines.append(l)
                if self.told and "gateway" in l:
                    try:
                        self.told(self, l["gateway"], l["d"])
                    except Exception:
                        self.check("the answer to " + str(l), False, traceback.format_exc())
            time.sleep(0.02)

    def control(self, **order):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/control", json.dumps(order).encode())
        urllib.request.urlopen(req, timeout=3).read()

    def event(self, kind, **d): self.control(event=kind, d=d)

    def place(self, user, channel=ROOM, guild=HALL, **k):
        """Where someone is."""
        self.event("VOICE_STATE_UPDATE", guild_id=guild, channel_id=channel, user_id=user, session_id="s" + user, self_mute=False, self_deaf=False, mute=False, deaf=False, suppress=False, **k)

    def let_in(self, d):
        """What Discord answers to someone who goes somewhere, or changes there."""
        was, self.inside = getattr(self, "inside", None), d["channel_id"]
        self.event("VOICE_STATE_UPDATE", guild_id=d["guild_id"], channel_id=d["channel_id"], user_id=ME, session_id="s" + ME, self_mute=d["self_mute"], self_deaf=d["self_deaf"], self_video=d["self_video"], mute=False, deaf=False, suppress=False)
        # As Discord does, for each call that one comes to, another of the same server too.
        if self.inside and self.inside != was:
            where = {"guild_id": d["guild_id"]} if d["guild_id"] else {"guild_id": None, "channel_id": d["channel_id"]}
            self.event("VOICE_SERVER_UPDATE", **where, token="tok-" + ME, endpoint=self.voice.endpoint)

    def shown(self):
        """What the others' own screen is made of: on Windows it has to be named."""
        return f"w:{self.window.hwnd}" if self.window else ""

    def ana(self, room=HALL, channel=ROOM, group=None, kind="voice", id="c", own=False, who=None):
        """The other one, by way of a helper of their own."""
        h = who
        if not h:
            if not os.path.isdir(self.home):
                os.makedirs(self.home)
            folder = os.path.join(self.home, f"ana{len(self.others)}")
            os.makedirs(folder)
            h = Helper(helper, folder, name="ana", mic="tone:1000",
                       env=({"KREW_AV_TEST_WINDOW": str(self.window.hwnd)} if self.window else {"KREW_AV_TEST_STILL": "1"} if self.name == "again" else None))
            self.others.append(h)
        h.do("call", id=id, kind=kind, endpoint=self.voice.endpoint, server=room, channel=channel, user=ANA, session="s" + ANA, token="tok-" + ANA, group=group or channel, own=own)
        h.wait(on="call", id=id, state="up")
        return h

    def weigh(self, when):
        """Says how much memory the program and its helper take, each with its part of what they share."""
        if WINDOWS:
            self.checks.append(f"skip  {self.name}: memory {when} (Windows has no /proc; not measured)")
            return
        size = lambda pid: sum(int(l.split()[1]) for l in open(f"/proc/{pid}/smaps_rollup") if l.startswith("Pss:")) / 1024
        kids = open(f"/proc/{self.p.pid}/task/{self.p.pid}/children").read().split() or subprocess.run(["pgrep", "-P", str(self.p.pid)], capture_output=True, text=True).stdout.split()
        self.checks.append(f"      {self.name}: {when}: Krew {size(self.p.pid):.0f} MB, krew-av {sum(map(size, kids)):.0f} MB")

    def said(self, op): return [l["d"] for l in self.lines if l.get("gateway") == op]
    def rest(self, verb, end): return [l for l in self.lines if l.get("rest") == verb and l["path"].endswith(end)]
    def own_sound(self, last=None):
        """What Krew played."""
        import array
        a = array.array("f")
        data = open(self.heard, "rb").read()
        a.frombytes(data[:len(data) // 8 * 8])
        a = a[::2]
        return a[-last:] if last else a

    def go(self, during=None):
        run_dir = os.path.join(self.home, "run")
        if WINDOWS:
            config, cache, user = os.path.join(self.home, "config"), os.path.join(self.home, "cache"), os.path.join(self.home, "user")
            os.makedirs(run_dir, exist_ok=True)
            os.makedirs(config, exist_ok=True)
            os.makedirs(cache, exist_ok=True)
            os.makedirs(user, exist_ok=True)
            drop = {"KREW_TOKEN", "KREW_AV", "KREW_AV_TEST", "KREW_AV_LOG", "KREW_AV_TEST_WINDOW", "KREW_TEST_SERVER",
                    "DISPLAY", "WAYLAND_DISPLAY", "PULSE_SERVER", "PIPEWIRE_REMOTE", "KREW_AV_TEST_PORTAL", "KREW_AV_TEST_SINK"}
            env = {k: v for k, v in os.environ.items() if k.upper() not in drop}
            env.update(APPDATA=config, LOCALAPPDATA=cache, USERPROFILE=user, HOME=user, TEMP=run_dir, TMP=run_dir,
                       PROGRAMFILES=os.path.join(self.home, "no-browser"), **{"PROGRAMFILES(X86)": os.path.join(self.home, "no-browser")})
        else:
            os.makedirs(run_dir, mode=0o700, exist_ok=True)
            tools = os.path.join(self.home, "tools")
            os.makedirs(tools)
            for x in ("notify-send", "xdg-open", "zenity", "wl-paste", "secret-tool", "google-chrome-stable"):
                open(f"{tools}/{x}", "w").write(f"#!/bin/sh\necho {x} \"$@\" >> '{self.home}/called'\nexit 1\n")
                os.chmod(f"{tools}/{x}", 0o755)
            env = {k: v for k, v in os.environ.items() if k not in ("KREW_TOKEN", "DISPLAY", "WAYLAND_DISPLAY", "PULSE_SERVER", "PIPEWIRE_REMOTE")}
            env.update(PATH=f"{tools}:{env['PATH']}", XDG_RUNTIME_DIR=run_dir, DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent",
                       XDG_CONFIG_HOME=os.path.join(self.home, "config"), XDG_CACHE_HOME=os.path.join(self.home, "cache"))
        env.update(KREW_TEST_SERVER=f"127.0.0.1:{self.port}", KREW_TOKEN="test-token", KREW_AV=helper, KREW_AV_TEST="1", KREW_AV_LOG="1", TZ="Asia/Kolkata")
        env.update(self.extra_env)
        if self.window:
            env["KREW_AV_TEST_WINDOW"] = ",".join(str(w.hwnd) for w in (self.window, self.other) if w)
        out = open(os.path.join(shots, self.name + ".txt"), "w")
        # Without a script it has a window, on a desktop the run made for it.
        p = subprocess.Popen([app] + (["--play", os.path.join(self.home, "play")] if self.play else []), env=env, stdout=out, stderr=out)
        self.p = p
        try:
            if during:
                during(self)
            code = p.wait(60)
        except Exception:
            p.kill()
            code = traceback.format_exc()
            p.wait()
        self.check("ends well", code == 0, str(code) + open(os.path.join(shots, self.name + ".txt")).read()[-1500:])
        time.sleep(0.3)
        left = os.listdir(run_dir) if WINDOWS else [x for x in os.listdir(run_dir) if x.startswith("krew")]
        self.check("leaves nothing behind", not left, left)
        self.over.set()
        for h in self.others:
            h.close()
        self.discord.kill()
        self.discord.wait()
        for w in (self.window, self.other):
            if w:
                w.close()
        return self


def until(what, seconds=10):
    end = time.monotonic() + seconds
    while not what():
        if time.monotonic() > end:
            return False
        time.sleep(0.03)
    return True


# ---- the runs

def voice():
    """Into a voice channel with someone in it, heard, silent, with a camera, and out again."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        a = r.ana()
        up = until(lambda: r.voice.rooms.get(HALL) and ME in r.voice.rooms[HALL].conns, 8)
        r.check("goes to the voice server", up)
        try:
            av.hears(a, 440); good = True
        except Exception as e: good = e
        r.check("is heard", good is True, good)
        r.check("the call is closed from end to end", a.all(on="call", state="up")[-1]["secure"], a.all(on="call"))
        r.check("hears", tone(r.own_sound(24000), 1000)[0] > 0.9, tone(r.own_sound(24000), 1000))
        r.weigh("talking")
        a.do("camera", id="c", on=True, device="", w=640, h=360, fps=30)
        r.place(ANA, self_video=True)
        until(lambda: len([d for d in r.said(4) if d["self_mute"]]) > 0, 15)
        time.sleep(0.5)
        try:
            av.hears(a); good = True
        except Exception as e: good = e
        r.check("is silent when told to be", good is True, good)
        r.check("the camera is announced", until(lambda: any(d["self_video"] for d in r.said(4)), 12), r.said(4))
        a.wait(on="video", user=ME, **{"is": True})
        a.do("look", id="c", user=ME, on=True, w=320, h=320)
        try:
            a.wait(on="frame", key=f"call:c:{ME}"); av.sees(a, f"call:c:{ME}"); good = True
        except Exception as e: good = e
        r.check("the camera is seen by the other", good is True, good)
        r.weigh("both cameras on")
        r.check("leaves", until(lambda: r.said(4)[-1]["channel_id"] is None, 15) and until(lambda: ME not in r.voice.rooms[HALL].conns, 3))

    r = Run("voice", """
        wait 1200
        click 40 105
        wait 1200
        shot 1.png
        right 160 190
        wait 200
        pick Join the call
        wait 5500
        shot 2.png
        key ctrl+shift+m
        wait 3500
        shot 3.png
        click 128 704
        wait 3500
        shot 4.png
        click 320 662
        wait 700
        shot 5.png
    """, told).go(during)
    return r


def swap():
    """In a call, a click on another voice channel goes over to it, and stays there."""
    LOFT = "2005"
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.5)
        # It stands above the other, so that who comes and goes moves neither.
        r.event("CHANNEL_CREATE", id=LOFT, type=2, name="Loft", position=0, guild_id=HALL, parent_id=None, permission_overwrites=[])
        r.place(ANA, LOFT)
        a = r.ana(channel=LOFT)
        r.check("is in the first call", until(lambda: [d["channel_id"] for d in r.said(4)] == [ROOM] and ME in r.voice.rooms[HALL].conns, 12), r.said(4))
        until(lambda: len(r.said(4)) > 1, 10)
        time.sleep(3)
        r.check("goes over to the other and leaves neither", [d["channel_id"] for d in r.said(4)] == [ROOM, LOFT], [d["channel_id"] for d in r.said(4)])
        r.check("is at the voice server", until(lambda: ME in r.voice.rooms[HALL].conns, 3))
        g = good(lambda: av.hears(a, 440))
        r.check("and is heard there", g is True, g)

    return Run("swap", """
        wait 1200
        click 40 105
        wait 2300
        shot 1.png
        click 160 252
        wait 4000
        shot 2.png
        click 160 190
        wait 6500
        shot 3.png
    """, told).go(during)


def parts():
    """Krew is ended in the middle of a call: the others see it leave at once."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        r.check("is in the call", until(lambda: r.voice.rooms.get(HALL) and ME in r.voice.rooms[HALL].conns, 12))

    r = Run("parts", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 4000
    """, told).go(during)
    time.sleep(0.3)
    places = [json.loads(l)["d"]["channel_id"] for l in open(r.log) if '"gateway": 4' in l]
    r.check("says that it leaves before it ends", places[-1:] == [None], places)
    return r


def falls():
    """The helper ends twice before it says hello, and the call comes about all the same. Then it is killed in the middle of the call."""
    first = os.path.join(work.name, "falls-helper")
    open(first, "w").write(f"#!/bin/sh\necho x >> '{first}.starts'\n[ $(wc -l < '{first}.starts') -lt 3 ] && exit 1\nexec '{helper}' \"$@\"\n")
    os.chmod(first, 0o755)

    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        a = r.ana()
        here = lambda: r.voice.rooms.get(HALL) and ME in r.voice.rooms[HALL].conns
        r.check("is in the call after two starts that failed", until(here, 14), open(f"{first}.starts").read())
        r.check("is heard", good(lambda: av.hears(a, 440)) is True)
        r.check("was started three times", len(open(f"{first}.starts").read().split()) == 3)
        mine = subprocess.run(["pgrep", "-P", str(r.p.pid), "-f", helper], capture_output=True, text=True).stdout.split()
        r.check("runs once", len(mine) == 1, mine)
        for p in mine:
            os.kill(int(p), 9)
        r.check("leaves the call when it is killed", until(lambda: r.said(4)[-1]["channel_id"] is None, 5), r.said(4))

    return Run("falls", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 1500
        shot 1.png
        wait 9000
        shot 2.png
        wait 2500
        shot 3.png
    """, told, extra_env={"KREW_AV": first}).go(during)


def good(what):
    """True, or what went wrong."""
    try:
        what()
        return True
    except Exception as e:
        return e


def screens():
    """Someone's screen is watched, then one's own is shown to them."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op in (18, 20):
            key = d["stream_key"] if op == 20 else f"guild:{HALL}:{ROOM}:{ME}"
            r.event("STREAM_CREATE", stream_key=key, rtc_server_id="900" if op == 20 else "910", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=key, guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899, "910": 909})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        r.check("asks for the other's screen", until(lambda: r.said(20) == [{"stream_key": f"guild:{HALL}:{ROOM}:{ANA}"}], 15), r.said(20))
        r.check("and goes to it", until(lambda: ME in r.voice.rooms["900"].conns))
        r.check("lets go of it", until(lambda: r.said(19), 15) and until(lambda: ME not in r.voice.rooms["900"].conns, 3))
        r.check("shows its own", until(lambda: r.said(18) and "910" in r.voice.rooms and ME in r.voice.rooms["910"].conns, 15), r.said(18))
        r.ana("910", group="909", kind="stream", id="theirs", who=a)
        a.do("look", id="theirs", user=ME, on=True, w=640, h=640)
        def seen(): a.wait(on="frame", key=f"call:theirs:{ME}"); av.sees(a, f"call:theirs:{ME}")
        g = good(seen)
        r.check("which the other sees", g is True, g)
        r.check("ends it", until(lambda: len(r.said(19)) == 2, 15), r.said(19))
        # The voice server puts the user out of the call.
        a.mark()
        r.voice.kick(HALL, ME, 4014)
        r.event("VOICE_STATE_UPDATE", guild_id=HALL, channel_id=None, user_id=ME, session_id="s" + ME, self_mute=False, self_deaf=False, mute=False, deaf=False, suppress=False)

    return Run("screens", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        shot 1.png
        pick Watch
        wait 2500
        shot 2.png
        move 650 150
        wait 200
        click UNWATCH
        wait 1200
        click 212 704
        wait 2500
        key right
        wait 300
        key enter
        wait 5000
        shot 3.png
        click 212 704
        wait 1500
        click STOP
        wait 2500
        shot 4.png
    """.replace("STOP", STOP).replace("UNWATCH", UNWATCH), told).go(during)


MORE = 'right 160 221\n        wait 400\n        shot 6.png\n        key esc\n        wait 200\n        click 212 704\n        wait 900\n        shot 7.png\n        key esc\n        wait 300'


def straight(look=0):
    """Someone's screen comes straight from them over a made-up Overlan: who they are is asked once, and when the way is cut it goes on by Discord."""
    name = "straight" if not look else f"straight-{look}"
    mine, hers = "127.%d.%d.1" % (20 + os.getpid() % 200, 40 + look), "127.%d.%d.2" % (20 + os.getpid() % 200, 40 + look)
    net = Net([hers, mine], mine.rsplit(".", 1)[0] + ".")
    net.rate[0], net.rtt = 20e6, 0.08
    member = lambda n, called, at: [{"id": n, "name": called, "address": at, "online": True, "path": "direct", "rtt": 81, "loss": 0}]
    here = OverlanFake(state=make_state((1, "Me", mine), member(2, "AkiraRub", net.address(1, 0))))
    there = OverlanFake(state=make_state((2, "AkiraRub", hers), member(1, "Me", net.address(0, 1))))
    env = lambda fake: {"KREW_AV_TEST_OVERLAN": fake.path, "KREW_AV_TEST_OVERLAN_EVERY_MS": "100"}

    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        folder = os.path.join(r.home, "ana")
        os.makedirs(folder)
        a = Helper(helper, folder, name="ana", mic="quiet:", env={**env(there), **({"KREW_AV_TEST_WINDOW": str(r.window.hwnd)} if r.window else {})})
        r.others.append(a)
        r.ana(who=a)
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=640, h=360, fps=30, sound=False)
        by_discord = lambda: r.voice.conn("900", ANA).stats.get(r.voice.conn("900", ANA).ssrc + 1, {"got": 0})["got"]
        served = lambda: any(v["on"] for e in a.all(since=0, on="direct")[-1:] for v in e["viewers"])
        r.check("goes to the stream", until(lambda: ME in r.voice.rooms["900"].conns, 15))
        r.check("shows Discord's while the question stands", until(lambda: by_discord() > 20, 8) and not served(), by_discord())
        r.check("comes straight after the answer", until(served, 15))
        def rests():
            n = by_discord()
            time.sleep(1)
            return by_discord() - n <= 2
        r.check("and no longer by Discord", until(rests, 12))
        shot = lambda n: os.path.exists(os.path.join(shots, f"{name}-{n}.png"))
        until(lambda: shot(4), 15)
        n = by_discord()
        net.cut(True)
        r.check("goes on by Discord when the way is cut", until(lambda: by_discord() > n + 20, 5), by_discord() - n)
        until(lambda: r.p.poll() is not None, 30)
        kept = json.load(open(os.path.join(r.home, "config", "krew", "prefs.json")))["ears"].get("friends")
        r.check("and remembers who it is", kept == [{"member": 2, "user": ANA, "ok": True}], kept)
        # What one sends when it does not work: it has to be there, and to have nobody's name or address in it.
        log = open(os.path.join(shots, f"{name}.txt"), encoding="utf-8", errors="replace").read()
        r.check("the log says when it came directly, and no name and no address", "the pictures come directly now" in log and not any(x in log for x in ("AkiraRub", "127.", "tok-")), log[-600:])

    for n in range(1, 6):
        if os.path.exists(os.path.join(shots, f"{name}-{n}.png")):
            os.remove(os.path.join(shots, f"{name}-{n}.png"))
    r = Run(name, """
        wait 1200
        click GUILD
        wait 1200
        right CALL
        wait 200
        pick Join the call
        wait 2500
        pick Watch
        wait 3500
        shot 1.png
        click YES
        wait 7000
        shot 2.png
        MORE
        move OVER
        wait 300
        shot 3.png
        move 330 90
        wait 400
        shot 4.png
        wait 3500
        shot 5.png
    """.replace("MORE", "key esc" if look else MORE).replace("GUILD", "36 140" if look else "40 105").replace("CALL", "160 228" if look else "160 190").replace("YES", "610 266" if look else "542 250").replace("OVER", "620 150" if look else "650 150"), told, extra_env=env(here))
    if look:
        path = os.path.join(r.home, "config", "krew", "prefs.json")
        prefs = json.load(open(path))
        json.dump({**prefs, "look": look}, open(path, "w"))
    try: return r.go(during)
    finally:
        net.close(); here.close(); there.close()


def share_screen():
    """One's own screen: nothing is told before one goes live, then the others see what was chosen, then something else, then nothing."""
    # The pictures tell how far it is, so none may be left from before.
    for n in range(1, 6):
        if os.path.exists(os.path.join(shots, f"share-{n}.png")):
            os.remove(os.path.join(shots, f"share-{n}.png"))

    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 18:
            r.event("STREAM_CREATE", stream_key=f"guild:{HALL}:{ROOM}:{ME}", rtc_server_id="910", rtc_channel_id=ROOM, region="here", viewer_ids=[], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=f"guild:{HALL}:{ROOM}:{ME}", guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"910": 909})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        a = r.ana()
        picture = lambda n: os.path.exists(os.path.join(shots, f"share-{n}.png"))
        r.check("opens the panel", until(lambda: picture(1), 15))
        r.check("and tells nobody yet", not r.said(18), r.said(18))
        r.check("asks for a stream once it goes live", until(lambda: len(r.said(18)) == 1, 10), r.said(18))
        r.check("and fills it", until(lambda: "910" in r.voice.rooms and ME in r.voice.rooms["910"].conns, 10))
        r.ana("910", group="909", kind="stream", id="theirs", who=a)
        a.do("look", id="theirs", user=ME, on=True, w=640, h=640)
        # Discord says who watches, without naming the server again.
        r.event("STREAM_UPDATE", stream_key=f"guild:{HALL}:{ROOM}:{ME}", region="here", viewer_ids=[ANA], paused=False)
        def seen(**k): a.wait(on="frame", key=f"call:theirs:{ME}"); av.sees(a, f"call:theirs:{ME}", **k)
        g = good(seen)
        r.check("the others see what was chosen", g is True, g)
        if WINDOWS:
            until(lambda: picture(3), 15)
            changed = lambda: good(lambda: seen(red=(.9, .9), blue=(.1, .9)))
            r.check("and then the other window", until(lambda: changed() is True), changed())
            r.check("in the same stream", len(r.said(18)) == 1 and not r.said(19), (r.said(18), r.said(19)))
        r.check("ends it", until(lambda: len(r.said(19)) == 1, 15), r.said(19))

    # On Windows the first of two windows is chosen, and the other while it is live; on Linux the desktop asks for itself.
    change = """
        click 212 704
        wait 1800
        shot 2.png
        key right
        wait 300
        key enter
        wait 2200
        shot 3.png
        wait 3500
    """ if WINDOWS else ""
    return Run("share", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        click 212 704
        wait 2500
        shot 1.png
        wait 800
        key right
        wait 300
        key enter
        wait 6000
    """ + change + """
        click 212 704
        wait 1500
        shot 4.png
        click STOP
        wait 1200
        shot 5.png
    """.replace("STOP", STOP), told).go(during)


# Where the panel for the user's own screen has its button to stop: it is smaller where the desktop asks by itself.
STOP = "1049 158" if WINDOWS else "929 300"
# A watched screen has its buttons at its upper right; the window that is shown here on Windows is less wide than the picture elsewhere.
UNWATCH, LOUDER = ("779 79", "703 79") if WINDOWS else ("828 79", "752 79")

# What leaves someone's screen, beside the buttons under the call.
BESIDE = "839 409"


def zoom():
    """Someone's screen is looked at closer: by the wheel, pulled along, fitted again, alone on the stage and over the window."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)

        def wish():
            """How many pixels the program's helper wants of the shared screen."""
            c = r.voice.rooms["900"].conns.get(ME) if "900" in r.voice.rooms else None
            return max((c.wants.get("pixelCounts") or {"": 0}).values(), default=0) if c else 0
        all_there, few = 1280 * 720, 480 * 270
        r.check("asks for a small picture first", until(lambda: 0 < wish() <= few, 15), wish())
        r.check("asks for all there is once it is near", until(lambda: wish() >= all_there * 0.95, 10), wish())
        r.check("and for few again when it is fitted", until(lambda: 0 < wish() <= few, 10), wish())
        r.check("for more when it has the window", until(lambda: wish() >= all_there * 0.8, 10), wish())
        r.weigh("a screen over the whole window")

    r = Run("zoom", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        pick Watch
        wait 2500
        shot 1.png
        wheel 560 170 -150
        wheel 560 170 -150
        wheel 560 170 -150
        wheel 560 170 -150
        wheel 560 170 -150
        shape move
        wait 1000
        shot 2.png
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        down 770 190
        move 500 190
        up 500 190
        wait 300
        shot 3.png
        key ctrl+0
        wait 1500
        shot 4.png
        click 660 170
        wait 900
        shot 5.png
        click 660 300
        click 660 300
        wait 1500
        shot 6.png
        key esc
        wait 500
        shot 7.png
        key esc
        wait 700
        shot 8.png
    """, told).go(during)
    see = lambda n, colour, box: share(os.path.join(shots, f"zoom-{n}.png"), colour, box)
    tile = (530, 84, 792, 228) if WINDOWS else (486, 84, 841, 228)
    r.check("the whole screen is there at first", see(1, RED, tile) > 0.3 and see(1, BLUE, tile) > 0.3, (see(1, RED, tile), see(1, BLUE, tile)))
    r.check("the wheel goes to what is under the mouse", see(2, RED, tile) > 0.75 and see(2, BLUE, tile) < 0.05, (see(2, RED, tile), see(2, BLUE, tile)))
    r.check("it can be pulled to the other side", see(3, BLUE, tile) > 0.75 and see(3, RED, tile) < 0.05, (see(3, RED, tile), see(3, BLUE, tile)))
    r.check("and is whole again when it is fitted", see(4, RED, tile) > 0.3 and see(4, BLUE, tile) > 0.3, (see(4, RED, tile), see(4, BLUE, tile)))
    r.check("a click gives it the stage", see(5, RED, (480, 250, 600, 500)) > 0.8, see(5, RED, (480, 250, 600, 500)))
    r.check("two give it the window", see(6, RED, (120, 200, 500, 600)) > 0.8, see(6, RED, (120, 200, 500, 600)))
    r.check("Escape goes back to the stage", see(7, RED, (10, 200, 60, 600)) < 0.2 and see(7, RED, (480, 250, 600, 500)) > 0.8, see(7, RED, (480, 250, 600, 500)))
    r.check("and once more to the messages", see(8, RED, tile) > 0.3 and see(8, BLUE, (700, 400, 1000, 700)) < 0.05, (see(8, RED, tile), see(8, BLUE, (700, 400, 1000, 700))))
    return r


def leave():
    """Someone's screen is left by each of the ways there are, and the call goes on every time."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)
            r.event("STREAM_UPDATE", stream_key=d["stream_key"], region="here", viewer_ids=[ME], paused=False)

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        watching = lambda: ME in r.voice.rooms["900"].conns
        for n, way in enumerate(("beside the buttons of the call", "over the whole window", "in the person's menu", "small in the corner"), 1):
            r.check(f"watches ({n})", until(lambda: len(r.said(20)) == n and watching(), 15) and len(r.said(19)) == n - 1, (r.said(20), r.said(19)))
            r.check(f"stops {way}", until(lambda: len(r.said(19)) == n and not watching(), 15), r.said(19))
            r.check(f"and is still in the call ({n})", ME in r.voice.rooms[HALL].conns and len(r.said(4)) == 1, r.said(4))

    r = Run("leave", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        pick Watch
        wait 2500
        shot 1.png
        click BESIDE
        wait 1500
        shot 2.png
        pick Watch
        wait 2500
        click 660 170
        wait 900
        click 660 300
        click 660 300
        wait 1000
        shot 3.png
        click 1074 34
        wait 1500
        shot 4.png
        right 160 210
        wait 500
        pick Watch their screen
        wait 2500
        right 160 210
        wait 500
        shot 5.png
        pick Stop watching
        wait 1500
        pick Watch
        wait 4500
        click 143 85
        wait 2500
        shot 6.png
        click 927 CORNER
        wait 1500
        shot 7.png
    """.replace("BESIDE", BESIDE).replace("CORNER", "278" if WINDOWS else "233"), told).go(during)
    # Each way is seen to work before the next one is tried.
    see = lambda n, box: share(os.path.join(shots, f"leave-{n}.png"), RED, box)
    tile, small = (486, 84, 841, 282), (713, 82, 948, 230)
    r.check("the screen is there, and is gone at once each time", see(1, tile) > 0.25 and see(2, tile) < 0.05 and see(4, tile) < 0.05, (see(1, tile), see(2, tile), see(4, tile)))
    r.check("also the small one", see(6, small) > 0.25 and see(7, small) < 0.05, (see(6, small), see(7, small)))
    return r


def again():
    """A stream in which nothing moves is left and watched again, many times: its picture is there every time."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899})
        r.voice.pauses, r.voice.deaf_keys = True, 1   # nobody watches: nothing is sent; and the first key picture is lost
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        r.check("left every time", until(lambda: len(r.said(19)) >= TIMES, 90), len(r.said(19)))

    TIMES = 15
    rounds = "".join(f"""
        pick Watch
        wait 1700
        shot {n}.png
        click BESIDE
        wait {(300, 700, 1200)[n % 3]}""" for n in range(1, TIMES + 1))
    r = Run("again", ("""
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500""" + rounds + """
        wait 800""").replace("BESIDE", BESIDE), told).go(during)
    seen = {n: share(os.path.join(shots, f"again-{n}.png"), RED, (486, 84, 841, 282)) for n in range(1, TIMES + 1)}
    r.check("the picture is there within 1.7 s each time", min(seen.values()) > 0.25, {n: round(v, 2) for n, v in seen.items() if v <= 0.25})
    return r


def beside():
    """The messages of a call stand beside a large stream, are closed and opened, and the stream is seen all the way."""
    steps = 9

    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    picture = lambda n: os.path.join(shots, f"beside-{n}.png")
    for n in ["wide", "shut", "pass", "open", "all"] + [f"a{i}" for i in range(steps)] + [f"b{i}" for i in range(steps)]:
        if os.path.exists(picture(n)):
            os.remove(picture(n))

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        until(lambda: os.path.exists(picture("shut")), 40)
        r.control(say="over here", **{"in": ROOM})
        until(lambda: os.path.exists(picture("pass")), 15)
        r.check("what passes is not taken for read", not r.rest("POST", f"/channels/{ROOM}/messages/ack") and not [l for l in r.lines if l.get("rest") == "POST" and f"/{ROOM}/messages/" in l["path"] and l["path"].endswith("/ack")])
        until(lambda: os.path.exists(picture("open")), 15)
        r.check("but once the messages are open it is", until(lambda: [l for l in r.lines if l.get("rest") == "POST" and f"/{ROOM}/messages/" in l["path"] and l["path"].endswith("/ack")], 5))
        until(lambda: os.path.exists(picture("all")), 15)
        r.check("the stream was asked for once and never let go of", len(r.said(20)) == 1 and not r.said(19), (r.said(20), r.said(19)))
        r.check("and the call goes on", ME in r.voice.rooms[HALL].conns and ME in r.voice.rooms["900"].conns)

    shoot = lambda k: "\n".join(f"wait 26\nshot {k}{i}.png" for i in range(steps))
    r = Run("beside", f"""
        window 1500 900
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 5500
        pick Watch
        wait 3500
        slow 10
        pick Watch
        {shoot("a")}
        slow 1
        wait 900
        shot wide.png
        slow 10
        key ctrl+j
        {shoot("b")}
        slow 1
        wait 900
        shot shut.png
        wait 1500
        shot pass.png
        pick What passes
        wait 1200
        shot open.png
        pick Back to everyone
        wait 1200
        shot all.png
        wait 1200
    """, told).go(during)
    red = lambda n: share(picture(n), RED, (352, 64, 1490, 800))
    on = [round(red(f"{k}{i}"), 3) for k in "ab" for i in range(steps)]
    r.check("the stream is seen in every step of both ways", min(on) > 0.05, on)
    r.check("it is larger with the messages closed than beside them", red("shut") > red("open") * 1.15 and red("wide") > 0.1, (red("wide"), red("shut"), red("open")))
    print(f"      beside: share of the page that is the stream, step by step: {on}")
    return r


def loudness():
    """The sound of a watched screen is set with the speaker on it, and the voice beside it stays as it was."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        # She shows it for as long as somebody looks.
        until(lambda: r.p.poll() is not None, 40)

    r = Run("loudness", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        pick Watch
        wait 3500
        move 650 150
        wait 200
        click LOUDER
        wait 500
        shot 1.png
        pick Their screen
        key home
        key right
        key right
        key right
        key right
        key right
        wait 500
        key esc
        right 160 210
        wait 500
        pick Their voice
        key end
        key left
        key left
        wait 300
        shot 2.png
        pick Mute for me
        wait 300
        shot 3.png
        key esc
        wait 300
        key alt+up
        wait 1500
        shot 4.png
    """.replace("LOUDER", LOUDER), told).go(during)
    kept = json.load(open(os.path.join(r.home, "config", "krew", "prefs.json")))["ears"]
    r.check("the screen has a loudness of its own, and so has the voice", kept.get("shown") == {ANA: 25} and kept.get("loud") == {ANA: 190}, (kept.get("shown"), kept.get("loud")))
    r.check("who is silenced here stays so", kept.get("hushed") == [ANA], kept.get("hushed"))
    small = (903, 70, 1222, 248)
    see = lambda colour: share(os.path.join(shots, "loudness-4.png"), colour, small)
    r.check("beside other messages the screen stands small in the corner", see(RED) > 0.15 and see(BLUE) > 0.15, (see(RED), see(BLUE)))
    return r


def board():
    """Someone plays a sound in the call: it is heard, who and what is seen, and muted it is silent but still shown."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        r.ana()
        r.check("goes to the voice server", until(lambda: r.voice.rooms.get(HALL) and ME in r.voice.rooms[HALL].conns, 8))
        # The other one's own tone goes on all the time, and is louder: a quarter of a second is looked at by itself.
        played = lambda since=0: max([tone(a[i:i + 12000], 880)[0] for a in [r.own_sound()[since:]] for i in range(0, len(a) - 11999, 12000)] or [0])
        r.check("hears the sound someone plays", until(lambda: played() > 0.03, 14), played())
        time.sleep(1)
        after = len(r.own_sound())
        r.check("the sound ends", until(lambda: len(r.own_sound()) > after + 48000, 4) and played(after) < 0.003, played(after))
        r.check("the call still goes on", ME in r.voice.rooms[HALL].conns)
        time.sleep(10)
        r.check("a sound from someone muted here is not heard", len(r.own_sound()) > after + 7 * 48000 and played(after) < 0.003, (len(r.own_sound()) - after, played(after)))

    r = Run("board", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 4500
        shot 1.png
        do played 701
        wait 350
        shot 2.png
        move 296 704
        wait 500
        shot 3.png
        move 600 400
        wait 4300
        shot 4.png
        right 800 150
        wait 400
        shot 5.png
        pick Mute their sounds
        wait 300
        shot 6.png
        key esc
        wait 300
        do played 701
        wait 500
        shot 7.png
        wait 2500
    """, told).go(during)
    shot = lambda n: os.path.join(shots, f"board-{n}.png")
    tile, panel, line = (665, 78, 770, 112), (110, 656, 250, 682), (95, 208, 280, 230)
    tip, menu = (170, 570, 350, 632), (960, 370, 1040, 425)
    seen = (changed(shot(1), shot(2), tile), changed(shot(1), shot(2), panel), changed(shot(1), shot(2), line))
    r.check("who played what is seen on their place, beside their name and in the panel", seen[0] > 0.03 and seen[1] > 0.02 and seen[2] > 0.01, seen)
    r.check("the last three are told on the button", changed(shot(2), shot(3), tip) > 0.02, changed(shot(2), shot(3), tip))
    gone = (changed(shot(1), shot(4), tile), changed(shot(1), shot(4), panel))
    r.check("after four seconds it is gone again", gone[0] < 0.01 and gone[1] < 0.01, gone)
    r.check("their menu has it, and ticks it", changed(shot(5), shot(6), menu) > 0.01, changed(shot(5), shot(6), menu))
    dim = (changed(shot(4), shot(7), tile), changed(shot(4), shot(7), panel), changed(shot(4), shot(7), line))
    r.check("a muted sound is still seen, paler", dim[0] > 0.02 and dim[1] > 0.01 and dim[2] > 0.01, dim)
    kept = json.load(open(os.path.join(r.home, "config", "krew", "prefs.json")))["ears"]
    r.check("muting their sounds is kept", kept.get("boardless") == [ANA], kept.get("boardless"))
    return r


def small():
    """The small picture of a call stays where it is put, and is as large as it is pulled."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        r.check("watches", until(lambda: ME in r.voice.rooms["900"].conns, 15))
        # They go on sharing until everything was seen.
        until(lambda: os.path.exists(os.path.join(shots, "small-4.png")), 40)

    if os.path.exists(os.path.join(shots, "small-4.png")):
        os.remove(os.path.join(shots, "small-4.png"))
    r = Run("small", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 2500
        pick Watch
        wait 2500
        click 142 86
        wait 2500
        shot 1.png
        down 830 110
        wait 100
        move 740 250
        wait 100
        move 630 410
        wait 100
        up 630 410
        wait 700
        shot 2.png
        down 515 383
        wait 100
        move 460 350
        wait 100
        move 395 303
        wait 100
        up 395 303
        wait 1500
        shot 3.png
        click 145 120
        wait 1500
        shot 4.png
    """, told).go(during)
    see = lambda n, box: min(share(os.path.join(shots, f"small-{n}.png"), c, box) for c in (RED, BLUE))
    first, put, large = (712, 80, 948, 212), (512, 380, 748, 512), (393, 313, 748, 512)
    r.check("it begins in the corner", see(1, first) > 0.3 and see(1, put) < 0.02, (see(1, first), see(1, put)))
    r.check("it stays where it was dropped", see(2, put) > 0.3 and see(2, first) < 0.02, (see(2, put), see(2, first)))
    r.check("it is as large as it was pulled", see(3, large) > 0.3, see(3, large))
    r.check("and stands there beside other messages too", see(4, large) > 0.3, see(4, large))
    kept = json.load(open(os.path.join(r.home, "config", "krew", "prefs.json")))
    r.check("place and size are kept", kept.get("corner_w", 0) > 340 and "corner_x" in kept, (kept.get("corner_w"), kept.get("corner_x"), kept.get("corner_y")))
    return r


def reads():
    """The chat of a voice channel is read and written without joining its call, by its bubble and by the menu."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    r = Run("reads", """
        wait 1200
        click 40 105
        wait 1500
        shot 0.png
        move 200 188
        wait 500
        shot 1.png
        click 323 188
        wait 1500
        shot 2.png
        type read without joining
        key enter
        wait 1200
        shot 3.png
        click 142 86
        wait 900
        right 160 190
        wait 400
        shot 4.png
        pick Open chat
        wait 900
        type and by the menu
        key enter
        wait 1200
        shot 5.png
    """, told).go()
    shot = lambda n: os.path.join(shots, f"reads-{n}.png")
    knob, head = (308, 173, 338, 203), (360, 20, 700, 60)
    r.check("the bubble comes when the mouse is on the channel", changed(shot(0), shot(1), knob) > 0.03, changed(shot(0), shot(1), knob))
    r.check("a click opens its chat", changed(shot(1), shot(2), head) > 0.02, changed(shot(1), shot(2), head))
    texts = [l["body"]["content"] for l in r.rest("POST", f"/channels/{ROOM}/messages")]
    r.check("one writes there, both ways", texts == ["read without joining", "and by the menu"], texts)
    r.check("nobody joined", not [d for d in r.said(4) if d.get("channel_id")], r.said(4))
    return r


def ring():
    """Someone calls; the call is taken from its card."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def during(r):
        until(lambda: r.said(2))
        time.sleep(1.2)
        a = r.ana(DM, DM)
        r.event("CALL_CREATE", channel_id=DM, message_id="1", region="here", ringing=[ME], voice_states=[{"channel_id": DM, "user_id": ANA, "session_id": "s" + ANA, "self_mute": False, "self_deaf": False}])
        time.sleep(1.5)
        r.check("rings", max(map(abs, r.own_sound() or [0])) > 0.01)
        r.check("takes it", until(lambda: r.said(4), 8) and r.said(4)[0]["guild_id"] is None and r.said(4)[0]["channel_id"] == DM, r.said(4))
        g = good(lambda: av.hears(a, 440))
        r.check("is heard", g is True, g)
        r.check("asks about calls in direct chats", {"channel_id": DM} in r.said(13), r.said(13))
        r.check("rings nobody itself", not r.rest("POST", "/call/ring"))
        # The other goes, and the call with them.
        a.do("hang", id="c")
        r.event("VOICE_STATE_UPDATE", guild_id=None, channel_id=None, user_id=ANA, session_id="s" + ANA, self_mute=False, self_deaf=False, mute=False, deaf=False, suppress=False)

    return Run("ring", """
        wait 3500
        shot 1.png
        click 794 132
        wait 2600
        shot 2.png
        wait 2500
        shot 3.png
    """, told).go(during)


def media():
    """A voice message and a film play in the window; one's own voice message is recorded and sent."""
    def during(r):
        until(lambda: r.said(2))
        time.sleep(1.6)
        url = r.web.url
        r.control(say="", **{"with": {"flags": 8192, "attachments": [{"id": "81", "filename": "voice-message.ogg", "size": 9000, "url": url + "tone.ogg", "proxy_url": url + "tone.ogg", "content_type": "audio/ogg", "duration_secs": 4.0, "waveform": "AAoYKDxVbo2tyuDw"}]}})
        r.control(say="look", **{"with": {"attachments": [{"id": "82", "filename": "film.mp4", "size": 9000, "url": url + "film.mp4", "proxy_url": url + "film.mp4", "content_type": "video/mp4", "width": 320, "height": 180}]}})
        time.sleep(0.5)
        until(lambda: len(r.web.asked) > 0, 8)
        r.check("plays a voice message", until(lambda: tone(r.own_sound(24000), 440)[0] > 0.9, 12), r.web.asked)
        r.check("sends one's own", until(lambda: r.rest("POST", f"/channels/2001/messages"), 25))
        b = (r.rest("POST", "/channels/2001/messages") or [{"body": ""}])[0]["body"]
        r.check("with its length and its look", '"flags":8192' in b and '"waveform":"' in b and '"duration_secs":' in b and "OggS" in b, b[:600])

    return Run("media", """
        wait 1200
        click 40 105
        wait 2000
        shot 1.png
        click 448 470
        wait 1500
        shot 2.png
        click 583 620
        wait 1800
        shot 3.png
        key space
        wait 300
        shot 4.png
        key esc
        wait 300
        click 812 743
        wait 1800
        shot 5.png
        click 927 743
        wait 1200
        shot 6.png
    """, media=av.MEDIA).go(during)


def send_key(vk, up=False):
    """Presses or lets go of one key for the whole desktop, by SendInput: only the key given."""
    ULONG_PTR = ctypes.c_size_t
    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("dwExtraInfo", ULONG_PTR)]
    class INPUT(ctypes.Structure):
        class _I(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _I)]
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = ctypes.c_uint
    item = INPUT(type=1)
    item.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=2 if up else 0, time=0, dwExtraInfo=0)
    if user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT)) != 1:
        raise OSError(ctypes.get_last_error(), "SendInput")


def push():
    """Push to talk: F24, and only F24, is asked of the system while the call needs it; the made-up microphone opens on the key and closes after the tail."""
    F24 = 0x87
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        a = r.ana()
        up = until(lambda: r.voice.rooms.get(HALL) and ME in r.voice.rooms[HALL].conns, 8)
        r.check("goes to the voice server", up)
        # With the key up nothing of the made-up microphone is sent.
        g = good(lambda: av.hears(a, 440, seconds=0.5, tries=1))
        r.check("is silent while the talk key is up", g is not True, g)
        time.sleep(1.2)
        mark = os.path.getsize(r.heard)
        held = False
        try:
            send_key(F24)
            held = True
            heard = until(lambda: good(lambda: av.hears(a, 440, seconds=0.4, tries=1)) is True, 4)
            r.check("is heard while the talk key is held", heard, good(lambda: av.hears(a, 440, seconds=0.4, tries=1)))
            time.sleep(0.15)
            send_key(F24, up=True)
            held = False
            # The tail keeps the microphone open for a moment after letting go.
            time.sleep(0.04)
            tail = good(lambda: av.hears(a, 440, seconds=0.10, tries=1))
            r.check("stays open for the tail after letting go", tail is True, tail)
            quiet = until(lambda: good(lambda: av.hears(a, 440, seconds=0.35, tries=1)) is not True, 3)
            r.check("is silent again once the tail is over", quiet)
        finally:
            if held:
                send_key(F24, up=True)
        # No chime for the start or the end of talking: all Krew played since the mark is Ana's 1000 tone.
        after = r.own_sound()[mark // 8:]
        pure, loud = tone(after, 1000)
        r.check("no sound is played for talking or its end", len(after) > 24000 and pure > 0.93, (len(after), pure, loud))
        # Only F24 was ever asked for, and only the talk key was watched.
        try:
            lines = open(r.extra_env["KREW_TEST_UI"]).read().split("\n")
        except OSError:
            lines = []
        asked = sorted({int(l.split()[1]) for l in lines if l.startswith("asked ")})
        r.check("only F24 is ever asked for", asked == [F24], asked)
        watch = [l for l in lines if l.startswith("watch ") and l.split()[1:] != ["0", "0", "0"]]
        r.check("only the talk key is watched, with no mute or deafen key", watch and all(l.split()[1:] == [str(F24), "0", "0"] for l in watch), watch)
        r.check("the key is not asked for before the call", all(l.split()[1:] == ["0", "0", "0"] for l in lines[:lines.index(watch[0])] if l.startswith("watch ")) if watch else False, lines[:6])
    log_path = os.path.join(work.name, "push-ui.txt")
    r = Run("push", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 4500
        shot 1.png
    """, told, ears={"push": True, "push_key": F24, "mute_key": 0, "deaf_key": 0, "push_tail": 200},
        extra_env={"KREW_TEST_UI": log_path})
    # The test door writes the asked keys to the log named above, outside the home that is removed.
    r.ui_file = log_path
    return r.go(during)


def trial():
    """The microphone is tried in the middle of a call, the voice is treated another way, and another microphone is taken."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)

    def good(what):
        try:
            what()
            return True
        except Exception as e:
            return e

    def during(r):
        until(lambda: r.said(2))
        time.sleep(0.7)
        r.place(ANA)
        a = r.ana()
        g = good(lambda: av.hears(a, 440))
        r.check("is heard", g is True, g)
        a.mark()
        r.check("the call does not hear the try", until(lambda: a.all(on="talk", user=ME, **{"is": False}), 12))
        g = good(lambda: av.hears(a, seconds=0.5))
        r.check("nothing of it", g is True, g)
        back = lambda: tone(r.own_sound(24000), 440)[0]
        r.check("it is played back", until(lambda: back() > 0.3, 10), back())
        r.check("not to the call", not a.all(on="talk", user=ME, **{"is": True}), a.all(on="talk"))
        r.check("the call hears one again afterwards", until(lambda: a.all(on="talk", user=ME, **{"is": True}), 10))
        g = good(lambda: av.hears(a, 440, seconds=0.5))
        r.check("as before", g is True, g)
        ears = lambda: json.load(open(f"{r.home}/config/krew/prefs.json"))["ears"]
        r.check("another way to treat the voice is kept", until(lambda: ears().get("treated") == "bare", 8), ears())
        a.mark()
        r.check("another microphone is taken at once", until(lambda: a.all(on="talk", user=ME, **{"is": False}), 12))
        r.check("and kept", until(lambda: ears()["input"] == "", 3), ears())

    return Run("trial", """
        wait 1200
        click 40 105
        wait 1200
        right 160 190
        wait 200
        pick Join the call
        wait 4500
        key ctrl+,
        wait 300
        pick Voice and video
        wait 500
        shot 1.png
        pick Try it
        wait 2500
        shot 2.png
        pick Try it
        wait 1200
        shot 3.png
        wait 5000
        shot 4.png
        pick Studio
        wait 400
        shot 5.png
        key esc
        wait 500
        click 254 763
        wait 400
        shot 6.png
        pick As the system
        wait 2500
    """, told).go(during)


def rested():
    """The window lies behind a game: the stream in it is not fetched any more, its last picture is there at once afterwards, and it goes on."""
    return whole("rested")


def whole(name="whole"):
    """A shared screen over the window takes the whole screen of a made-up desktop, tells who speaks, and gives it back."""
    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=ROOM, region="here", viewer_ids=[ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + ME, endpoint=r.voice.endpoint)

    def during(r, begin):
        r.voice.groups.update({"900": 899})
        until(lambda: r.said(2))
        time.sleep(0.7)
        begin()
        r.place(ANA, self_stream=True)
        a = r.ana()
        r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
        a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        time.sleep(1.5)
        click(862, 118)
        until(lambda: ME in r.voice.rooms["900"].conns)
        time.sleep(3)
        if name == "rested":
            behind(r)
            return end()
        # A click gives it the stage, two the window; then the mouse rests.
        move(660, 170)
        click(660, 170)
        time.sleep(0.9)
        click(660, 300, times=2)
        time.sleep(0.9)
        move(620, 300)
        look("window")
        time.sleep(3)
        look("rests")
        key("f")
        move(620, 320)
        look("screen")
        key("s")
        look("nobody")
        key("Escape")
        look("back")
        key("f")
        look("again")
        r.place(ANA)
        r.event("STREAM_DELETE", stream_key=f"guild:{HALL}:{ROOM}:{ANA}", reason="stream_ended", unavailable=False)
        # A picture without a graphics card may be a while on its way.
        since = time.monotonic()
        until(lambda: look("ended") or size["ended"] == size["window"], 12)
        time.sleep(0.5)
        look("ended")
        r.checks.append(f"      whole: the window was back after {time.monotonic() - since - 0.5:.1f} s")
        end()
        w, h = size["window"]
        foot = (w // 2 - 120, h - 70, w // 2 + 120, h - 22)
        if WINDOWS:
            r.check("F takes the whole screen", size["screen"] == size["all"] != size["window"], size)
            r.check("Escape gives the window back", size["back"] == size["window"], size)
            r.check("a screen that ends gives it back as well", size["again"] == size["all"] and size["ended"] == size["window"], size)
            return
        r.check("the buttons are there, and gone when the mouse rests", changed(shot("window"), shot("rests"), foot) > 0.3, changed(shot("window"), shot("rests"), foot))
        r.check("F takes the whole screen", size["screen"] == size["all"] != size["window"], size)
        r.check("who speaks is told, and not after S", changed(shot("screen"), shot("nobody"), (24, 966, 60, 1002)) > 0.3, changed(shot("screen"), shot("nobody"), (24, 966, 60, 1002)))
        r.check("Escape gives the window back first, and the picture stays", size["back"] == size["window"] and share(shot("back"), RED, (120, 200, 500, 600)) > 0.8, size)
        r.check("a screen that ends gives it back as well", size["again"] == size["all"] and size["ended"] == size["window"] and share(shot("ended"), RED, (120, 200, 500, 600)) < 0.05, size)

    # The desktop of xvfb-run or of a Windows made for tests, never the one of whoever tests.
    env = {"KREW_TEST_RUN": f"krew-whole-{os.getpid()}", "KREW_TEST_BAR": "0"} if WINDOWS else {k: os.environ.get(k, "") for k in ("DISPLAY", "XAUTHORITY")}
    if not os.environ.get("KREW_TEST_SCREEN") if WINDOWS else "xvfb" not in os.environ.get("XAUTHORITY", ""):
        r = Run.__new__(Run)
        r.checks = [f"skip  {name}: needs {'a screen that may be taken, KREW_TEST_SCREEN=1' if WINDOWS else 'xvfb-run'} (not measured)"]
        return r
    if name == "rested" and not WINDOWS:
        r = Run.__new__(Run)
        r.checks = ["skip  rested: covers the window as Windows does it (not measured)"]
        return r

    def behind(r):
        from PIL import ImageChops, ImageGrab
        spot, move_to = wintypes.POINT(0, 0), lambda h, after, flags: u.SetWindowPos(wintypes.HWND(h), wintypes.HWND(after), 0, 0, 0, 0, flags)
        u.ClientToScreen(wintypes.HWND(r.id), ctypes.byref(spot))
        look("window")
        w, h = size["window"]

        def grab(n):
            """What stands on the screen where the window is."""
            im = ImageGrab.grab((spot.x, spot.y, spot.x + w, spot.y + h)).convert("RGB")
            if n: im.save(shot(n))
            return im

        def red(im):
            small = im.resize((w // 6, h // 6), 0)
            spots = [small.getpixel((x, y)) for y in range(small.height) for x in range(small.width)]
            return sum(a > 195 and b < 60 and c < 60 for a, b, c in spots) / len(spots)

        def moves():
            one = grab("")
            time.sleep(0.12)
            return ImageChops.difference(one, grab("")).getbbox() is not None
        wanted = lambda: [c.wants for c in list(r.voice.rooms["900"].conns.values()) if c.user == ME]
        # All is wanted but what is named with 0.
        fetched = lambda: bool(wanted()) and all(v != 0 for x in wanted() for k, v in x.items() if k != "any")
        move_to(r.id, -1, 0x13); move_to(r.id, -2, 0x13)
        time.sleep(1)
        there = red(grab("before"))
        r.check("the stream is seen and fetched", there > 0.02 and fetched(), (there, wanted()))
        for n in range(4):
            game = TestWindow(left=window.GREEN, right=window.GREEN, title="a game", width=1920, height=1080, x=0, y=0)
            move_to(game.hwnd, -1, 0x13)
            r.check(f"{n}: behind a game it is fetched no more", until(lambda: not fetched(), 9), wanted())
            time.sleep(1 + n)
            r.check(f"{n}: the voices are heard all the time", tone(r.own_sound(48000), 1000)[0] > 0.9, tone(r.own_sound(48000), 1000))
            game.close()
            time.sleep(0.25)
            now = red(grab(f"back{n}"))
            r.check(f"{n}: its picture is there at once", now > there * 0.8, (now, there))
            began = time.monotonic()
            r.check(f"{n}: it is fetched again", until(fetched, 2), wanted())
            r.check(f"{n}: and it moves", until(moves, 3), "stands still")
            r.checks.append(f"      rested: it moved again after {time.monotonic() - began:.1f} s")
            time.sleep(1)

    r = Run(name, "", told, extra_env=env)
    size, shot = {}, lambda n: os.path.join(shots, f"{name}-{n}.png")
    if WINDOWS:
        from ctypes import wintypes
        u = ctypes.WinDLL("user32")
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        size["all"] = u.GetSystemMetrics(0), u.GetSystemMetrics(1)

        def find():
            """The program's own window."""
            r.id = 0

            def one(h, _):
                pid, kind = wintypes.DWORD(), ctypes.create_unicode_buffer(99)
                u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
                u.GetClassNameW(wintypes.HWND(h), kind, 99)
                if pid.value == r.p.pid and kind.value == "BloodUiWindowClass" and u.IsWindowVisible(wintypes.HWND(h)): r.id = h
                return True
            u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(one), 0)
            return r.id

        def look(n):
            c = wintypes.RECT()
            u.GetClientRect(wintypes.HWND(r.id), ctypes.byref(c))
            size[n] = c.right, c.bottom

        def key(k, wait=0.9):
            code = {"Escape": 0x1B}.get(k) or ord(k.upper())
            u.PostMessageW(r.id, 0x100, code, 1)
            u.PostMessageW(r.id, 0x101, code, 0xC0000001)
            time.sleep(wait)

        def move(x, y):
            u.PostMessageW(r.id, 0x200, 0, y << 16 | x)
            time.sleep(0.4)

        def click(x, y, button=1, times=1):
            move(x, y)
            down, held = (0x201, 1) if button == 1 else (0x204, 2)
            for _ in range(times):
                u.PostMessageW(r.id, down, held, y << 16 | x)
                u.PostMessageW(r.id, down + 1, 0, y << 16 | x)
                time.sleep(0.06)

        def end(): u.PostMessageW(r.id, 0x10, 0, 0)
    else:
        size["all"] = 1280, 1024
        hand = lambda *words: subprocess.run(["xdotool", *map(str, words)], capture_output=True, text=True).stdout.strip()

        def find():
            r.id = hand("search", "--onlyvisible", "--name", "Krew").split("\n")[0]
            return r.id

        def look(n):
            """How large the window is, and what it shows."""
            g = dict(l.split("=") for l in hand("getwindowgeometry", "--shell", r.id).split("\n") if "=" in l)
            size[n] = int(g["WIDTH"]), int(g["HEIGHT"])
            subprocess.run(["import", "-window", r.id, "-depth", "8", "-define", "png:color-type=2", shot(n)], check=True)

        def key(k, wait=0.9): hand("key", "--window", r.id, k); time.sleep(wait)
        def move(x, y): hand("mousemove", "--window", r.id, x, y); time.sleep(0.4)
        def click(x, y, button=1, times=1): hand("mousemove", "--window", r.id, x, y, "click", "--repeat", times, "--delay", 60, button)
        def end(): key("ctrl+q")

    def drive(r):
        until(find, 15)
        time.sleep(0.5)
        during(r, lambda: (click(40, 105), time.sleep(1.2), click(160, 190, 3), time.sleep(0.4), click(240, 213), time.sleep(1.5)))

    keeper = None if WINDOWS else subprocess.Popen(["openbox", "--sm-disable"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        r.go(drive)
    finally:
        if keeper:
            keeper.terminate()
            keeper.wait()
    return r


runs = {"voice": voice, "swap": swap, "screens": screens, "zoom": zoom, "leave": leave, "loudness": loudness, "beside": beside, "again": again, "share": share_screen, "ring": ring, "media": media, "board": board, "small": small, "trial": trial, "whole": whole, "rested": rested, "parts": parts, "reads": reads,
        "straight": straight, "straight-1": lambda: straight(1)}
if not WINDOWS:
    runs["falls"] = falls
if WINDOWS:
    runs["push"] = push

if __name__ == "__main__":
    av.FOLDER = work.name
    av.BINARY = helper
    av.MEDIA = MEDIA = os.path.join(work.name, "media")
    os.makedirs(MEDIA)
    made = os.path.join(here, "..", "helpers", "av", ".build", "test", "plain", "media")
    if os.path.exists(f"{made}/concat.txt"):
        shutil.copytree(made, MEDIA, dirs_exist_ok=True)
    else:
        make(MEDIA)
    names = sys.argv[3:] or list(runs)
    done = {}

    def one(n):
        try:
            done[n] = runs[n]().checks
        except Exception:
            failed.append(n)
            done[n] = [f"WRONG {n}: {traceback.format_exc()}"]
    ts = [threading.Thread(target=one, args=(n,)) for n in names]
    [t.start() for t in ts]
    [t.join() for t in ts]
    for n in names:
        print("\n".join(done[n]))
    print("all well" if not failed else f"{len(failed)} wrong")
    sys.stdout.flush()
    if not failed:
        # Windows lets go of a file only some time after the program that had it is gone.
        for _ in range(40):
            try:
                work.cleanup()
                break
            except OSError:
                time.sleep(0.25)
    os._exit(bool(failed))
