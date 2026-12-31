#!/usr/bin/env python3
"""What Krew does while nobody touches it: quiet.py KREW FOLDER [CASE...] [--check], on Linux, and on Windows without --check.

For each case it says how often in ten seconds the window's thread woke, placed everything, built the window, and showed
it again with other pictures in it, and what the program's threads and
its helper took of a processor, with the threads that woke most. With --check it fails where that is more than LIMITS allows.
Discord, the voice servers, sound and screens are those of tools/calls.py: made up.
"""
import os, re, sys, threading, time

words = [w for w in sys.argv[1:] if w != "--check"]
check, here = "--check" in sys.argv, os.path.dirname(os.path.abspath(__file__))
sys.argv = [sys.argv[0], *words[:2]]
sys.path.insert(0, here)
import calls  # reads its two words

if calls.WINDOWS:
    sys.argv = [sys.argv[0]]
    import cost
HZ = 0 if calls.WINDOWS else os.sysconf("SC_CLK_TCK")
REST = 10
# How often the window may be built in ten seconds, and its thread wake. Every ten seconds it looks after itself, also out of sight.
LIMITS = {"still": (2, 8), "writing": (2, 8), "blur": (2, 8), "cover": (1, 30), "tray": (1, 8), "call": (3, 12), "callcover": (1, 32), "busy": (90, 320), "busyblur": (60, 250),
          "busycover": (1, 230), "talk": (4, 480), "talkgame": (4, 150), "talkcover": (1, 140), "watch": (4, 600), "direct": (4, 900), "large": (4, 600), "watchcover": (1, 60)}
ELSEWHERE = "2002"
SMOOTH = {"talk": 280, "watch": 280, "direct": 280}
IN = """
    wait 1200
    click 40 105
    wait 2500
"""
JOIN = """
    right 160 190
    wait 200
    pick Join the call
    wait 3000
    move 700 420
"""
# One's own screen, shown to somebody who looks at it.
SHOW = """
    click 212 704
    wait 2500
    key right
    wait 300
    key enter
    wait 5000
    move 700 620
"""
END = f"""
    wait 12000
    say begin
    rest {REST * 1000}
    say over
"""
PLAYS = {
    "still": IN + "blur\nfocus\nmove 700 420",
    "writing": IN + "click 700 760\nwait 300\nmove 700 420",
    "blur": IN + "move 700 420\nblur",
    "cover": IN + "blur\ndo cover",
    "tray": IN + "blur\ndo tray",
    "call": IN + JOIN,
    "callcover": IN + JOIN + "blur\ndo cover",
    "busy": IN + "blur\nfocus\nmove 700 420",
    "busyblur": IN + "move 700 420\nblur",
    "busycover": IN + "blur\ndo cover",
    "talk": IN + JOIN,
    "talkgame": IN + JOIN + "blur\ndo game",
    "talkcover": IN + JOIN + "blur\ndo cover",
    "watch": IN + JOIN + "pick Watch\nwait 2500\nmove 700 620",
    "direct": IN + JOIN + "pick Watch\nwait 9000\nmove 700 620",
    "large": IN + JOIN + "pick Watch\nwait 2500\nclick 660 170\nwait 900\nclick 660 300\nclick 660 300\nwait 1500\nmove 660 420\nblur",
    "own": IN + JOIN + SHOW,
    "ownwatch": IN + JOIN + "pick Watch\nwait 2500" + SHOW,
    "owncover": IN + JOIN + SHOW + "blur\ndo cover",
    "watchcover": IN + JOIN + "pick Watch\nwait 2500\nblur\ndo cover",
}


def used(pid):
    """{thread: (name, seconds of processor, times it slept and woke)}"""
    out = {}
    if calls.WINDOWS:
        modules = cost.modules_of(pid)
        return {t: (cost.thread_name(t, modules), u, n) for t, (u, n) in cost.threads_of({pid}).get(pid, {}).items()}
    try:
        for t in os.listdir(f"/proc/{pid}/task"):
            stat = open(f"/proc/{pid}/task/{t}/stat").read()
            name, rest = stat[stat.index("(") + 1:stat.rindex(")")], stat[stat.rindex(")") + 2:].split()
            woke = int(re.search(r"^voluntary_ctxt_switches:\s*(\d+)", open(f"/proc/{pid}/task/{t}/status").read(), re.M)[1])
            out[t] = (name, (int(rest[11]) + int(rest[12])) / HZ, woke)
    except OSError:
        pass
    return out


def between(a, b, seconds):
    rows = [(100 * (u - a.get(t, (0, 0, 0))[1]) / seconds, (n - a.get(t, (0, 0, 0))[2]) / seconds, name) for t, (name, u, n) in b.items()]
    rows.sort(key=lambda r: (-r[1], -r[0]))
    return sum(r[0] for r in rows), sum(r[1] for r in rows), rows


def chatter(r):
    """What servers say all the time and nobody looks at: twenty things a second, for people and a channel that are not on the page."""
    at = int((time.time() - 1420070400) * 1000) << 22
    try:
        for i in range(1200):
            who = {"id": str(1000100 + i % 40), "username": f"other{i % 40}", "global_name": None, "discriminator": "0", "avatar": None}
            if i % 4 == 0:
                r.event("TYPING_START", channel_id=ELSEWHERE, guild_id="2000", user_id=who["id"], timestamp=int(time.time()), member={"user": who, "roles": []})
            elif i % 4 == 2:
                r.event("MESSAGE_CREATE", id=str(at + (i << 22)), channel_id=ELSEWHERE, guild_id="2000", author=who, content=f"word {i}", timestamp="2026-01-01T00:00:00+00:00", type=0,
                        edited_timestamp=None, tts=False, mention_everyone=False, mentions=[], mention_roles=[], attachments=[], embeds=[], pinned=False, member={"roles": []})
            else:
                r.event("PRESENCE_UPDATE", guild_id="2000", user={"id": who["id"]}, status=("online", "idle")[i // 40 % 2], activities=[], client_status={})
            time.sleep(0.05)
    except OSError:
        pass


def run(case):
    from server import Server  # noqa: F401  (calls has set the path)
    talk, watch, own = case.startswith("talk"), case.startswith("watch") or case in ("large", "direct", "ownwatch"), case.startswith("own")
    got, net, fakes, mine = {}, None, [], {"input": "quiet:"}
    env = lambda i: {"KREW_AV_TEST_OVERLAN": fakes[i].path, "KREW_AV_TEST_OVERLAN_EVERY_MS": "100"} if fakes else {}
    if case == "direct":
        # As in calls.py: their screen comes over a made-up Overlan, and who they are has been said before.
        top = f"127.{20 + os.getpid() % 200}.60."
        net = calls.Net([top + "2", top + "1"], top)
        net.rate[0], net.rtt = 20e6, 0.08
        for n, who, i, j in ((1, "Me", 1, 0), (2, "AkiraRub", 0, 1)):
            fakes.append(calls.OverlanFake(state=calls.make_state((n, who, f"{top}{n}"), [{"id": 3 - n, "name": "Friend", "address": net.address(i, j), "online": True, "path": "direct", "rtt": 81, "loss": 0}])))
        mine["friends"] = [{"member": 2, "user": calls.ANA, "ok": True}]

    mine_key = f"guild:{calls.HALL}:{calls.ROOM}:{calls.ME}"

    def told(r, op, d):
        if op == 4:
            r.let_in(d)
        if op == 20:
            r.event("STREAM_CREATE", stream_key=d["stream_key"], rtc_server_id="900", rtc_channel_id=calls.ROOM, region="here", viewer_ids=[calls.ME], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=d["stream_key"], guild_id=None, token="tok-" + calls.ME, endpoint=r.voice.endpoint)

        if op == 18:
            r.event("STREAM_CREATE", stream_key=mine_key, rtc_server_id="910", rtc_channel_id=calls.ROOM, region="here", viewer_ids=[], paused=False)
            r.event("STREAM_SERVER_UPDATE", stream_key=mine_key, guild_id=None, token="tok-" + calls.ME, endpoint=r.voice.endpoint)

    def during(r):
        r.voice.groups.update({"900": 899, "910": 909})
        if "Join" in PLAYS[case]:
            calls.until(lambda: r.said(2))
            time.sleep(0.7)
            r.place(calls.ANA, self_stream=watch)
            if case == "direct":
                folder = os.path.join(r.home, "ana")
                os.makedirs(folder)
                ana = calls.Helper(calls.helper, folder, name="ana", mic="quiet:", env=env(1))
                r.others.append(ana)
                a = r.ana(who=ana)
            else:
                a = r.ana()
            a.do("input", device="tone:1000" if talk else "quiet:", gain=100, gate=1, clean=False, echo=False, hold=False)
            if watch:
                r.ana("900", group="899", kind="stream", id="mine", own=True, who=a)
                a.do("screen", id="mine", on=True, source=r.shown(), w=1280, h=720, fps=30, sound=False)
        if own:
            got["live"] = calls.until(lambda: "910" in r.voice.rooms and calls.ME in r.voice.rooms["910"].conns, 25)
            r.ana("910", group="909", kind="stream", id="theirs", who=a)
            a.do("look", id="theirs", user=calls.ME, on=True, w=1920, h=1080)
            r.event("STREAM_UPDATE", stream_key=mine_key, region="here", viewer_ids=[calls.ANA], paused=False)
        if case.startswith("busy"):
            threading.Thread(target=chatter, args=(r,), daemon=True).start()
        said = os.path.join(calls.shots, case + ".txt")
        calls.until(lambda: "begin" in open(said).read(), 40)
        time.sleep(0.5)
        kids = cost.children(r.p.pid) if calls.WINDOWS else [int(x) for x in os.popen(f"pgrep -P {r.p.pid}").read().split()]
        before, t0 = {p: used(p) for p in (r.p.pid, *kids)}, time.monotonic()
        time.sleep(REST - 1.5)
        seconds = time.monotonic() - t0
        got.update({p: between(before[p], used(p), seconds) for p in before})
        got["krew"] = r.p.pid
        if case == "direct": got["way"] = [v["on"] for e in a.all(since=0, on="direct")[-1:] for v in e["viewers"]]

    calls.Run(case, PLAYS[case] + END, told, ears=mine, extra_env=env(0)).go(during)
    for x in (net, *fakes):
        if x: x.close()
    if case == "direct" and got.pop("way", []) != [True]:
        return f"{case:10} WRONG: it did not come straight", True
    if not got.pop("live", True):
        return f"{case:10} WRONG: nothing was shown", True
    text = open(os.path.join(calls.shots, case + ".txt"), errors="replace").read()
    m = re.search(r"rest: drawn (\d+) times, woke (\d+), laid out (\d+)(?:, shown again (\d+))?", text)
    if not m or "krew" not in got or "not done" in text or "not there" in text:
        return f"{case:10} WRONG: {text[-300:]!r}", True
    drew, woke, laid, shown = (int(x or 0) for x in m.groups())
    if own: print(f"{case}: " + " | ".join(re.findall(r"encoding .*|\d+ pictures of .*|desktop sound.*|screen: .*", text)[-6:]))
    most = LIMITS.get(case)
    bad = bool(most) and (drew > most[0] or woke > most[1])
    # And it is as smooth as it was: thirty steps a second while somebody speaks, unless this computer cannot draw as fast, and every picture of a stream.
    bad = bad or case in SMOOTH and shown < SMOOTH[case]
    out = [f"{'WRONG' if bad else 'ok   '} {case:10} in {REST} s: woke {woke}, laid out {laid}, built {drew}, shown again {shown}"]
    for p, (share, wakes, rows) in ((k, v) for k, v in got.items() if k != "krew"):
        out.append(f"        {'krew' if p == got['krew'] else 'helper':7} {share:5.1f} % of a processor, {wakes:5.0f} wake-ups/s: " + ", ".join(f"{n} {w:.0f}/s {s:.1f} %" for s, w, n in rows[:5] if w > 0.5))
    return "\n".join(out), bad


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor
    cases = words[2:] or list(PLAYS)
    with ThreadPoolExecutor(int(os.environ.get("JOBS", 4))) as pool:
        done = list(pool.map(run, cases))
    print("\n".join(d[0] for d in done))
    sys.stdout.flush()
    os._exit(int(check and any(d[1] for d in done)))
