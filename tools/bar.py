#!/usr/bin/env python3
"""Runs a built krew.exe on Windows against tools/fake_discord.py and tries the bar that it draws itself, with a real mouse and real keys.

    tools/bar.py path/to/krew.exe [FOLDER FOR PICTURES [PART ...]]

It takes the mouse, the keyboard and the screen while it runs, so it is only for a Windows that nobody sits at (it wants KREW_TEST_MACHINE=1).
Parts: look names hits move edges large pages snap menu press typing whole native teams contrast touch taskbar sizes screens cost close; all of them when none is named.
"""
import ctypes, os, re, subprocess, sys, threading, time
from ctypes import wintypes as w

if os.environ.get("KREW_TEST_MACHINE") != "1":
    sys.exit("tools/bar.py takes the mouse and the keyboard: only on a machine for tests, with KREW_TEST_MACHINE=1")
ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
import tray as t
from tray import check, user32
from PIL import ImageGrab, ImageStat

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

dwm = ctypes.WinDLL("dwmapi")
BAR, KNOB = 32, 46
HT = {1: "client", 2: "caption", 8: "minimise", 9: "maximise", 10: "left", 11: "right", 12: "top", 13: "top left", 14: "top right", 15: "bottom", 16: "bottom left", 17: "bottom right", 20: "close"}
VK = {"win": 0x5B, "alt": 0x12, "space": 0x20, "esc": 0x1B, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "ctrl": 0x11, "shift": 0x10, "comma": 0xBC, "f11": 0x7A, "a": 0x41, "back": 0x08}


def until(what, seconds):
    """A Windows without a graphics card draws a large window in half a second: only what never comes is wrong."""
    return t.until(what, seconds * 4)


class MOUSE(ctypes.Structure): _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]
class KEY(ctypes.Structure): _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]
class EITHER(ctypes.Union): _fields_ = [("mi", MOUSE), ("ki", KEY)]
class INPUT(ctypes.Structure): _fields_ = [("type", w.DWORD), ("u", EITHER)]


def send(*items):
    a = (INPUT * len(items))(*items)
    assert user32.SendInput(len(items), a, ctypes.sizeof(INPUT)) == len(items), "SendInput was refused"


def go(x, y):
    """The real mouse to a place on the screens, counted as Windows counts them."""
    x0, y0, wide, high = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
    send(INPUT(0, EITHER(mi=MOUSE(int((x - x0) * 65536 / wide + 65536 / wide / 2), int((y - y0) * 65536 / high + 65536 / high / 2), 0, 0xC001, 0, 0))))
    time.sleep(0.02)


def button(flag): send(INPUT(0, EITHER(mi=MOUSE(0, 0, 0, flag, 0, 0)))); time.sleep(0.03)
def down(): button(2)
def up(): button(4)


def click(x, y, times=1, right=False):
    go(x, y); time.sleep(0.08)
    for _ in range(times):
        button(8 if right else 2); button(16 if right else 4)


def drag(x, y, x2, y2, steps=12, drop=True):
    go(x, y); time.sleep(0.05); down(); time.sleep(0.05)
    for i in range(1, steps + 1): go(x + (x2 - x) * i / steps, y + (y2 - y) * i / steps)
    time.sleep(0.12)
    if drop: up(); time.sleep(0.25)


def keys(*names):
    send(*[INPUT(1, EITHER(ki=KEY(VK[n], 0, 1 if n in ("win", "left", "up", "right", "down") else 0, 0, 0))) for n in names])
    time.sleep(0.05)
    send(*[INPUT(1, EITHER(ki=KEY(VK[n], 0, 2 | (1 if n in ("win", "left", "up", "right", "down") else 0), 0, 0))) for n in reversed(names)])
    time.sleep(0.1)


class MONITORINFO(ctypes.Structure): _fields_ = [("cb", w.DWORD), ("all", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


def four(r): return (r.left, r.top, r.right, r.bottom)


class Window:
    def __init__(self, hwnd): self.h = hwnd
    @property
    def rect(self): r = w.RECT(); user32.GetWindowRect(self.h, ctypes.byref(r)); return four(r)
    @property
    def seen(self):
        """What one sees of it: without the edges that only the mouse feels."""
        r = w.RECT(); dwm.DwmGetWindowAttribute(w.HWND(self.h), 9, ctypes.byref(r), 16); return four(r)
    @property
    def inside(self):
        r, p = w.RECT(), w.POINT(0, 0); user32.GetClientRect(self.h, ctypes.byref(r)); user32.ClientToScreen(w.HWND(self.h), ctypes.byref(p)); return (p.x, p.y, p.x + r.right, p.y + r.bottom)
    @property
    def screen(self):
        user32.MonitorFromWindow.restype = w.HANDLE; m = MONITORINFO(cb=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(w.HANDLE(user32.MonitorFromWindow(w.HWND(self.h), 2)), ctypes.byref(m)); return four(m.all), four(m.work)
    @property
    def k(self): return user32.GetDpiForWindow(self.h) / 96
    @property
    def frame(self): d = user32.GetDpiForWindow(self.h); return user32.GetSystemMetricsForDpi(33, d) + user32.GetSystemMetricsForDpi(92, d)
    large = property(lambda s: bool(user32.IsZoomed(s.h)))
    small = property(lambda s: bool(user32.IsIconic(s.h)))
    def hit(self, x, y): return HT.get(user32.SendMessageW(self.h, 0x84, 0, (int(y) & 0xFFFF) << 16 | int(x) & 0xFFFF), "?")
    def at(self, x, y):
        """A place in points, from the left (or from the right, if below 0) and the top of what is in it, on the screen."""
        a = self.inside; return ((a[2] if x < 0 else a[0]) + x * self.k, a[1] + y * self.k)
    def knob(self, n): return self.at(-KNOB * (3 - n) + KNOB / 2, BAR / 2)
    def bare(self): return self.at(300, BAR / 2)
    def place(self, x, y, wide, high):
        if self.large: user32.ShowWindow(self.h, 9)
        area = self.screen[1]; x = max(area[0], min(x, area[2] - int(wide)))
        user32.SetWindowPos(self.h, None, x, y, int(wide), int(high), 0x14); time.sleep(0.3); self.still(); return self.rect
    def still(self):
        """Until it is drawn as it is now: two pictures alike, one after the other."""
        last, end = None, time.time() + 6
        while time.time() < end:
            now = self.shot(box=self.seen).tobytes()
            if now == last: break
            last = now; time.sleep(0.25)
    def shot(self, name=None, box=None):
        im = ImageGrab.grab(box or self.seen, all_screens=True)
        if name: im.save(os.path.join(t.shots, f"bar-{name}.png"))
        return im


def moved(a, b, dx=0, dy=0, by=2): return all(abs(p + d - q) <= by for p, q, d in zip(a, b, (dx, dy, dx, dy)))
def close_to(a, b, by=1): return all(abs(p - q) <= by for p, q in zip(a, b))
def menu_there(): return user32.FindWindowW("#32768", None) and user32.IsWindowVisible(user32.FindWindowW("#32768", None))


def names_in(hwnd):
    """The buttons that a screen reader finds, with their places."""
    ps = f"""Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes; $r=[Windows.Automation.AutomationElement]::FromHandle([IntPtr]{hwnd});
$r.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)|%{{ $c=$_.Current; $b=$c.BoundingRectangle; "$($c.ControlType.ProgrammaticName)|$($c.Name)|$($b.X)|$($b.Y)|$($b.Width)|$($b.Height)" }}"""
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60).stdout
    return [(p[0], p[1], tuple(float(x.replace(",", ".")) for x in p[2:6])) for p in (l.split("|") for l in out.splitlines()) if len(p) == 6 and re.fullmatch(r"[-\d.,]+", "".join(p[2:]))]


def part_look(k, run):
    f, r, i = k.frame, k.rect, k.inside
    check("look: what is in the window begins at its very top, and its other edges are Windows' own", i[1] == r[1] and i[0] - r[0] == f and r[2] - i[2] == f and r[3] - i[3] == f, (r, i, f))
    style = user32.GetWindowLongW(k.h, -16) & 0xFFFFFFFF
    check("look: it is a window with a title and thick edges for Windows, so that it is snapped, moved and shadowed as any", style & 0x00CF0000 == 0x00CF0000, hex(style))
    s = k.seen; go(s[0] + 500, s[1] + 300); time.sleep(0.4)
    k.shot("active", (s[0] - 24, s[1] - 24, s[2] + 24, s[3] + 24))


def part_names(k, run):
    got = names_in(k.h); named = {n: b for _, n, b in got}
    for n, name in enumerate(("Minimize", "Restore" if k.large else "Maximize", "Close")):
        x, y = k.knob(n); b = named.get(name)
        check(f"names: a screen reader finds “{name}” where it is", b and b[0] <= x <= b[0] + b[2] and b[1] <= y <= b[1] + b[3], (b, (x, y)))


def part_hits(k, run):
    r, i, f = k.rect, k.inside, k.frame; mid = (r[1] + r[3]) // 2
    want = {"minimise": k.knob(0), "maximise": k.knob(1), "close": k.knob(2), "caption": k.bare(), "client": k.at(300, 200), "top": (r[0] + 400, r[1]), "top left": (r[0] + 2, r[1] + 1), "top right": (r[2] - 3, r[1] + 1),
            "left": (r[0] + 1, mid), "right": (r[2] - 2, mid), "bottom": (r[0] + 400, r[3] - 2), "bottom left": (r[0] + 2, r[3] - 2), "bottom right": (r[2] - 3, r[3] - 3)}
    for name, (x, y) in want.items(): check(f"hits: Windows is told “{name}”", k.hit(x, y) == name, (k.hit(x, y), x, y))
    check("hits: the arrow back takes the mouse itself", k.hit(*k.at(24, 16)) == "client", k.hit(*k.at(24, 16)))
    check("hits: the last line of the bar moves it, the first below does not", k.hit(*k.at(300, BAR - 1)) == "caption" and k.hit(*k.at(300, BAR + 1)) == "client")


def part_move(k, run):
    a = k.place(200, 120, 1240 * k.k, 800 * k.k); x, y = k.bare(); drag(x, y, x + 130, y + 70)
    check("move: it goes with the mouse by an empty place of its bar, as large as before", moved(a, k.rect, 130, 70), (a, k.rect))
    b = k.rect; x, y = k.at(24, 16); drag(x, y, x + 60, y + 40)
    check("move: but not by the arrows", k.rect == b, (b, k.rect))


def part_edges(k, run):
    for name, (dx, dy) in {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1), "top left": (-1, -1), "top right": (1, -1), "bottom left": (-1, 1), "bottom right": (1, 1)}.items():
        a = k.place(260, 160, 1100 * k.k, 700 * k.k); mx, my = (a[0] + a[2]) // 2, (a[1] + a[3]) // 2
        x, y = a[0] + 3 if dx < 0 else a[2] - 4 if dx else mx, a[1] + 1 if dy < 0 else a[3] - 4 if dy else my
        check(f"edges: “{name}” is there for the mouse", k.hit(x, y) == name, k.hit(x, y))
        drag(x, y, x + dx * 40, y + dy * 40); b = k.rect
        want = (a[0] - 40 * (dx < 0), a[1] - 40 * (dy < 0), a[2] + 40 * (dx > 0), a[3] + 40 * (dy > 0))
        check(f"edges: pulled at “{name}” only that side moves", close_to(want, b, 2), (a, want, b))
    a = k.place(260, 160, 1100 * k.k, 700 * k.k); drag(a[2] - 3, a[3] - 3, a[0] + 100, a[1] + 100); i = k.inside
    check("edges: it does not get smaller than 760 by 512", close_to((760 * k.k, 512 * k.k), (i[2] - i[0], i[3] - i[1]), 2), i)
    # No white edge while it grows: every picture of the screen in that time is dark where the window is.
    a = k.place(260, 160, 900 * k.k, 600 * k.k); bright, over = [], threading.Event()
    def watch():
        while not over.is_set():
            s = k.seen; im = k.shot(box=(s[2] - 30, s[1] + 60, s[2] - 2, s[3] - 40)); px = im.convert("L").getextrema(); bright.append(sum(im.convert("L").histogram()[200:]) / (im.width * im.height))
    w1 = threading.Thread(target=watch); w1.start(); drag(a[2] - 3, a[3] - 3, a[2] + 500, a[3] + 200, steps=40); over.set(); w1.join()
    check(f"edges: no white edge while it is pulled larger ({len(bright)} pictures)", bright and max(bright) < 0.1, max(bright or [1]))


def full(k): i = k.inside; return close_to(i, k.screen[1], 0)


def part_large(k, run):
    a = k.place(200, 120, 1240 * k.k, 800 * k.k)
    def on(what, act, there=None):
        act(); check(f"large: {what} makes it large", until(lambda: k.large, 2)); time.sleep(0.3); k.still(); check(f"large: {what}: it fills the screen but for the taskbar, and nothing is cut off", full(k), (k.inside, k.screen[1]))
    def off(what, act):
        act(); check(f"large: {what} puts it back", until(lambda: not k.large, 2)); time.sleep(0.3); k.still(); check(f"large: {what}: exactly where it was", k.rect == a, (a, k.rect))
    on("a double click", lambda: click(*k.bare(), times=2)); k.shot("large"); part_names(k, run)
    top = k.at(-1, 0)
    check("large: “Close” reaches into the corner of the screen", k.hit(top[0], top[1]) == "close", k.hit(top[0], top[1]))
    off("a double click", lambda: click(*k.bare(), times=2))
    on("its button", lambda: click(*k.knob(1))); off("its button", lambda: click(*k.knob(1)))
    click(*k.knob(0)); check("large: minimised by its button", until(lambda: k.small, 2)); time.sleep(0.4)
    user32.ShowWindow(k.h, 9); check("large: back from there exactly where it was", until(lambda: not k.small and k.rect == a, 2), (a, k.rect))
    front(k); on("its button again", lambda: click(*k.knob(1))); click(*k.knob(0)); until(lambda: k.small, 2); user32.ShowWindow(k.h, 9)
    check("large: minimised while large it comes back large", until(lambda: k.large, 2)); time.sleep(0.4); check("large: and fills the screen", full(k), (k.inside, k.screen[1]))
    front(k); x, y = k.bare(); drag(x, y, x + 60, y + 200)
    check("large: pulled down by the bar it is as large as before, under the mouse", not k.large and close_to((k.rect[2] - k.rect[0], k.rect[3] - k.rect[1]), (a[2] - a[0], a[3] - a[1])) and k.rect[0] < x + 60 < k.rect[2] and 0 < y + 200 - k.rect[1] < 60 * k.k, (a, k.rect, (x, y)))


def part_pages(k, run):
    """Every page of the settings in a window as large as the screen, for the eye: there they have two columns."""
    front(k); k.place(200, 120, 1240 * k.k, 800 * k.k); click(*k.bare(), times=2); until(lambda: k.large, 2); time.sleep(0.6); keys("ctrl", "comma"); time.sleep(1.2)
    i = k.inside; w, h = (i[2] - i[0]) / k.k, (i[3] - i[1]) / k.k - BAR
    check("pages: the window is large enough for two columns", w >= 1700, w)
    wide = min(max(w * 0.71, 1240), 1480); high = min(max(h - 100, 680), h - 40, 1040)
    for n in range(7): click(*k.at((w - wide) / 2 + 120, BAR + (h - high) / 2 + 66 + 38 * n + 18)); time.sleep(0.7); k.shot(f"page{n}")
    click(*k.at((w - wide) / 2 + 120, BAR + (h - high) / 2 + 66 + 18)); time.sleep(0.4)      # the settings open where they were last
    keys("esc"); time.sleep(0.4); click(*k.bare(), times=2); time.sleep(0.6)


def part_snap(k, run):
    a = k.place(200, 120, 1240 * k.k, 800 * k.k); front(k); area = k.screen[1]; half = (area[0] + area[2]) // 2
    keys("win", "left"); time.sleep(1.0); keys("esc"); time.sleep(0.4); s = k.seen
    least = int(760 * k.k) + 2 * k.frame
    check("snap: Win and left puts it at the left half", s[0] == area[0] and s[1] == area[1] and s[3] == area[3] and (abs(s[2] - half) <= 2 or half < least), (s, area))
    k.shot("snapped"); front(k); keys("win", "right"); time.sleep(0.9); keys("esc")
    front(k); keys("win", "right"); time.sleep(0.9); keys("esc"); s = k.seen
    check("snap: Win and right puts it at the right half", abs(s[2] - area[2]) <= 1 and s[1] == area[1], (s, area))
    k.place(*a[:2], a[2] - a[0], a[3] - a[1]); front(k); keys("win", "up"); check("snap: Win and up makes it large", until(lambda: k.large, 2)); time.sleep(0.4)
    keys("win", "down"); check("snap: Win and down puts it back", until(lambda: not k.large, 2)); time.sleep(0.4)
    k.place(*a[:2], a[2] - a[0], a[3] - a[1]); x, y = k.bare(); drag(x, y, x + 200, area[1]); check("snap: pulled to the upper edge of the screen it gets large", until(lambda: k.large, 2)); time.sleep(0.4)
    k.place(*a[:2], a[2] - a[0], a[3] - a[1]); x, y = k.bare(); drag(x, y, area[0], y + 200, steps=25); time.sleep(0.6); keys("esc"); s = k.seen
    check("snap: pulled to the left edge it takes that half", s[0] == area[0] and s[3] == area[3], (s, area))
    k.place(*a[:2], a[2] - a[0], a[3] - a[1]); front(k); go(*k.at(300, 300)); time.sleep(0.4); x, y = k.knob(1); box = (int(x - 60 * k.k), int(y + 40 * k.k), int(x + 40 * k.k), int(y + 90 * k.k))
    light = lambda: ImageStat.Stat(k.shot(box=box).convert("L")).mean[0]; dark = light(); go(x, y); came = until(lambda: light() > dark + 60, 4); time.sleep(0.6)
    k.shot("layouts", (k.seen[2] - 700, k.seen[1] - 20, min(k.seen[2] + 300, k.screen[0][2]), k.seen[1] + 500)); check("snap: the ways to arrange windows come over its button", came, (dark, light())); go(*k.at(300, 300)); time.sleep(0.8); keys("esc")


def front(k):
    if user32.GetForegroundWindow() != k.h: x, y = k.bare(); click(x, y); time.sleep(0.6)
    return user32.GetForegroundWindow() == k.h


def part_menu(k, run):
    a = k.place(200, 120, 1240 * k.k, 800 * k.k); check("menu: a click on the bar gives it the keyboard", front(k))
    x, y = k.bare(); click(x, y, right=True); check("menu: the right button opens the window's menu", until(menu_there, 2)); time.sleep(0.3)
    k.shot("menu", (a[0], a[1], a[0] + 700, a[1] + 400)); keys("esc"); check("menu: Esc closes it", until(lambda: not menu_there(), 2))
    keys("alt", "space"); check("menu: so do Alt and the space bar", until(menu_there, 2)); k.shot("menu2", (a[0], a[1], a[0] + 700, a[1] + 400)); keys("esc"); until(lambda: not menu_there(), 2); time.sleep(0.2)
    x, y = k.knob(0); box = (int(x - 16 * k.k), int(y), int(x - 14 * k.k), int(y) + 2); go(*k.at(300, 300)); time.sleep(0.3); was = k.shot(box=box).getpixel((0, 0)); go(x, y); check("menu: and one Esc is enough: the buttons light up again", until(lambda: k.shot(box=box).getpixel((0, 0)) != was, 1.5), was); go(*k.at(300, 300))
    check("menu: it was not moved by any of that", k.rect == a and not k.large, (a, k.rect))


def part_press(k, run):
    k.place(200, 120, 1240 * k.k, 800 * k.k); front(k); go(*k.at(300, 300)); time.sleep(0.3)
    def spot(n): x, y = k.knob(n); return k.shot(box=(int(x - 16 * k.k), int(y - 10 * k.k), int(x - 13 * k.k), int(y + 10 * k.k))).convert("RGB").getpixel((1, 5))
    rest = [spot(n) for n in range(3)]
    for n, name in enumerate(("minimise", "maximise", "close")):
        go(*k.knob(n)); over = until(lambda: (lambda c: c if c != rest[n] else None)(spot(n)), 1.5)
        check(f"press: “{name}” lights up under the mouse", over, (rest[n], spot(n))); k.shot(f"over{n}")
        if n == 2: check("press: and “close” in blood red", over and over[0] > 120 and over[1] < 60 and over[2] < 80, over); k.shot("red", (k.seen[2] - 420, k.seen[1], k.seen[2], k.seen[1] + 90))
        down(); held = until(lambda: (lambda c: c if c != over else None)(spot(n)), 1.0); check(f"press: “{name}” shows that it is held", held, (over, spot(n)))
        go(*k.at(300, 300)); up(); time.sleep(0.4)
        keys("ctrl"); check(f"press: let go beside “{name}” nothing happens", not k.small and not k.large and user32.IsWindowVisible(k.h) and until(lambda: spot(n) == rest[n], 1.5), (rest[n], spot(n)))
    go(*k.knob(2)); until(lambda: spot(2) != rest[2], 1); go(k.rect[2] + 60, k.rect[1] + 60); check("press: outside of the window none stays lit", until(lambda: spot(2) == rest[2], 1.5), spot(2))


def part_typing(k, run):
    """Who writes, makes the window large and writes on, has not lost the place."""
    k.place(200, 120, 1240 * k.k, 800 * k.k); front(k); click(*k.at(600, 132)); time.sleep(0.5); keys("a"); time.sleep(0.5)
    field = lambda: k.shot(box=tuple(int(v) for v in (*k.at(400, 118), *k.at(560, 148)))).convert("L").point(lambda v: 255 if v > 190 else 0)
    one = ImageStat.Stat(field()).sum[0]; click(*k.knob(1)); until(lambda: k.large, 2); k.still(); click(*k.knob(1)); until(lambda: not k.large, 2); k.still()
    x, y = k.knob(2); go(x, y); down(); go(*k.at(300, 300)); up(); time.sleep(0.4); keys("a"); keys("a"); keys("a"); time.sleep(0.8); more = ImageStat.Stat(field()).sum[0]; k.shot("typing")
    check("typing: what is typed after the buttons of the bar were used still goes where it went before", more > one * 2, (one, more)); [keys("back") for _ in range(4)]; keys("esc")


def counts(run):
    """How often Krew built its window, in each of the last few seconds that it tells about."""
    return [int(n) for n in re.findall(r"counted in \d+ ms: woke \d+, laid out \d+, drew (\d+)", open(os.path.join(run.home, "said.txt"), encoding="utf-8", errors="replace").read())]


def part_whole(k, run):
    a = k.place(200, 120, 1240 * k.k, 800 * k.k)
    for large in (False, True):
        front(k); what = "large, " if large else ""
        if large: click(*k.knob(1)); until(lambda: k.large, 2); time.sleep(0.5)
        b = k.rect; keys("f11"); check(f"whole: {what}the whole screen is all its", until(lambda: close_to(k.inside, k.screen[0], 0), 3), (k.inside, k.screen[0])); time.sleep(0.6); k.shot(f"whole{int(large)}", k.screen[0])
        s = k.screen[0]; check(f"whole: {what}and nothing of the bar is left", k.hit(s[2] - 5, s[1] + 5) == "client" and k.hit(s[0] + 700, s[1] + 5) == "client", (k.hit(s[2] - 5, s[1] + 5), k.hit(s[0] + 700, s[1] + 5)))
        keys("f11"); check(f"whole: {what}and back exactly", until(lambda: k.rect == b and k.large == large, 3), (b, k.rect, k.large)); time.sleep(0.5); check(f"whole: {what}with its bar", k.hit(*k.bare()) == "caption" and k.inside[1] == max(k.rect[1], k.screen[0][1]))
    check("whole: and it fills the screen but for the taskbar", full(k), (k.inside, k.screen[1])); click(*k.knob(1)); check("whole: and small again it is where it was", until(lambda: k.rect == a, 2), (a, k.rect))


def part_teams(k, run):
    """The look with a bar of its own, of 48: the three buttons stand in that one."""
    k.place(200, 120, 1240 * k.k, 830 * k.k); front(k); keys("ctrl", "comma"); time.sleep(1.0); click(*k.at(621, 201)); time.sleep(0.9); keys("esc"); time.sleep(0.8); go(*k.at(600, 400)); time.sleep(0.4); k.shot("teams")
    got = [k.hit(*k.at(x, y)) for x, y in ((-115, 40), (-69, 40), (-23, 40), (250, 40), (500, 24), (-160, 24), (300, 60))]
    check("teams: its bar moves the window, and its search and what stands at its right take the mouse", got == ["minimise", "maximise", "close", "caption", "client", "client", "client"], got)
    a = k.rect; click(*k.at(250, 24), times=2); check("teams: a double click makes it large", until(lambda: k.large, 2)); time.sleep(0.6); check("teams: and nothing is cut off", full(k), (k.inside, k.screen[1])); k.shot("teams-large"); click(*k.at(250, 24), times=2); check("teams: and back", until(lambda: k.rect == a, 2), (a, k.rect)); time.sleep(0.4)
    front(k); keys("ctrl", "comma"); time.sleep(1.0); click(*k.at(505, 201)); time.sleep(0.9); keys("esc"); time.sleep(0.8); k.shot("blood-again"); check("teams: back in the first look the bar is as before", k.hit(*k.bare()) == "caption" and k.hit(*k.at(300, 40)) == "client", (k.hit(*k.bare()), k.hit(*k.at(300, 40))))


class CONTRAST(ctypes.Structure): _fields_ = [("cb", w.UINT), ("flags", w.DWORD), ("scheme", w.LPWSTR)]


def part_contrast(k, run):
    k.place(200, 120, 1240 * k.k, 800 * k.k); c = CONTRAST(ctypes.sizeof(CONTRAST), 0, None); user32.SystemParametersInfoW(0x42, c.cb, ctypes.byref(c), 0); was = c.flags
    try: c.flags = was | 1; user32.SystemParametersInfoW(0x43, c.cb, ctypes.byref(c), 0); time.sleep(4); front(k); r, i = k.rect, k.inside; k.shot("contrast"); check("contrast: with high contrast the bar is still Krew's own and the only one", i[1] == r[1], (r, i)); part_hits(k, run)
    finally: c.flags = was & ~1; user32.SystemParametersInfoW(0x43, c.cb, ctypes.byref(c), 0); time.sleep(3)


def part_native(k, run):
    """The switch in Settings, Look; its place is that of a window of 1240 by 830."""
    a = k.place(200, 120, 1240 * k.k, 830 * k.k); front(k); keys("ctrl", "comma"); time.sleep(1.2); k.shot("settings"); flag = (999, 638)
    click(*k.at(*flag)); went = until(lambda: k.inside[1] - k.rect[1] >= 28 * k.k, 2); time.sleep(0.6); k.shot("native")
    check("native: the switch in Settings brings Windows' own title at once, and the window does not move", went and k.rect == a, (a, k.rect, k.inside)); check("native: and Krew's bar is gone", k.hit(*k.at(300, 4)) == "client", k.hit(*k.at(300, 4)))
    # The page is lower by one bar and smaller by the other, so the switch stands half of that higher in what is left.
    x, y = k.at(999, 623); click(x, y); back = until(lambda: k.inside[1] == k.rect[1], 2); time.sleep(0.5); k.shot("again")
    check("native: and gone again at once", back and k.rect == a, (k.rect, k.inside)); keys("esc"); time.sleep(0.4)


class TOUCH(ctypes.Structure):
    class INFO(ctypes.Structure):
        _fields_ = [("kind", ctypes.c_uint32), ("id", ctypes.c_uint32), ("frame", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("source", w.HANDLE), ("target", w.HWND), ("p", w.POINT), ("himetric", w.POINT), ("praw", w.POINT), ("hraw", w.POINT),
                    ("time", w.DWORD), ("history", ctypes.c_uint32), ("input", ctypes.c_int32), ("keys", w.DWORD), ("count", ctypes.c_uint64), ("change", ctypes.c_int)]
    _fields_ = [("info", INFO), ("flags", ctypes.c_uint32), ("mask", ctypes.c_uint32), ("contact", w.RECT), ("craw", w.RECT), ("turn", ctypes.c_uint32), ("press", ctypes.c_uint32)]


def finger(x, y, flags):
    c = TOUCH(mask=7, contact=w.RECT(int(x) - 2, int(y) - 2, int(x) + 2, int(y) + 2), turn=90, press=32000); c.info.kind, c.info.flags, c.info.p = 2, flags, w.POINT(int(x), int(y))
    ok = user32.InjectTouchInput(1, ctypes.byref(c)); time.sleep(0.03); return ok


def part_touch(k, run):
    if not user32.InitializeTouchInjection(2, 1): t.skip("touch", "this Windows makes up no finger"); return
    a = k.place(200, 120, 1240 * k.k, 800 * k.k); front(k); x, y = k.bare()
    if not finger(x, y, 0x10006): t.skip("touch", f"a finger was refused, {ctypes.get_last_error()}"); return
    for i in range(1, 16): finger(x + 8 * i, y + 6 * i, 0x20006)
    finger(x + 120, y + 90, 0x40000); time.sleep(0.6); check("touch: a finger moves it by the bar", moved(a, k.rect, 120, 90, 30) and k.rect != a, (a, k.rect))
    x, y = k.knob(1); finger(x, y, 0x10006); finger(x, y, 0x40000); check("touch: and makes it large by the button", until(lambda: k.large, 2)); time.sleep(0.5)
    if k.large: x, y = k.knob(1); finger(x, y, 0x10006); finger(x, y, 0x40000); check("touch: and small again", until(lambda: not k.large, 2))


class APPBARDATA(ctypes.Structure): _fields_ = [("cb", w.DWORD), ("h", w.HWND), ("msg", w.UINT), ("edge", w.UINT), ("rc", w.RECT), ("l", w.LPARAM)]


def part_taskbar(k, run):
    user32.FindWindowW.restype = w.HWND; bar = user32.FindWindowW("Shell_TrayWnd", None); d = APPBARDATA(cb=ctypes.sizeof(APPBARDATA), h=bar, l=1); k.place(200, 120, 1240 * k.k, 800 * k.k)
    t.shell32.SHAppBarMessage(10, ctypes.byref(d)); time.sleep(1.5)
    try:
        front(k); click(*k.knob(1)); until(lambda: k.large, 2); time.sleep(1.0); s, i = k.screen[0], k.inside
        check("taskbar: one that hides itself keeps one line of the screen", i == (s[0], s[1], s[2], s[3] - 1), (i, s)); r = w.RECT()
        go((s[0] + s[2]) / 2, s[3] - 1); time.sleep(0.2); go((s[0] + s[2]) / 2 + 5, s[3] - 1); up_ = until(lambda: user32.GetWindowRect(bar, ctypes.byref(r)) and r.top < s[3] - 20, 3)
        check("taskbar: and comes when the mouse is there", up_, four(r)); go(*k.at(300, 300))
    finally:
        d.l = 2; t.shell32.SHAppBarMessage(10, ctypes.byref(d)); time.sleep(1.2)
    check("taskbar: when it stays again, the window leaves it its place", until(lambda: full(k), 3), (k.inside, k.screen[1])); click(*k.knob(1)); until(lambda: not k.large, 2)


class PATHS(ctypes.Structure): _fields_ = [("b", ctypes.c_byte * 72)]


def scale_to(percent, x=0):
    """What Settings, Display, Scale does, for the screen where x is; there is no documented way. Gives what it is then."""
    n, m = ctypes.c_uint32(), ctypes.c_uint32(); user32.GetDisplayConfigBufferSizes(2, ctypes.byref(n), ctypes.byref(m)); paths, modes = (PATHS * n.value)(), (ctypes.c_byte * (64 * m.value))()
    user32.QueryDisplayConfig(2, ctypes.byref(n), paths, ctypes.byref(m), modes, None); steps = [100, 125, 150, 175, 200, 225, 250, 300, 350, 400, 450, 500]
    for p in list(paths)[:n.value]:
        raw = bytes(p); low, high, source = int.from_bytes(raw[0:4], "little"), int.from_bytes(raw[4:8], "little", signed=True), int.from_bytes(raw[8:12], "little")
        class GET(ctypes.Structure): _fields_ = [("type", ctypes.c_int), ("size", ctypes.c_uint32), ("low", ctypes.c_uint32), ("high", ctypes.c_int32), ("id", ctypes.c_uint32), ("least", ctypes.c_int32), ("now", ctypes.c_int32), ("most", ctypes.c_int32)]
        class SET(ctypes.Structure): _fields_ = [("type", ctypes.c_int), ("size", ctypes.c_uint32), ("low", ctypes.c_uint32), ("high", ctypes.c_int32), ("id", ctypes.c_uint32), ("rel", ctypes.c_int32)]
        g = GET(-3, ctypes.sizeof(GET), low, high, source)
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(g)) == 0: q = SET(-4, ctypes.sizeof(SET), low, high, source, steps.index(percent) + g.least); r = user32.DisplayConfigSetDeviceInfo(ctypes.byref(q))
        if x == 0: break
        x -= 1
    time.sleep(2.5)


class DEVMODE(ctypes.Structure):
    _fields_ = [("name", ctypes.c_wchar * 32), ("v", w.WORD), ("dv", w.WORD), ("size", w.WORD), ("extra", w.WORD), ("fields", w.DWORD), ("pos", w.LONG * 2), ("turn", w.DWORD), ("fixed", w.DWORD), ("c", ctypes.c_short * 5), ("form", ctypes.c_wchar * 32),
                ("log", w.WORD), ("bits", w.DWORD), ("wide", w.DWORD), ("high", w.DWORD), ("flags", w.DWORD), ("freq", w.DWORD), ("rest", w.DWORD * 8)]


def screen_to(wide, high):
    d = DEVMODE(size=ctypes.sizeof(DEVMODE), fields=0x180000, wide=wide, high=high); r = user32.ChangeDisplaySettingsW(ctypes.byref(d), 0); time.sleep(1.5); return r == 0


def part_sizes(k, run):
    user32.ShowWindow(k.h, 9); at_first = (user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
    try:
        larger = screen_to(2560, 1600) or screen_to(2560, 1440); print("      the screen is", user32.GetSystemMetrics(0), "by", user32.GetSystemMetrics(1), flush=True)
        for percent in (125, 150, 200):
            scale_to(percent)
            if abs(k.k * 100 - percent) > 1: t.skip(f"sizes: {percent} %", f"Windows gives {k.k * 100:.0f} %"); continue
            print(f"      at {percent} %", flush=True)
            part_look(k, run); part_hits(k, run); part_move(k, run); part_large(k, run); part_press(k, run)
            k.place(60, 60, min(1240 * k.k, k.screen[1][2] - 80), min(800 * k.k, k.screen[1][3] - 80)); s = k.seen; go(*k.at(300, 300)); time.sleep(0.4); k.shot(f"at{percent}", (s[0], s[1], s[2], s[3]))
    finally: scale_to(100); screen_to(*at_first)
    k.place(200, 120, 1240, 800); part_look(k, run)


def part_screens(k, run):
    if user32.GetSystemMetrics(80) < 2: t.skip("screens: two of them", "this machine has one"); return
    all_ = []; user32.EnumDisplayMonitors(None, None, ctypes.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)(lambda m, d, r, l: all_.append(four(r[0])) or True), 0)
    other = next(r for r in all_ if r[0] or r[1])
    try:
        for percent in (100, 150):
            scale_to(percent, 1); k.place(200, 120, 1000, 700); front(k); x, y = k.bare(); drag(x, y, other[0] + 400, other[1] + 60, steps=40); time.sleep(0.6)
            check(f"screens: pulled to another one with {percent} % it is there", k.screen[0] == other and abs(k.k * 100 - percent) < 1, (k.rect, k.screen, k.k)); i, r = k.inside, k.rect; check("screens: and still begins at its top", i[1] == r[1])
            click(*k.knob(1)); until(lambda: k.large, 2); time.sleep(0.6); check("screens: large it fills that one", full(k), (k.inside, k.screen[1])); k.shot(f"other{percent}", k.screen[0]); click(*k.knob(1)); until(lambda: not k.large, 2); time.sleep(0.3)
            front(k); keys("win", "shift", "left"); time.sleep(0.8); check("screens: Win, Shift and left bring it to the first one", k.screen[0] != other, (k.rect, k.screen))
    finally: scale_to(100, 1)


def cycles(pid):
    t.kernel32.OpenProcess.restype = w.HANDLE; h = t.kernel32.OpenProcess(0x1000, False, pid); a = [w.FILETIME() for _ in range(4)]; t.kernel32.GetProcessTimes(w.HANDLE(h), *map(ctypes.byref, a)); t.kernel32.CloseHandle(h)
    return sum(x.dwHighDateTime << 32 | x.dwLowDateTime for x in a[2:]) / 1e7


def part_cost(k, run):
    """What the program itself works, and how often it builds its window, while the mouse goes to and fro over the empty bar."""
    k.place(200, 120, 1240 * k.k, 800 * k.k); front(k); got, drew = {}, {}
    for what, y in (("still", None), ("bar", 16), ("page", 200)):
        go(*k.at(300, 16)); time.sleep(1); had = len(counts(run)); a, b = cycles(run.p.pid), time.time(); n = 0
        while time.time() - b < 13:
            if y: go(*k.at(300 + n % 600, y - 8 + n // 600 % 2 * 14)); n += 7
            else: time.sleep(0.1)
        got[what] = (cycles(run.p.pid) - a) / (time.time() - b) * 100; drew[what] = counts(run)[had + 1:]
    print("      of one core: " + ", ".join(f"{n} {v:.2f} %" for n, v in got.items()) + f"; built in some seconds each: {drew}")
    # A few come when the mouse gets there, all in one second as a rule; what counts is that they do not go on.
    check("cost: the mouse over the empty bar builds nothing, and over the page it does", drew["bar"] and sum(drew["bar"]) <= sum(drew["still"]) + 4 and max(drew["page"] + [0]) > 3, drew)


def part_close(k, run):
    k.place(200, 120, 1240 * k.k, 800 * k.k); a = k.rect; front(k); click(*k.knob(2))
    check("close: it goes beside the clock, as before, and the program lives", until(lambda: not user32.IsWindowVisible(k.h), 3) and run.p.poll() is None and run.tray()); time.sleep(0.4)
    user32.PostMessageW(run.tray()["hwnd"], t.TRAY_CALL, 1, t.WM_LBUTTONUP); check("close: and comes back exactly where it was", until(lambda: user32.IsWindowVisible(k.h) and k.rect == a, 3), (a, k.rect)); time.sleep(0.4)
    front(k); go(*k.at(300, 300)); time.sleep(0.4); x, y = k.knob(2); im = k.shot(box=(int(x - 16 * k.k), int(y - 10 * k.k), int(x - 13 * k.k), int(y))).convert("RGB").getpixel((1, 3)); check("close: and its button is not lit then", im[0] < 100, im)


ORDER = ["look", "names", "hits", "move", "edges", "large", "pages", "snap", "menu", "press", "typing", "whole", "native", "teams", "contrast", "touch", "taskbar", "cost", "sizes", "screens", "close"]


def known():
    """What Windows' functions take and give."""
    for n, a, r in (("MonitorFromWindow", [w.HWND, w.DWORD], w.HANDLE), ("GetMonitorInfoW", [w.HANDLE, ctypes.c_void_p], w.BOOL), ("FindWindowW", [w.LPCWSTR, w.LPCWSTR], w.HWND), ("GetForegroundWindow", [], w.HWND), ("ClientToScreen", [w.HWND, ctypes.c_void_p], w.BOOL)):
        f = getattr(user32, n); f.argtypes, f.restype = a, r


def main():
    known()
    port, log = t.free_port(), os.path.join(t.work.name, "server.log"); server = subprocess.Popen([sys.executable, os.path.join(t.here, "fake_discord.py"), str(port), log, *(["spanish"] if sys.argv[3:] == ["pages"] else [])])  # alone it is seen in the longer language
    run = t.Run("bar", port)
    try:
        until(lambda: t.socket.socket().connect_ex(("127.0.0.1", port)) == 0, 10); run.launch(); m = run.open_main(20); check("start: the window is there", m, run.said_text())
        if not m: return
        k = Window(m["hwnd"]); until(lambda: t.signed_in(log), 10); time.sleep(2); keys("esc")
        for name in sys.argv[3:] or ORDER:
            began = time.time()
            try: globals()["part_" + name](k, run)
            except Exception as e:
                import traceback; check(f"{name}: the test goes to its end", False, traceback.format_exc()[-900:])
            finally: up()
            check(f"{name}: the program still runs", run.p.poll() is None, run.said_text()); print(f"      {name}: {time.time() - began:.1f} s", flush=True)
            if run.p.poll() is not None: break
    finally:
        run.stop(); server.kill(); server.wait(); print(f"{len(t.failed)} wrong, {len(t.skipped)} skipped; pictures in {t.shots}", flush=True); os._exit(1 if t.failed else 0)


if __name__ == "__main__":
    main()
