#!/usr/bin/env python3
"""The update button from end to end, on a Windows made for tests: an installed Krew fetches the setup of a newer one from tools/fake_discord.py,
which says of it what GitHub would, and is replaced by it.

    KREW_TEST_MACHINE=1 tools/renew.py OLD-setup.exe NEW-setup.exe NEW_VERSION FOLDER_FOR_PICTURES

It installs Krew for this user, takes the mouse, and leaves nothing behind: only for a machine that is there for tests."""
import hashlib, json, os, shutil, subprocess, sys, time, winreg

if os.environ.get("KREW_TEST_MACHINE") != "1": sys.exit("tools/renew.py installs Krew and takes the mouse: only on a machine for tests, with KREW_TEST_MACHINE=1")
old, new, version, shots = sys.argv[1:5]
place = os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Krew"); exe = os.path.join(place, "krew.exe")
fresh = os.path.join(os.environ["LOCALAPPDATA"], "krew", "fresh")
sys.argv = [sys.argv[0], exe, shots]
import bar as b
from PIL import ImageChops
t, check, until = b.t, b.check, b.until


def listed():
    for l in ("Krew", "krew"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{l}") as k: return winreg.QueryValueEx(k, "DisplayVersion")[0]
        except OSError: pass


def running(): return {int(l.split('","')[1]) for l in subprocess.run(["tasklist", "/fi", "imagename eq krew.exe", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout.splitlines() if l.startswith('"krew.exe"')}


def print_of(path): return hashlib.sha256(open(path, "rb").read()).hexdigest()


def chip(k):
    """The picture of the word about a newer Krew, at the foot of the list, and its middle."""
    i = k.inside; x, y = i[0] + 212 * k.k, i[3] - 90 * k.k
    return k.shot(box=(int(x - 118 * k.k), int(y - 13 * k.k), int(x + 90 * k.k), int(y + 13 * k.k))).convert("L"), (x, y)


def alike(p, q): return p.size == q.size and sum(ImageChops.difference(p, q).histogram()[24:]) < 12


def main():
    port, log, said = t.free_port(), os.path.join(t.work.name, "server.log"), os.path.join(t.work.name, "release.json")
    def release(path, **other):
        with open(said + ".new", "w") as f: json.dump({"tag": "v" + version, "name": f"Krew-{version}-setup.exe", "file": path, "size": os.path.getsize(path), "digest": "sha256:" + print_of(path), **other}, f)
        os.replace(said + ".new", said)
    ours = {"KREW_TEST_SERVER": f"127.0.0.1:{port}", "KREW_TEST_TRAY": f"renew-{os.getpid()}", "KREW_TOKEN": "test-token", "KREW_AV_TEST": "1"}
    # The setup opens Krew again with the user's own surroundings, not with those of the Krew that started it.
    user = winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment")
    server = subprocess.Popen([sys.executable, os.path.join(t.here, "fake_discord.py"), str(port), log], env={**os.environ, "KREW_TEST_RELEASE": said})
    try:
        b.known(); until(lambda: t.socket.socket().connect_ex(("127.0.0.1", port)) == 0, 10)
        for k, v in ours.items(): winreg.SetValueEx(user, k, 0, winreg.REG_SZ, v)
        release(new, digest="sha256:" + "ab" * 32)
        check("the older one is installed", subprocess.run([old, "/S"], timeout=120).returncode == 0 and os.path.exists(exe)); first, was = listed(), print_of(exe)
        check("and is another than the newer one", first and first != version, first)
        p = subprocess.Popen([exe], env={**os.environ, **ours}, cwd=t.work.name); m = until(lambda: (lambda x: x if x and x["visible"] else None)(t.main_window(p.pid)), 20)
        check("it runs", m); k = b.Window(m["hwnd"]); until(lambda: t.signed_in(log), 10); time.sleep(3); k.place(200, 120, 1240 * k.k, 800 * k.k); b.front(k); k.shot("offered")
        b.go(*k.at(600, 400)); time.sleep(0.6); offered = chip(k)[0]
        def press():
            b.click(*chip(k)[1]); b.go(*k.at(600, 400)); seen = until(lambda: not alike(chip(k)[0], offered), 5); check("a click on it begins", seen)
        def as_before(what):
            time.sleep(1); check(f"{what}: Krew goes on as it was", p.poll() is None and running() == {p.pid} and listed() == first and print_of(exe) == was, (p.poll(), running(), listed()))
            check(f"{what}: and the button is there again", until(lambda: alike(chip(k)[0], offered), 10)); k.shot(what.replace(" ", "-"))
        press(); time.sleep(3); as_before("tampered with"); check("tampered with: nothing of it stays", not os.path.isdir(fresh) or not os.listdir(fresh), os.path.isdir(fresh) and os.listdir(fresh))
        time.sleep(6); release(r"C:\Windows\System32\whoami.exe"); press(); time.sleep(3); as_before("a setup that fails")
        time.sleep(6); release(new); press(); began = time.time()
        # Against a server on this machine the program's client hands a file over whole, so how far it has come stands still at 0 here.
        time.sleep(0.6); k.shot("fetching")
        check("the older one ends", until(lambda: p.poll() is not None, 60)); gone = time.time()
        now = until(lambda: running() - {p.pid}, 60); check("a Krew opens by itself", now); back = time.time()
        m = now and until(lambda: (lambda x: x if x and x["visible"] else None)(t.main_window(min(now))), 20); check("with its window, as it had one", m)
        check("and it is the newer one", listed() == version and print_of(exe) != was, (listed(), version)); print(f"      fetched and unpacked in {gone - began:.1f} s, away for {back - gone:.1f} s", flush=True)
        if m:
            time.sleep(4); k = b.Window(m["hwnd"]); k.place(200, 120, 1240 * k.k, 800 * k.k); k.shot("newer"); check("it does not offer itself", not alike(chip(k)[0], offered)); check("it runs on", running() == now, running())
    finally:
        for k_ in ours:
            try: winreg.DeleteValue(user, k_)
            except OSError: pass
        subprocess.run([exe, "--quit"], timeout=20) if os.path.exists(exe) else None
        u = os.path.join(place, "uninstall.exe")
        if os.path.exists(u): subprocess.run([u, "/uninstall", "/S", "/REMOVESETTINGS"], timeout=90)
        subprocess.run(["taskkill", "/f", "/im", "krew.exe"], capture_output=True); server.kill(); server.wait()
    print(f"{len(t.failed)} wrong; pictures in {t.shots}", flush=True); os._exit(1 if t.failed else 0)


if __name__ == "__main__": main()
