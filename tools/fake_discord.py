#!/usr/bin/env python3
"""A Discord small enough to test Krew against: gateway, REST, pictures and sign-in by phone.

    tools/fake_discord.py PORT LOG

Every request and every gateway message it gets is written to LOG, one JSON object a line.
POST /control tells it to do something: {"say": "text"}, {"do": "drop" | "reconnect" | "typing" | "scan"},
{"event": "KIND", "d": {…}}, which goes to the program as it is.
Only the standard library is used, and `openssl` for the phone's side of the sign-in.
"""
import socket, base64, hashlib, json, os, socketserver, struct, subprocess, sys, tempfile, threading, time, zlib
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote

EPOCH = 1420070400000
TOKEN = "test-token"
BOT_USER = {"id": "1000009", "username": "drip", "global_name": "Drip", "discriminator": "0", "avatar": None, "bot": True}
COMMANDS = {"applications": [{"id": "900", "name": "Drip", "icon": None}], "application_commands": [
    {"id": "901", "application_id": "900", "version": "1", "type": 1, "name": "ask", "description": "Asks around", "options": [
        {"type": 3, "name": "what", "description": "What to ask", "required": True, "autocomplete": True}, {"type": 4, "name": "times", "description": "How often"}]},
    {"id": "902", "application_id": "900", "version": "1", "type": 1, "name": "ping", "description": "Says pong"},
    {"id": "903", "application_id": "900", "version": "1", "type": 3, "name": "Keep it"}]}
lock = threading.RLock()
log_file = None
sockets = []          # open gateway connections
channels = {}         # id -> messages, oldest first
limited = set()
counter = [0]
mentions = []         # mention inbox, newest first
stale_pending = [False]  # next PATCH of settings proto 2 is refused as out of date once
OLD_READ = "old-read" in sys.argv
if "favstale" in sys.argv:
    stale_pending[0] = True


def _varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def _fld_msg(num, body):
    return _varint((num << 3) | 2) + _varint(len(body)) + body


def _fld_num(num, n):
    return _varint(num << 3) + _varint(n)


def proto2_bytes(version=7, emojis=("wave",)):
    """FrecencyUserSettings with unknown fields of every wire kind, one favourite emoji and GIF."""
    v = _fld_num(1, 1) + _fld_num(2, 0) + _fld_num(3, version)
    g = _fld_num(1, 2) + _fld_msg(2, b"https://media.tenor.com/cat.mp4") + _fld_num(3, 200) + _fld_num(4, 150) + _fld_num(5, 1)
    entry = _fld_msg(1, b"https://tenor.com/view/a-cat-1") + _fld_msg(2, g)
    gifs = _fld_num(2, 1) + _fld_num(9, 5) + _fld_msg(1, entry)
    em = b"".join(_fld_msg(1, e.encode()) for e in emojis)
    return (_fld_msg(1, v) + _fld_msg(2, gifs) + _fld_msg(5, em) + _fld_msg(12, b"keep-me") + _fld_num(15, 99)
            + bytes([(13 << 3) | 5, 1, 2, 3, 4]) + bytes([(14 << 3) | 1, 5, 6, 7, 8, 9, 10, 11, 12]))


def proto1_bytes(version=4):
    v = _fld_num(1, 1) + _fld_num(3, version)
    ids = struct.pack("<Q", 2000)
    f0 = _fld_msg(1, ids)
    positions = struct.pack("<QQ", 2000, 2001)
    gf = _fld_msg(1, f0) + _fld_msg(2, positions) + _fld_msg(9, b"inside-unknown")
    # The language of the account, for the run that has one.
    tongue = _fld_msg(12, _fld_msg(1, _fld_msg(1, b"es-419"))) if "spanish" in sys.argv else b""
    return _fld_msg(1, v) + tongue + _fld_msg(14, gf) + _fld_msg(20, b"keep")


SETTINGS = {"1": proto1_bytes(), "2": proto2_bytes()}


def log(**k):
    with lock:
        log_file.write(json.dumps(k) + "\n")
        log_file.flush()


def new_id(at=None):
    with lock:
        counter[0] += 1
        return str((int((at or time.time()) * 1000) - EPOCH) << 22 | counter[0] & 0xFFF)


def user(n, name, shown):
    return {"id": str(n), "username": name, "global_name": shown, "discriminator": "0", "avatar": f"a{n}"}


ME, ANA, BEN = user(1000001, "me", "Me"), user(1000002, "ana", "Ana 🌱"), user(1000003, "ben", "Ben")
GUILD, GENERAL, PICS, FORUM, DM = "2000", "2001", "2002", "2003", "3001"
# The soundboard: the server's own sounds, and Discord's own.
GUILD_SOUNDS = [{"sound_id": "701", "name": "airhorn", "emoji_id": None, "emoji_name": "🔊"},
                {"sound_id": "702", "name": "quack", "emoji_id": None, "emoji_name": "🦆"}]
DEFAULT_SOUNDS = [{"sound_id": "1", "name": "ba-dum", "emoji_id": None, "emoji_name": "🥁"}]
_sound_ogg = [b""]
# Forum marks; threads and which of them the user follows.
FORUM_TAGS = [{"id": "301", "name": "Help", "emoji_id": None, "emoji_name": "🛠️"},
              {"id": "302", "name": "Bug", "emoji_id": None, "emoji_name": "🐞"},
              {"id": "303", "name": "Guide", "emoji_id": None, "emoji_name": "📘"}]
threads = []
followed = set()
# One wears the tag of the server, one has put it away.
ANA["primary_guild"] = {"identity_guild_id": GUILD, "identity_enabled": True, "tag": "DRIP", "badge": "b1"}
BEN["primary_guild"] = {"identity_guild_id": GUILD, "identity_enabled": False, "tag": "DRIP", "badge": "b1"}


def message(channel, who, text, at=None, **k):
    stamp = at or time.time()
    m = {"id": new_id(at), "channel_id": channel, "type": 0, "content": text, "author": who, "attachments": [], "embeds": [],
         "mentions": [], "mention_roles": [], "mention_everyone": False, "pinned": False,
         "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000000+00:00", time.gmtime(stamp)), "edited_timestamp": None}
    if channel != DM:
        m["guild_id"] = GUILD
    m.update(k)
    return m


def fill():
    now = time.time()
    channels[GENERAL] = [message(GENERAL, [ANA, BEN][i // 3 % 2], f"message number {i}", now - 86400 + i * 60) for i in range(120)]
    pic = {"id": "77", "filename": "hill.png", "size": 1234, "width": 640, "height": 400, "content_type": "image/png",
           "url": f"{BASE}/cdn/attachments/1/77/hill.png", "proxy_url": f"{BASE}/cdn/attachments/1/77/hill.png"}
    channels[PICS] = [message(PICS, ANA, "a hill", now - 500, attachments=[pic])]
    # With FAKE_LONG set, so many messages in both channels, and every third with a picture of its own.
    long = int(os.environ.get("FAKE_LONG", 0))
    if long:
        for c in (GENERAL, PICS):
            of = lambda i: dict(pic, id=str(5000 + i), url=f"{BASE}/cdn/attachments/{c}/{i}/hill.png", proxy_url=f"{BASE}/cdn/attachments/{c}/{i}/hill.png")
            channels[c] = [message(c, [ANA, BEN][i // 4 % 2], f"message number {i} " + "and more words " * (i % 9), now - 86400 * 9 + i * 60, attachments=[of(i)] if i % 3 == 0 else []) for i in range(long)]
    channels[DM] = [message(DM, ANA, "hi there", now - 300)]

    def thread(parent, guild, name, at, owner, tags, archived=False, pinned=False, count=3, picture=False, is_followed=False, last_at=None):
        tid = new_id(at)
        last_at = last_at if last_at is not None else at + count * 60
        step = (last_at - at) / max(count, 1)
        ms = []
        for k in range(count):
            m = message(tid, owner if k == 0 else [ANA, BEN][k % 2], name if k == 0 else f"Reply {k} to {name}", at=at + step * (k + 1))
            m["guild_id"] = guild
            ms.append(m)
        if picture:
            ms[0]["attachments"] = [dict(pic, url=f"{BASE}/cdn/attachments/1/77/hill.png", proxy_url=f"{BASE}/cdn/attachments/1/77/hill.png")]
        channels[tid] = ms
        t = {"id": tid, "type": 11, "name": name, "parent_id": parent, "guild_id": guild, "owner_id": owner["id"], "message_count": count,
             "last_message_id": ms[-1]["id"], "applied_tags": tags, "flags": 2 if pinned else 0, "thread_metadata": {"archived": archived, "locked": False}}
        threads.append(t)
        if is_followed:
            followed.add(tid)
        return t

    # Posts of the forum "questions": pinned first, old ones archived, a few with a picture, and more than one page.
    for i in range(31):
        name = "Read this first" if i == 0 else ("How does it work?" if i == 1 else ("Old bug from last year" if i == 2 else f"Question about part {i}"))
        tags = ["303"] if i == 0 else (["301", "302"] if i % 5 == 0 else [["301"], ["302"], ["303"]][i % 3])
        created = now - (32 - i) * 3600
        last = max(created + 120, now - ((i * 7) % 31) * 600)
        thread(FORUM, GUILD, name, created, [ANA, BEN][i % 2], tags, archived=(i in (2, 27, 28, 29, 30)), pinned=(i == 0), count=2 + (i % 9), picture=(i in (1, 2)), is_followed=(i in (0, 1, 3, 4, 5, 6, 7)), last_at=last)
    notes = thread(GENERAL, GUILD, "Release notes", now - 9000, ANA, [], count=3, is_followed=STRAND)
    if STRAND:
        # The thread hangs on the last message but one, as one started from it.
        channels[GENERAL][-2]["thread"] = {**notes, "member": {"id": notes["id"], "user_id": ME["id"], "flags": 0}}
    thread(GENERAL, GUILD, "Old release notes", now - 19000, BEN, [], archived=True, count=2)


def film(name):
    """A moving test card of 8 seconds with a clock in it, as the kind of file the name says."""
    made = os.path.join(tempfile.gettempdir(), f"krew-fake-{os.getpid()}-{name}")
    with lock:
        if not os.path.exists(made):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x200:rate=20:duration=8"] + (["-pix_fmt", "yuv420p"] if name.endswith(".mp4") else []) + [made], check=True)
        data = open(made, "rb").read()
        os.unlink(made)
    return data


def sound_ogg():
    """Half a second of a tone, as the soundboard's sounds come from Discord."""
    with lock:
        if not _sound_ogg[0]:
            made = os.path.join(tempfile.gettempdir(), f"krew-fake-sound-{os.getpid()}.ogg")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=0.5", "-c:a", "libopus", made], check=True)
            _sound_ogg[0] = open(made, "rb").read()
            os.unlink(made)
        return _sound_ogg[0]


def crowd():
    """With FAKE_BIG set, the many servers of a busy account."""
    if not os.environ.get("FAKE_BIG"):
        return []
    return [{"id": str(g), "name": f"Server {g}", "icon": None, "owner_id": ANA["id"], "member_count": 5000,
             "roles": [{"id": str(g), "name": "@everyone", "permissions": str(1 << 10 | 1 << 11), "position": 0, "color": 0, "hoist": False, "mentionable": False}]
                      + [{"id": str(g + 500 + r), "name": f"role {r}", "permissions": "0", "position": r, "color": r * 999, "hoist": False, "mentionable": False} for r in range(60)],
             "channels": [{"id": str(g + c), "type": 0, "name": f"channel-{c}", "position": c, "permission_overwrites": [], "last_message_id": new_id()} for c in range(1, 101)],
             "members": [{"user": ME, "roles": []}], "emojis": [{"id": str(g + 700 + e), "name": f"emo_{e}", "animated": False} for e in range(100)],
             "presences": [], "voice_states": [], "threads": []} for g in range(10_000_000, 10_150_000, 1000)]


def ready():
    overwrite = []
    ch = lambda i, t, name, pos, **k: {"id": i, "type": t, "name": name, "position": pos, "permission_overwrites": overwrite,
                                       "last_message_id": channels[i][-1]["id"] if channels.get(i) else None, **k}
    settings = {"user_settings_proto": base64.b64encode(SETTINGS["1"]).decode()} if "spanish" in sys.argv else {}
    return {**settings, "v": 9, "session_id": "s1", "resume_gateway_url": f"{WS}/gateway", "user": ME,
            "guilds": [{"id": GUILD, "name": "Test Hall", "icon": "i1", "owner_id": ME["id"] if KEEPER else ANA["id"], "member_count": 3,
                        "roles": [{"id": GUILD, "name": "@everyone", "permissions": str(((1 << 21 | 1 << 20 | 1 << 9) if CALLS else 0) | ((1 << 46) if CALLS or VOICE_MESSAGES else 0) | ((1 << 12) if TTS else 0) | 1 << 49 | 1 << 38 | 1 << 31 | 1 << 10 | 1 << 11 | 1 << 6 | 1 << 15 | 1 << 16), "position": 0, "color": 0, "hoist": False, "mentionable": False},
                                  {"id": "2100", "name": "Hosts", "permissions": "0", "position": 2, "color": 0x3E8FB0, "hoist": True, "mentionable": True}],
                        "channels": [ch(GENERAL, 0, "general", 0, topic="Talk"), ch(PICS, 0, "pictures", 1), ch(FORUM, 15, "questions", 2, available_tags=FORUM_TAGS, flags=16)] + ([ch("2004", 2, "Stairwell", 3)] if CALLS else []),
                        "members": [{"user": ME, "roles": []}, {"user": ANA, "roles": ["2100"]}], "emojis": [], "presences": [], "voice_states": [],
                        # Of the open threads Discord tells at once those the user follows.
                        "threads": [{**t, "member": {"id": t["id"], "user_id": ME["id"], "flags": 0}} for t in threads if (FOLLOWS or STRAND) and t["id"] in followed and not t["thread_metadata"]["archived"]]}] + crowd(),
            "private_channels": [ch(DM, 1, "", 0, recipients=[ANA])],
            "read_state": [{"id": GENERAL, "last_message_id": (channels[GENERAL][10]["id"] if OLD_READ else channels[GENERAL][99]["id"]), "mention_count": 0}],
            "relationships": [{"id": ANA["id"], "type": 1, "user": ANA}], "presences": [{"user": {"id": ANA["id"]}, "status": "online", "activities": []}]}


NEW_TOKEN = "test-token-2"


def props_of(header):
    if not header:
        return None
    try:
        return json.loads(base64.b64decode(header))
    except ValueError:
        return "broken"


def dehydrated(r, two):
    """READY as Discord sends it to a client with DEDUPE_USER_OBJECTS, and with PRIORITIZED_READY_PAYLOAD
    in two parts, the second carrying who is online."""
    r = json.loads(json.dumps(r))
    users = {}
    keep = lambda u: users.setdefault(u["id"], u)["id"]
    merged = []
    for g in r["guilds"]:
        merged.append([{**{k: v for k, v in m.items() if k != "user"}, "user_id": keep(m["user"])} for m in g.pop("members", [])])
    for c in r["private_channels"]:
        c["recipient_ids"] = [keep(u) for u in c.pop("recipients", [])]
    for b in r["relationships"]:
        b["user_id"] = keep(b.pop("user"))
    r["users"] = list(users.values())
    later = None
    if two:
        friends = [{**{k: v for k, v in p.items() if k != "user"}, "user_id": p["user"]["id"]} for p in r.pop("presences", [])]
        guild_seen = [[{**{k: v for k, v in p.items() if k != "user"}, "user_id": p["user"]["id"]} for p in g.pop("presences", [])] for g in r["guilds"]]
        later = {"merged_presences": {"friends": friends, "guilds": guild_seen}, "merged_members": [[m for m in ms if m["user_id"] != ME["id"]] for ms in merged],
                 "guilds": [{"id": g["id"], "voice_states": g.pop("voice_states", []), "embedded_activities": []} for g in r["guilds"]], "lazy_private_channels": []}
        merged = [[m for m in ms if m["user_id"] == ME["id"]] for ms in merged]
    r["merged_members"] = merged
    return r, later


def png(w, h, seed):
    """A gradient, so that a picture is told from an empty place."""
    r = hashlib.sha256(seed.encode()).digest()
    rows = b"".join(b"\0" + b"".join(bytes(((r[0] + x) & 255, (r[1] + y) & 255, r[2])) for x in range(w)) for y in range(h))
    part = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


def moving_png():
    """A sticker of two frames: a green square, and a blue one laid into its middle."""
    part = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    flat = lambda n, c: zlib.compress((b"\0" + bytes(c) * n) * n)
    frame = lambda i, n, at: part(b"fcTL", struct.pack(">IIIIIHHBB", i, n, n, at, at, 1, 2, 0, 1))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 100, 100, 8, 6, 0, 0, 0)) + part(b"acTL", struct.pack(">II", 2, 0))
            + frame(0, 100, 0) + part(b"IDAT", flat(100, (0, 200, 0, 255))) + frame(1, 40, 30) + part(b"fdAT", struct.pack(">I", 2) + flat(40, (0, 0, 220, 255)))
            + part(b"IEND", b""))


# A red square that turns, as a vector sticker.
VECTOR = {"v": "5.5.2", "fr": 30, "ip": 0, "op": 60, "w": 320, "h": 320, "nm": "turn", "ddd": 0, "assets": [], "layers": [
    {"ddd": 0, "ind": 1, "ty": 4, "nm": "s", "sr": 1, "ip": 0, "op": 60, "st": 0, "bm": 0, "ao": 0,
     "ks": {"o": {"a": 0, "k": 100}, "r": {"a": 1, "k": [{"t": 0, "s": [0], "i": {"x": [1], "y": [1]}, "o": {"x": [0], "y": [0]}}, {"t": 60, "s": [90]}]},
            "p": {"a": 0, "k": [160, 160, 0]}, "a": {"a": 0, "k": [0, 0, 0]}, "s": {"a": 0, "k": [100, 100, 100]}},
     "shapes": [{"ty": "gr", "it": [{"ty": "rc", "d": 1, "s": {"a": 0, "k": [200, 200]}, "p": {"a": 0, "k": [0, 0]}, "r": {"a": 0, "k": 0}},
                                    {"ty": "fl", "c": {"a": 0, "k": [1, 0, 0, 1]}, "o": {"a": 0, "k": 100}, "r": 1},
                                    {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}}]}]}]}


def sticker(path):
    """One of Discord's, when FAKE_STICKERS names a folder that has it."""
    own = os.path.join(os.environ.get("FAKE_STICKERS") or "/nowhere", os.path.basename(path))
    if os.path.exists(own):
        return open(own, "rb").read()
    return json.dumps(VECTOR).encode() if path.endswith(".json") else moving_png()


def seal(der, data):
    """What Discord does: closes `data` with the key the program sent."""
    with tempfile.TemporaryDirectory() as d:
        open(f"{d}/k.der", "wb").write(der)
        open(f"{d}/in", "wb").write(data)
        subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-keyform", "DER", "-inkey", f"{d}/k.der", "-in", f"{d}/in", "-out", f"{d}/out",
                        "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256", "-pkeyopt", "rsa_mgf1_md:sha256"], check=True)
        return base64.b64encode(open(f"{d}/out", "rb").read()).decode()


phone_key = [b""]
scanned = threading.Event()
lose_script = threading.Event()
phone_captcha = threading.Event()
# Discord wants to know that a person is there before it lets a scanned code through.
person_check = threading.Event()
person_asked = []
phone_asked = []
page_shown = threading.Event()
# Tokens taken; one Discord gave in place of another; whether the account's sign-in was ended.
taken = {TOKEN}
revoked = threading.Event()
logins = []
# With "keeper" the account owns the server. What it was asked to run or press, by nonce.
KEEPER = "keeper" in sys.argv
# With "bot" it treats who comes as a bot: another token, servers one by one, less allowed.
BOT = "bot" in sys.argv
# With "calls" there is a voice channel that all may use.
CALLS = "calls" in sys.argv
# The user follows posts of the forum from the start.
FOLLOWS = "follows" in sys.argv
# And a thread of the first channel, which hangs on one of its messages.
STRAND = "strand" in sys.argv
# With "voice-messages" all may send voice messages, without adding a voice channel.
VOICE_MESSAGES = "voice-messages" in sys.argv
TTS = "tts" in sys.argv
if "lose-script" in sys.argv:
    lose_script.set()


class Socket:
    def __init__(self, h):
        self.h, self.seq, self.open = h, 0, True
        self.out, self.packing = threading.Lock(), threading.Lock()
        self.press = None

    def frame(self, op, data):
        with self.out:
            n = len(data)
            head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b"\x7e" + struct.pack(">H", n) if n < 65536 else b"\x7f" + struct.pack(">Q", n))
            self.h.wfile.write(head + data)
            self.h.wfile.flush()

    def send(self, o):
        data = json.dumps(o).encode()
        if not self.press:
            return self.frame(1, data)
        with self.packing:
            self.frame(2, self.press.compress(data) + self.press.flush(zlib.Z_SYNC_FLUSH))

    def event(self, kind, d):
        self.seq += 1
        self.send({"op": 0, "t": kind, "s": self.seq, "d": d})

    def close(self, code):
        self.open = False
        try:
            self.frame(8, struct.pack(">H", code))
        except OSError:
            pass

    def read(self):
        """The next message as text, or None once closed."""
        whole = b""
        while True:
            head = self.h.rfile.read(2)
            if len(head) < 2:
                return None
            n = head[1] & 127
            if n == 126:
                n = struct.unpack(">H", self.h.rfile.read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self.h.rfile.read(8))[0]
            assert head[1] & 128, "a client must mask its frames"
            key = self.h.rfile.read(4)
            data = bytes(c ^ key[i % 4] for i, c in enumerate(self.h.rfile.read(n)))
            op = head[0] & 15
            if op == 8:
                return None
            if op == 9:
                self.frame(10, data)
                continue
            whole += data
            if head[0] & 128:
                return whole.decode()


def tell_all(kind, d):
    with lock:
        for s in list(sockets):
            try:
                s.event(kind, d)
            except OSError:
                sockets.remove(s)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def answer(self, status, body=None, kind="application/json", **headers):
        data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if self.path.startswith("/api/"):
            # As Discord marks a browser, so that it is known again.
            self.send_header("Set-Cookie", "__dcfduid=d1; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax")
        if status != 204:
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        if status != 204:
            self.wfile.write(data)

    def upgrade(self):
        accept = base64.b64encode(hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        return Socket(self)

    def gateway(self):
        log(call=self.headers.get_all("User-Agent"), origin=self.headers.get("Origin"), query=self.path.partition("?")[2])
        s = self.upgrade()
        if "compress=zlib-stream" in self.path:
            s.press = zlib.compressobj()
        s.send({"op": 10, "d": {"heartbeat_interval": 1000}})
        while s.open:
            text = s.read()
            if text is None:
                break
            m = json.loads(text)
            log(gateway=m["op"], d=m.get("d"))
            if m["op"] == 1:
                s.send({"op": 11})
            elif m["op"] == 2:
                if revoked.is_set() or m["d"]["token"] not in taken:
                    s.close(4004)
                    break
                if BOT and m["d"].get("intents", 0) & (2 | 256):
                    s.close(4014)
                    break
                r = ready()
                caps = m["d"].get("capabilities", 0)
                if caps & 256 and NEW_TOKEN not in taken:
                    # Discord may hand out a new token on the way in; both work from then on.
                    taken.add(NEW_TOKEN)
                    r["auth_token"] = NEW_TOKEN
                later = None
                if caps & 16:
                    r, later = dehydrated(r, caps & 32)
                if BOT:
                    r = {k: r[k] for k in ("v", "session_id", "resume_gateway_url")} | {"user": ME | {"bot": True}, "guilds": [{"id": g["id"], "unavailable": True} for g in r["guilds"]], "private_channels": []}
                s.event("READY", r)
                if BOT:
                    for g in ready()["guilds"]:
                        s.event("GUILD_CREATE", g)
                if later:
                    s.event("READY_SUPPLEMENTAL", later)
                with lock:
                    sockets.append(s)
            elif m["op"] == 6:
                if revoked.is_set() or m["d"]["token"] not in taken:
                    s.close(4004)
                    break
                s.seq = m["d"]["seq"]
                s.event("RESUMED", {})
                with lock:
                    sockets.append(s)
            elif m["op"] == 8 and "user_ids" in m["d"]:
                s.event("GUILD_MEMBERS_CHUNK", {"guild_id": m["d"]["guild_id"], "chunk_index": 0, "chunk_count": 1, "not_found": [],
                                                "members": [{"user": u, "nick": "Benny" if u is BEN else None, "roles": ["2100"] if u is ANA else []} for u in (ME, ANA, BEN) if u["id"] in m["d"]["user_ids"]]})
            elif m["op"] == 14:
                g = m["d"]["guild_id"]
                s.event("GUILD_MEMBER_LIST_UPDATE", {"guild_id": g, "id": "everyone", "member_count": 3, "online_count": 2,
                        "groups": [{"id": "2100", "count": 1}, {"id": "online", "count": 2}],
                        "ops": [{"op": "SYNC", "range": [0, 99], "items": [{"group": {"id": "2100", "count": 1}}, {"member": {"user": ANA, "roles": ["2100"], "presence": {"user": {"id": ANA["id"]}, "status": "online", "activities": []}}},
                                 {"group": {"id": "online", "count": 2}}, {"member": {"user": ME, "roles": []}}, {"member": {"user": BEN, "nick": "Benny", "roles": []}}]}]})
        with lock:
            if s in sockets:
                sockets.remove(s)

    def phone(self):
        s = self.upgrade()
        log(qr_origin=self.headers["Origin"])
        s.send({"op": "hello", "timeout_ms": 120000, "heartbeat_interval": 1000})
        nonce = os.urandom(32)
        while s.open:
            text = s.read()
            if text is None:
                return
            m = json.loads(text)
            log(qr=m["op"])
            if m["op"] == "heartbeat":
                s.send({"op": "heartbeat_ack"})
            elif m["op"] == "init":
                phone_key[0] = der = base64.b64decode(m["encoded_public_key"])
                s.send({"op": "nonce_proof", "encrypted_nonce": seal(der, nonce)})
            elif m["op"] == "nonce_proof":
                good = m["nonce"] == base64.urlsafe_b64encode(nonce).decode().rstrip("=")
                log(qr_proof=good)
                if not good:
                    s.close(4001)
                    return
                s.send({"op": "pending_remote_init", "fingerprint": base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")})

                def scan():
                    scanned.wait()
                    s.send({"op": "pending_ticket", "encrypted_user_payload": seal(der, f"{ME['id']}:0:0:me".encode())})
                    time.sleep(1.5)
                    s.send({"op": "pending_login", "ticket": "ticket-1"})
                threading.Thread(target=scan, daemon=True).start()

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def do(self, verb):
        path, _, query = self.path.partition("?")
        self.raw_query = query
        if path.rstrip("/") == "/gateway":
            return self.gateway()
        if path.rstrip("/") == "/qr":
            return self.phone()
        if path == "/releases/latest":
            # What GitHub says of the newest release.
            log(release=dict(self.headers), query=query)
            if os.environ.get("KREW_TEST_RELEASE"):
                # A release with a setup, as tools/renew.py has put it down.
                r = json.load(open(os.environ["KREW_TEST_RELEASE"]))
                return self.answer(200, {"tag_name": r["tag"], "assets": [{"name": r["name"], "browser_download_url": f"{BASE}/files/{r['name']}", "size": r["size"], "digest": r["digest"]}]})
            return self.answer(200, {"tag_name": "v9.8.7", "html_url": "https://example.com/", "assets": []})
        if path.startswith("/files/"):
            # GitHub sends on to where it keeps the files.
            self.send_response(302); self.send_header("Location", f"{BASE}/store/{path[7:]}"); self.send_header("Content-Length", "0"); self.end_headers()
            return
        if path.startswith("/store/"):
            data = open(json.load(open(os.environ["KREW_TEST_RELEASE"]))["file"], "rb").read()
            self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
            for i in range(0, len(data), 1 << 20): self.wfile.write(data[i:i + (1 << 20)]); time.sleep(0.1)
            return
        if path == "/login":
            # Discord's page as far as it matters: once someone is in, it asks for things with their token.
            log(page=self.headers.get("User-Agent"))
            if page_shown.is_set():
                lose_script.clear()
            page_shown.set()
            return self.answer(200, b'<title>Sign in</title><script src="/page.js"></script>', "text/html")
        if path == "/hcaptcha.js":
            # The service that shows the check, as far as it matters: somebody solves it after a moment.
            log(quest=query)
            return self.answer(200, b"""window.hcaptcha = {
                render(slot, o) { slot.textContent = "I am a person"; slot.style.color = "#fff"; setTimeout(() => o.callback("solved-" + o.sitekey + "-" + this.data), 900); return 7 },
                setData(id, o) { this.data = o.rqdata }, reset() {} };
                window[new URLSearchParams(document.currentScript.src.split("?")[1]).get("onload")]()""", "text/javascript")
        if path == "/page.js":
            log(script=True)
            if person_check.is_set():
                return self.answer(200, b"", "text/javascript")
            if phone_captcha.is_set():
                # Somebody scans the page's own code. First Discord wants a captcha and then no longer takes the ticket; the
                # code of the page that is loaded after that is taken.
                if len(phone_asked) < 3:
                    return self.answer(200, b"""
                        const go = () => fetch("/api/v9/users/@me/remote-auth/login", {method: "POST", body: JSON.stringify({ticket: "a-secret-word"})});
                        setTimeout(go, 700); setTimeout(go, 1700);""", "text/javascript")
                return self.answer(200, b"""setTimeout(() => fetch("/api/v9/users/@me", {headers: {Authorization: "test-token"}}), 1500)""", "text/javascript")
            if lose_script.is_set():
                # As when the browser drops what it is loading: the page stays white until it is loaded again. A browser that
                # asks once more for the script by itself, on a new connection, does not get it either.
                self.close_connection = True
                return self.connection.shutdown(socket.SHUT_RDWR)
            return self.answer(200, b"""
                const ask = (url, token) => fetch(url, {headers: {Authorization: token}});
                setTimeout(() => { ask("/elsewhere", "not-for-discord"); ask("/api/v9/x", "undefined") }, 300);
                const login = () => fetch("/api/v9/auth/login", {method: "POST", body: JSON.stringify({password: "a-secret-word"})});
                setTimeout(login, 700);
                setTimeout(login, 1200);
                setTimeout(login, 2600);
                // Discord's page says what it runs on with each request; this one has its own build number.
                const props = btoa(JSON.stringify({os: "Linux", browser: "Chrome", device: "", system_locale: "en-GB", has_client_mods: false,
                    browser_user_agent: navigator.userAgent, browser_version: "159.0.0.0", release_channel: "stable", client_build_number: 123456,
                    client_event_source: null, client_launch_id: "11111111-1111-4111-8111-111111111111", client_app_state: "unfocused"}));
                setTimeout(() => fetch("/api/v9/users/@me", {headers: {Authorization: "test-token", "X-Super-Properties": props,
                    "X-Discord-Locale": "en-GB", "X-Discord-Timezone": "Europe/Tirane"}}), 3000 * SLOW)""".replace(b"SLOW", os.environ.get("SLOW", "1").encode()), "text/javascript")
        if path == "/slow":
            return self.answer(200, {})
        raw = self.body()
        if path == "/api/v9/auth/login":
            logins.append(1)
            if len(logins) < 3:
                return self.answer(400, {"captcha_key": [("captcha-required", "invalid-response")[len(logins) - 1]], "captcha_service": "hcaptcha"})
            return self.answer(200, {"token": "test-token", "user_id": "1000001"})
        if path == "/control":
            o = json.loads(raw)
            if o.get("in") == "strand":
                o["in"] = next(t["id"] for t in threads if t["name"] == "Release notes")
            if "say" in o:
                m = message(o.get("in", GENERAL), ANA, o["say"], **o.get("with", {}))
                if o.get("in", GENERAL) != DM and (any(x.get("id") == ME["id"] for x in m.get("mentions", [])) or m.get("mention_everyone")):
                    with lock:
                        mentions.insert(0, m)
                    log(mention=m["id"])
                if "to_old" in o:
                    # An answer to something the user wrote long before what a client asks for at first.
                    old = message(m["channel_id"], ME, o["to_old"], time.time() - 90000)
                    channels[m["channel_id"]].insert(0, old)
                    m.update(type=19, message_reference={"channel_id": m["channel_id"], "message_id": old["id"], "guild_id": GUILD}, referenced_message=old)
                channels[m["channel_id"]].append(m)
                tell_all("MESSAGE_CREATE", m)
            if "event" in o:
                tell_all(o["event"], o["d"])
            if o.get("do") == "revoke":
                revoked.set()
            if o.get("do") == "settings-stale":
                stale_pending[0] = True
            if o.get("do") == "captcha":
                phone_captcha.set()
                lose_script.clear()
                scanned.set()
            if o.get("do") == "person":
                person_check.set()
                lose_script.clear()
                scanned.set()
            if o.get("do") == "scan":
                scanned.set()
            if o.get("do") == "typing":
                tell_all("TYPING_START", {"channel_id": GENERAL, "guild_id": GUILD, "user_id": BEN["id"], "timestamp": int(time.time())})
            if o.get("do") in ("drop", "reconnect"):
                with lock:
                    for s in list(sockets):
                        s.send({"op": 7, "d": None}) if o["do"] == "reconnect" else s.close(4000)
                    sockets.clear()
            return self.answer(200, {})
        if path.startswith("/cdn/"):
            log(cdn=path, query=query, auth=self.headers.get("Authorization"))
            if path.startswith("/cdn/soundboard-sounds/"):
                return self.answer(200, sound_ogg(), "audio/ogg")
            if path.endswith(".txt"):
                return self.answer(200, b"on paper " * 300_000, "text/plain")
            if path.endswith((".mp4", ".gif")):
                return self.answer(200, film(path.rsplit("/", 1)[1]), "video/mp4" if path.endswith(".mp4") else "image/gif")
            if path.startswith("/cdn/banners/") and os.environ.get("FAKE_BANNER"):
                return self.answer(200, open(os.environ["FAKE_BANNER"], "rb").read(), "image/png")
            if path.startswith("/cdn/stickers/"):
                return self.answer(200, sticker(path), "application/json" if path.endswith(".json") else "image/png")
            return self.answer(200, png(64, 64, path) if "attachments" not in path else png(320, 200, path), "image/png")
        kind = self.headers.get("Content-Type") or ""
        o = json.loads(raw) if kind.startswith("application/json") and raw else None
        log(rest=verb, path=path, query=query, body=o if o is not None else raw.decode("latin-1")[:3000], agents=self.headers.get_all("User-Agent"),
            auth=self.headers.get("Authorization"), props=props_of(self.headers.get("X-Super-Properties")), origin=self.headers.get("Origin"),
            heads=[k for k in self.headers.keys()], cookie=self.headers.get("Cookie"))
        p = path.removeprefix("/api/").split("/")[1:]
        if p == ["users", "@me", "remote-auth", "login"] and phone_captcha.is_set():
            phone_asked.append(1)
            if len(phone_asked) < 3:
                return self.answer(400, {"captcha_key": ["captcha-required"], "captcha_service": "hcaptcha"})
            return self.answer(400, {"message": "Ticket de autenticaci\u00f3n remoto no v\u00e1lido", "code": 50035})
        if p == ["users", "@me", "remote-auth", "login"] and person_check.is_set():
            # The answer to the second check is taken, with all that belongs to it and for the code that was scanned.
            person_asked.append(1)
            n = len(person_asked)
            h = {k: self.headers.get("X-Captcha-" + k) for k in ("Key", "Rqtoken", "Session-Id")}
            log(person=n, heads=h, ticket=(o or {}).get("ticket"))
            if n < 3 or h != {"Key": "solved-site-2-data-2", "Rqtoken": "token-2", "Session-Id": "session-2"}:
                return self.answer(400, {"captcha_key": ["captcha-required" if n == 1 else "invalid-response"], "captcha_service": "hcaptcha", "captcha_sitekey": f"site-{n}",
                                         "captcha_rqdata": f"data-{n}", "captcha_rqtoken": f"token-{n}", "captcha_session_id": f"session-{n}"})
        if p == ["users", "@me", "remote-auth", "login"]:
            return self.answer(200, {"encrypted_token": seal(phone_key[0], TOKEN.encode())})
        if revoked.is_set() or self.headers.get("Authorization") not in ({"Bot " + TOKEN} if BOT else taken):
            return self.answer(401, {"message": "401: Unauthorized", "code": 0})
        if BOT and (p[-1] in ("ack", "settings", "profile") or p[-2:] == ["threads", "search"] or p[-1] == "search"):
            return self.answer(403, {"message": "Bots cannot use this endpoint", "code": 20001})
        self.route(verb, p, dict(x.partition("=")[::2] for x in query.split("&") if x), o, raw, kind)

    def interaction(self, o):
        """What a bot does with a command, a button, a list, and its own form."""
        n, d = o["nonce"], o["data"]
        done = lambda: tell_all("INTERACTION_SUCCESS", {"id": new_id(), "nonce": n})
        if o["type"] == 4:
            return tell_all("APPLICATION_COMMAND_AUTOCOMPLETE_RESPONSE", {"nonce": n, "choices": [{"name": "who has a drill", "value": "drill"}]})
        if o["type"] == 2:
            m = message(o["channel_id"], BOT_USER, "Asking.", application_id="900", interaction={"id": "1", "type": 2, "name": d["name"], "user": ME}, components=[
                {"type": 1, "components": [{"type": 2, "style": 1, "label": "Say more", "custom_id": "more"}, {"type": 2, "style": 4, "label": "Fail", "custom_id": "fail"}]},
                {"type": 1, "components": [{"type": 3, "custom_id": "list", "placeholder": "Which one", "min_values": 1, "max_values": 2,
                                            "options": [{"label": "Hammer", "value": "h"}, {"label": "Saw", "value": "s"}, {"label": "Drill", "value": "d"}]}]}])
            channels[o["channel_id"]].append(m)
            done()
            return tell_all("MESSAGE_CREATE", m)
        if o["type"] == 3 and d["custom_id"] == "more":
            done()
            return tell_all("INTERACTION_MODAL_CREATE", {"id": "950", "channel_id": o["channel_id"], "nonce": n, "application": {"id": "900", "name": "Drip"}, "custom_id": "form", "title": "Tell more", "components": [
                {"type": 1, "components": [{"type": 4, "custom_id": "t", "label": "In short", "style": 1, "required": True, "max_length": 40}]}]})
        if o["type"] == 3 and d["custom_id"] == "fail":
            return tell_all("INTERACTION_FAILURE", {"id": new_id(), "nonce": n})
        done()
        tell_all("MESSAGE_CREATE", message(o["channel_id"], BOT_USER, "Noted for you.", application_id="900", flags=64))

    def rule(self, verb, p, o, raw):
        """Running a server. None for what is not about that."""
        why = {"why": unquote(self.headers.get("X-Audit-Log-Reason") or "")}
        log(ruled=verb, path="/".join(p), **why)
        if p == ["guilds"] and verb == "POST":
            g = {"id": "4000", "name": o["name"], "icon": None, "owner_id": ME["id"], "member_count": 1, "roles": [{"id": "4000", "name": "@everyone", "permissions": "1024", "position": 0, "color": 0}],
                 "channels": [{"id": "4001", "type": 0, "name": "first", "position": 0, "permission_overwrites": []}], "members": [{"user": ME, "roles": []}], "emojis": [], "presences": [], "voice_states": [], "threads": []}
            tell_all("GUILD_CREATE", g)
            return self.answer(201, {k: g[k] for k in ("id", "name", "icon", "owner_id")})
        if p[0] == "invites":
            g = {"id": "2000", "name": "Test Hall", "icon": None}
            return self.answer(200, {"code": p[1], "guild": g, "guild_id": "2000", "channel": {"id": GENERAL, "name": "general", "type": 0}, "approximate_member_count": 3, "approximate_presence_count": 2, "inviter": ANA})
        if p[0] == "channels" and p[2:] == ["invites"]:
            return self.answer(200, {"code": "m4d3up", "channel": {"id": p[1]}, "guild": {"id": GUILD}})
        if p[2:] == ["channels"] and verb == "POST":
            c = {"id": "2050", "guild_id": GUILD, "position": 9, "permission_overwrites": [], **o}
            channels["2050"] = []
            tell_all("CHANNEL_CREATE", c)
            return self.answer(201, c)
        if p[2:3] == ["roles"] and o is not None:
            r = {"id": p[3] if len(p) > 3 else "2200", "position": 1, **o}
            tell_all("GUILD_ROLE_" + ("UPDATE" if len(p) > 3 else "CREATE"), {"guild_id": GUILD, "role": r})
            return self.answer(200, r)
        if p[2:] == ["bans"] and verb == "GET":
            return self.answer(200, [{"user": BEN, "reason": "loud"}])
        if p[2:] == ["audit-logs"]:
            return self.answer(200, {"users": [ME, BEN], "audit_log_entries": [{"id": new_id(), "user_id": ME["id"], "target_id": BEN["id"], "action_type": 22, "reason": "loud"}]})
        if p[2:3] == ["scheduled-events"]:
            return self.answer(200, [] if verb == "GET" else {"id": "77", **(o or {})})
        return self.answer(204)

    def route(self, verb, p, q, o, raw, kind):
        if p[-1] == "application-command-index":
            return self.answer(200, COMMANDS)
        if p[:3] == ["users", "@me", "mentions"]:
            if len(p) == 3 and verb == "GET":
                limit = int(q.get("limit", 25))
                before = int(q["before"]) if "before" in q else None
                got = [m for m in mentions if before is None or int(m["id"]) < before]
                return self.answer(200, got[:limit])
            if len(p) == 4 and verb == "DELETE":
                with lock:
                    mentions[:] = [m for m in mentions if m["id"] != p[3]]
                return self.answer(204)
        if p == ["read-states", "ack-bulk"] and verb == "POST":
            return self.answer(204)
        if p[0] == "users" and len(p) == 4 and p[1:3] == ["@me", "settings-proto"]:
            which = p[3]
            if which not in SETTINGS:
                return self.answer(404, {"message": "Unknown settings proto", "code": 10001})
            if verb == "GET":
                return self.answer(200, {"settings": base64.b64encode(SETTINGS[which]).decode()})
            if verb == "PATCH":
                settings = (o or {}).get("settings", "")
                if which == "2" and stale_pending[0]:
                    stale_pending[0] = False
                    SETTINGS[which] = proto2_bytes(8, ("wave",))
                    return self.answer(200, {"settings": base64.b64encode(SETTINGS[which]).decode(), "out_of_date": True})
                SETTINGS[which] = base64.b64decode(settings)
                return self.answer(200, {"settings": settings, "out_of_date": False})
        if p == ["interactions"]:
            self.answer(204)
            return self.interaction(o)
        if p[0] == "gifs":
            return self.answer(200, ([{"id": "1", "title": "a cat", "url": "https://tenor.com/view/a-cat-1", "gif_src": f"{BASE}/cdn/cat.png", "width": 200, "height": 150}] if "q" in q
                                     else {"categories": [{"name": "cats", "src": f"{BASE}/cdn/cats.png"}], "gifs": []}))
        if p == ["sticker-packs"]:
            return self.answer(200, {"sticker_packs": [{"id": "1", "name": "Wumpus", "stickers": [{"id": "801", "name": "Wave", "format_type": 1}]}]})
        if p == ["soundboard-default-sounds"] and verb == "GET":
            return self.answer(200, DEFAULT_SOUNDS)
        if len(p) == 3 and p[0] == "guilds" and p[2] == "soundboard-sounds" and verb == "GET":
            return self.answer(200, {"items": GUILD_SOUNDS})
        if p[0] in ("guilds", "invites") and p[-1] != "search" and "threads" not in p or p[2:] == ["invites"]:
            return self.rule(verb, p, o, raw)
        if p[0] == "channels" and p[2:3] == ["messages"]:
            all_ = channels.setdefault(p[1], [])
            if len(p) == 3 and verb == "GET":
                got = all_
                if "before" in q:
                    got = [m for m in all_ if int(m["id"]) < int(q["before"])]
                if "after" in q:
                    got = [m for m in all_ if int(m["id"]) > int(q["after"])][:int(q["limit"])]
                if "around" in q:
                    i = next((i for i, m in enumerate(all_) if m["id"] == q["around"]), 0)
                    got = all_[max(i - 25, 0):i + 25]
                # Only the gateway says which server a message is in.
                return self.answer(200, [{k: v for k, v in m.items() if k != "guild_id"} for m in got[-int(q.get("limit", 50)):][::-1]])
            if len(p) == 3 and verb == "POST":
                if o is None:
                    o = json.loads(raw.split(b'name="payload_json"')[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--")[0])
                o.setdefault("content", "")
                if o["content"] == "held at the door" and "held at the door" not in limited:
                    # The first request arrives, but the message never gets into the channel.
                    limited.add("held at the door")
                    time.sleep(60)
                    return self.answer(500, {"message": "held", "code": 0})
                if o["content"] == "slow answer":
                    # Arrives after a moment, as a slow line does while the program quits.
                    time.sleep(0.4 * float(os.environ.get("SLOW", "1")))
                if o["content"] == "wait for it" and "wait" not in limited:
                    limited.add("wait")
                    return self.answer(429, {"message": "slow down", "retry_after": 0.6, "global": False}, Retry_After="1")
                if o["content"] == "no":
                    return self.answer(403, {"message": "Missing Permissions", "code": 50013})
                names = [x.split(b'"')[0].decode() for x in raw.split(b'filename="')[1:]] if raw else []
                m = message(p[1], ME, o["content"], nonce=o.get("nonce"), attachments=[
                    {"id": new_id(), "filename": n, "size": 70, "url": f"{BASE}/cdn/attachments/{p[1]}/9/{i}.png", "proxy_url": f"{BASE}/cdn/attachments/{p[1]}/9/{i}.png",
                     "width": 320, "height": 200, "content_type": "image/png"} for i, n in enumerate(names)])
                if o.get("tts"):
                    m["tts"] = True
                if o.get("sticker_ids"):
                    m["sticker_items"] = [{"id": i, "name": "Wave", "format_type": 1} for i in o["sticker_ids"]]
                if o.get("poll"):
                    m["poll"] = {**{k: o["poll"][k] for k in ("question", "allow_multiselect", "layout_type")}, "answers": [{"answer_id": i + 1, **a} for i, a in enumerate(o["poll"]["answers"])],
                                 "expiry": "2030-01-01T00:00:00+00:00", "results": {"is_finalized": False, "answer_counts": []}}
                if o.get("message_reference", {}).get("type") == 1:
                    from_ = channels[o["message_reference"]["channel_id"]]
                    was = next(x for x in from_ if x["id"] == o["message_reference"]["message_id"])
                    m["message_snapshots"] = [{"message": {k: was[k] for k in ("content", "embeds", "attachments", "timestamp", "type")}}]
                elif o.get("message_reference"):
                    m["type"], m["message_reference"] = 19, o["message_reference"]
                    m["referenced_message"] = next((x for x in all_ if x["id"] == o["message_reference"]["message_id"]), None)
                all_.append(m)
                log(said=m["id"], nonce=o.get("nonce"), content=o["content"])
                for t in threads:
                    if t["id"] == p[1]:
                        t["message_count"] = t.get("message_count", 0) + 1
                        t["last_message_id"] = m["id"]
                tell_all("MESSAGE_CREATE", m)
                return self.answer(200, m)
            if p[-1] == "ack":
                return self.answer(200, {"token": None})
            at = next((m for m in all_ if m["id"] == p[3]), None)
            if len(p) == 4 and verb == "PATCH":
                at.update(content=o["content"], edited_timestamp="2026-01-01T00:00:00+00:00")
                tell_all("MESSAGE_UPDATE", at)
                return self.answer(200, at)
            if len(p) == 4 and verb == "DELETE":
                all_.remove(at)
                tell_all("MESSAGE_DELETE", {"id": p[3], "channel_id": p[1], "guild_id": GUILD})
                return self.answer(204)
            if p[4:5] == ["reactions"] and verb == "GET":
                return self.answer(200, [ANA, BEN])
            if p[4:5] == ["reactions"]:
                tell_all("MESSAGE_REACTION_" + ("ADD" if verb == "PUT" else "REMOVE"),
                         {"user_id": ME["id"], "channel_id": p[1], "message_id": p[3], "guild_id": GUILD, "emoji": {"id": None, "name": unquote(p[5])}})
                return self.answer(204)
        if p[-1] == "pins":
            return self.answer(200, channels[p[1]][:1])
        if p[0] == "channels" and len(p) >= 4 and p[2] == "threads" and verb == "GET":
            qq = parse_qs(self.raw_query)
            got = [t for t in threads if t.get("parent_id") == p[1]]
            if p[3] == "archived":
                got = [t for t in got if t["thread_metadata"].get("archived")]
                return self.answer(200, {"threads": got, "members": [{"id": t["id"], "user_id": ME["id"]} for t in got if t["id"] in followed], "has_more": False})
            if p[3] == "search":
                want = qq.get("name", [""])[0].lower()
                if p[1] == FORUM and not want and "forum sorted" not in limited:
                    # The first time a server is searched Discord still sorts it. It says so in the body alone, without a header.
                    limited.add("forum sorted")
                    return self.answer(202, {"message": "Index not yet available. Try again later", "code": 110000, "documents_indexed": 0, "retry_after": 1})
                if want == "not for you":
                    return self.answer(403, {"message": "Missing Access", "code": 50001})
                if want == "part 3" and "forum hurried" not in limited:
                    limited.add("forum hurried")
                    return self.answer(429, {"message": "You are being rate limited.", "retry_after": 0.4, "global": False}, Retry_After="1", X_RateLimit_Scope="user")
                if want == "hollow":
                    # It can say that there is more and send nothing.
                    return self.answer(200, {"threads": [], "members": [], "first_messages": [], "has_more": True, "total_results": 3})
                # Several marks come in one word with commas. Of a word that comes twice only the last one counts.
                tags = [x for x in qq.get("tag", [""])[-1].split(",") if x]
                setting = qq.get("tag_setting", ["match_some"])[0]
                archived = qq.get("archived", [""])[0]
                sort_by = qq.get("sort_by", ["last_message_time"])[0]
                order = qq.get("sort_order", ["desc"])[0]
                limit = min(int(qq.get("limit", ["25"])[0]), 25)
                offset = int(qq.get("offset", ["0"])[0])
                # Only the open ones, only the old ones, or both when nothing is said.
                if archived:
                    got = [t for t in got if t["thread_metadata"].get("archived") == (archived == "true")]
                if want:
                    # Words are found by their beginning, and "defect" is a word the title need not have.
                    got = [t for t in got if all(any(n.startswith(w) for n in t["name"].lower().split()) for w in want.replace("defect", "bug").split())]
                if tags:
                    if setting == "match_all":
                        got = [t for t in got if all(x in t.get("applied_tags", []) for x in tags)]
                    else:
                        got = [t for t in got if any(x in t.get("applied_tags", []) for x in tags)]
                key = (lambda t: int(t["last_message_id"] or t["id"])) if sort_by == "last_message_time" else (lambda t: int(t["id"]))
                got.sort(key=key, reverse=(order != "asc"))
                page = got[offset:offset + limit]
                firsts = [channels[t["id"]][0] for t in page if channels.get(t["id"])]
                members = [{"id": t["id"], "user_id": ME["id"], "join_timestamp": "2026-01-01T00:00:00+00:00", "flags": 0} for t in page if t["id"] in followed]
                return self.answer(200, {"threads": page, "members": members, "first_messages": firsts, "has_more": offset + limit < len(got), "total_results": len(got)})
            return self.answer(200, {"threads": [], "members": [], "has_more": False})
        if p[0] == "guilds" and len(p) == 4 and p[2:] == ["threads", "active"] and verb == "GET":
            got = [t for t in threads if t.get("guild_id") == p[1] and not t["thread_metadata"].get("archived")]
            return self.answer(200, {"threads": got, "members": []})
        if "threads" in p and verb == "POST":
            if o is None:
                try:
                    o = json.loads(raw.split(b'name="payload_json"')[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--")[0])
                except Exception:
                    o = {}
            if p[1] == FORUM and not o.get("applied_tags"):
                return self.answer(400, {"message": "A tag is required to create a forum post in this channel", "code": 40067})
            names = [x.split(b'"')[0].decode() for x in raw.split(b'filename="')[1:]] if raw else []
            tid = new_id()
            msg = message(tid, ME, (o.get("message") or {}).get("content", ""))
            msg["attachments"] = [{"id": new_id(), "filename": n, "size": 40, "url": f"{BASE}/cdn/attachments/{tid}/9/{i}.png", "proxy_url": f"{BASE}/cdn/attachments/{tid}/9/{i}.png", "width": 320, "height": 200, "content_type": "image/png"} for i, n in enumerate(names)]
            channels[tid] = [msg]
            member = {"id": tid, "user_id": ME["id"], "join_timestamp": "2026-01-01T00:00:00+00:00", "flags": 0}
            t = {"id": tid, "type": 11, "name": o.get("name", "?"), "parent_id": p[1], "guild_id": GUILD, "owner_id": ME["id"], "message_count": 1,
                 "last_message_id": msg["id"], "applied_tags": o.get("applied_tags", []), "flags": 0, "thread_metadata": {"archived": False}, "member": member}
            threads.append(t)
            followed.add(tid)
            tell_all("THREAD_CREATE", {**t, "newly_created": True})
            return self.answer(201, t)
        if p[-1] == "search" and "sorted" not in limited:
            limited.add("sorted")
            return self.answer(202, {"message": "Index not yet available. Try again later", "code": 110000, "documents_indexed": 0, "retry_after": 1})
        if p[-1] == "search":
            qq = parse_qs(self.raw_query)
            want = qq.get("content", [""])[0].lower()
            if want == "not for you":
                return self.answer(403, {"message": "Missing Access", "code": 50001})
            if want == "in a hurry" and "search hurried" not in limited:
                limited.add("search hurried")
                return self.answer(429, {"message": "You are being rate limited.", "retry_after": 0.4, "global": False}, Retry_After="1")
            # A server is searched with its threads, a private chat for itself. A forum named as the channel means its posts.
            own = [t["id"] for t in threads]
            rooms = [p[1]] if p[0] == "channels" else [GENERAL, PICS] + own
            only = qq.get("channel_id", [])
            if only:
                rooms = [r for r in rooms if r in only or any(t["id"] == r and t["parent_id"] in only for t in threads)]
            hits = [m for r in rooms for m in channels.get(r, []) if want in m["content"].lower() and m["author"]["id"] in qq.get("author_id", [m["author"]["id"]])]
            hits.sort(key=lambda m: int(m["id"]), reverse=True)
            offset = int(qq.get("offset", ["0"])[0])
            page = hits[offset:offset + 25]
            return self.answer(200, {"total_results": len(hits), "messages": [[{**m, "hit": True}] for m in page], "threads": [t for t in threads if any(m["channel_id"] == t["id"] for m in page)], "members": []})
        if p[0] == "streams" and p[-1] == "preview":
            # A picture of one's screen, always at the same address; of Ben's there is none.
            return self.answer(200, {"url": f"{BASE}/cdn/peeps/ana.png?ex=1&is=1&hm=1"}) if p[1].endswith(":" + ANA["id"]) else self.answer(404, {"message": "Unknown Stream", "code": 10049})
        if p[-1] == "typing":
            return self.answer(204)
        if p[-1] == "profile":
            return self.answer(200, {"user": {**ANA, "bio": "Grows things."}, "user_profile": {"bio": "Grows things."}})
        if p == ["users", "@me", "channels"]:
            return self.answer(200, {"id": DM, "type": 1, "recipients": [ANA], "last_message_id": channels[DM][-1]["id"]})
        return self.answer(204)

    def do_GET(self): self.do("GET")
    def do_POST(self): self.do("POST")
    def do_PUT(self): self.do("PUT")
    def do_PATCH(self): self.do("PATCH")
    def do_DELETE(self): self.do("DELETE")


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, address):
        # A client that goes away in the middle is no fault of the server's.
        if not isinstance(sys.exc_info()[1], (ConnectionError, OSError)):
            super().handle_error(request, address)


if __name__ == "__main__":
    port = int(sys.argv[1])
    log_file = open(sys.argv[2], "w")
    BASE, WS = f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}"
    fill()
    Server(("127.0.0.1", port), Handler).serve_forever()
