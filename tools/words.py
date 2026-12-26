"""Reads the texts in Krew's sources. `python tools/words.py` fails when a text has no Spanish, when the values in both differ, or when a text
is shown without going through the table (apps/krew/words/es.txt). `python tools/words.py --write` makes apps/krew/words/table.blood of it."""
import bisect, os, re, sys

TOP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(TOP, "apps", "krew")


class Text:
    """One literal: where it stands, what is in it, and in which function."""

    def __init__(self, file, line, start, end, body, parts, place, inside):
        self.file, self.line, self.start, self.end, self.body, self.parts, self.place, self.inside = file, line, start, end, body, parts, place, inside


def literals(src, at=0, end=None, inside=0):
    """Every string literal as (start, end, parts, depth): parts are texts and ("$", expression) in turn. Those within `${}` come too."""
    out, i, end = [], at, len(src) if end is None else end
    while i < end:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            i = src.find("\n", i)
            if i < 0:
                break
        elif c == "'" and re.match(r"'(\\.[^']*|[^'\\])'", src[i:i + 12]):
            i += re.match(r"'(\\.[^']*|[^'\\])'", src[i:i + 12]).end()
        elif c == '"':
            start, i, parts, now = i, i + 1, [], ""
            while src[i] != '"':
                if src[i] == "\\":
                    now += src[i:i + 2]
                    i += 2
                elif src.startswith("$$", i):
                    now += "$$"
                    i += 2
                elif src.startswith("${", i):
                    begin, depth, i = i + 2, 1, i + 2
                    while depth:
                        if src[i] == '"':
                            i = string_end(src, i)
                            continue
                        depth += {"{": 1, "}": -1}.get(src[i], 0)
                        i += 1
                    parts += [now, ("$", src[begin:i - 1])]
                    now = ""
                    out += literals(src, begin, i - 1, inside + 1)
                elif src[i] == "$" and re.match(r"[a-z_]", src[i + 1:i + 2]):
                    name = re.match(r"[A-Za-z_0-9]+", src[i + 1:]).group()
                    parts += [now, ("$", name)]
                    now = ""
                    i += 1 + len(name)
                else:
                    now += src[i]
                    i += 1
            i += 1
            parts.append(now)
            out.append((start, i, parts, inside))
        else:
            i += 1
    return out


def string_end(src, i):
    i += 1
    while src[i] != '"':
        if src[i] == "\\":
            i += 2
        elif src.startswith("${", i):
            depth, i = 1, i + 2
            while depth:
                if src[i] == '"':
                    i = string_end(src, i)
                    continue
                depth += {"{": 1, "}": -1}.get(src[i], 0)
                i += 1
        else:
            i += 1
    return i + 1


HEAD = re.compile(r"^(?:pub |priv )?(fn|const|test|struct|enum) +(\"[^\"]*\"|[A-Za-z_0-9.]+)", re.M)


def places(src):
    """Where each function, constant or test begins: (start, kind, name, its first line)."""
    out = []
    for m in HEAD.finditer(src):
        stop = src.find("\n", m.end())
        head = src[m.start():stop]
        out.append((m.start(), m.group(1), m.group(2), head))
    return out


def sources():
    for folder, _, names in os.walk(APP):
        for n in sorted(names):
            if n.endswith(".blood") and n != "package.blood":
                yield os.path.relpath(os.path.join(folder, n), APP).replace("\\", "/")


def read(name):
    with open(os.path.join(APP, name), encoding="utf-8", newline="") as f:
        return f.read()


# ---- which texts are keys ----

# Texts that are not Krew's to translate, each with why: (file, functions or constants, reason). "" stands for all of them.
APART = [
    ("demo/", "", "the made-up account: names and messages, as people write them"),
    ("discord/guise.blood", "", "what Discord is told, never shown"),
    ("discord/settings_proto.blood", "", "never shown"),
    ("over/emoji_data.blood", "EMOJI_GROUPS", "the names of emoji, as Discord has them"),
    ("main.blood", "", "the command line stays English"),
    ("blood/home.blood", "reads_like_blood", "words of a programming language"),
    ("text/flow.blood", "BLOOD_WORDS|KEYWORDS", "words of programming languages"),
    ("state/speech.blood", "ENGLISH|SPANISH", "words by which a language is told"),
    ("run.blood", r"SLIPS|open|show|Play\.next|App\.play_along", "log lines, the name of a window for the system, and the demo"),
    ("state/script.blood", "", "scripts of tests"),
    ("", r".*(_spot|_seen|\.spot_of)", "for tests: places by their English names"),
    ("discord/gate.blood", "session|identify|resume", "log lines"),
    ("discord/rest.blood", "request|parcel", "heads of requests"),
    ("door/web.blood", "browser_words|page_came|page_news|page_guise", "words of the browser"),
    ("door/quest.blood", "quest_script|quest_news|quest_said|page_stands", "words of the browser and of a script in it"),
    ("errands/hands.blood", "note_worker|newest|release_said", "what the system is told"),
    ("errands/fresh.blood", "brought|parcel_of", "names of headers and of files"),
    ("errands/running.blood", "", "names of Windows' functions"),
    ("errands/wire.blood", "agent", "how the program calls itself to Discord"),
    ("errands/media.blood", "", "names of pictures in memory"),
    ("text/spelling.blood", "looked_up", "a test's"),
    ("words/table.blood", "", "the table itself"),
]
# Texts put down in English by a task or a constant, which come into the language where they are shown: `a.t(name)`, `a.heard(why)`.
KEPT = [
    ("look/brush.blood", "SKINS"), ("look/bar.blood", "BAR_NAMES"), ("over/emoji_data.blood", "EMOJI_NAMES"), ("over/fields.blood", "BOARD_LOUD"),
    ("over/fill.blood", "SLOW|Form"), ("over/find.blood", r"HERE|App\.filter_asks|App\.find_refused"), ("over/hold.blood", "FILTERS|KINDS|DAYS"),
    ("over/lists.blood", "RECENT"), ("over/pages.blood", "PAGES|KEYS"), ("over/screens.blood", "FINENESS"), ("over/shelf.blood", "Shelf|Errand|SOMEONE|audit_words|slips_of"),
    ("over/stars.blood", "STARRED"), ("over/tray.blood", r"Lock\.why"), ("state/drafts.blood", "UNSENT_WHY"), ("state/forum.blood", r"App\.forum_refused"),
    ("state/update.blood", r"OPENS|NARROW|MUTES|App\.answer"), ("state/uploads.blood", r"App\.cancel_upload"), ("state/when.blood", "MONTHS|WEEK|relative"),
    ("talk/voice.blood", "TREATED|NOISES|A_SOUND|no_av"), ("talk/bots.blood", "entry_of"), ("words/lang.blood", "LANGUAGES"), ("discord/perms.blood", "RIGHTS"),
    ("discord/parse.blood", "presence_of"), ("discord/types.blood", r"Status\.label"), ("discord/gate.blood", "no_line|closed|talk|hear"),
    ("discord/rest.blood", "rest_worker|run_job|reason|read_reply"), ("door/remote.blood", ""), ("door/web.blood", ""), ("door/quest.blood", ""), ("errands/hands.blood", ""), ("errands/fresh.blood", "renew"), ("errands/speller.blood", ""),
]
# Not shown, wherever they stand.
SIGNS = re.compile(r"(?>Krew|Discord|Bot|bot|@silent|[A-Z]{2,}|\x00|[\s—·#%,_-]|\bms\b|\bmin\b|\b[skhd]\b|kB|Ctrl|Cmd|Esc|de\b)*+")


def prose(body):
    """Whether it is words for a person, and not a name in the program, a path or JSON."""
    b = body.replace("\x00", "")
    if not re.search(r"[A-Za-z]{2}", b) or b.startswith(("/", "http", "&", "?", "--")) or '\\"' in b or SIGNS.fullmatch(body):
        return False
    return bool(re.search(r"[A-Z][a-z]", b) or re.search(r"[a-z…] |[ ][a-z]", b))


def listed(rows, t):
    for row in rows:
        if (t.file == row[0] or row[0] == "" or row[0].endswith("/") and t.file.startswith(row[0])) and (row[1] == "" or re.fullmatch(row[1], t.place[2])):
            return True
    return False


def texts(name, src=None):
    src = read(name) if src is None else src
    heads = places(src)
    begins, ends = [h[0] for h in heads], [m.start() for m in re.finditer("\n", src)]
    out = []
    for start, end, parts, inside in literals(src):
        n = bisect.bisect_right(begins, start)
        place = heads[n - 1] if n else (0, "", "", "")
        body = "".join(p if isinstance(p, str) else "\x00" for p in parts)
        out.append(Text(name, bisect.bisect_left(ends, start) + 1, start, end, body, parts, place, inside))
    return out


# ---- the table ----

TABLE = os.path.join(APP, "words", "es.txt")
MADE = os.path.join(APP, "words", "table.blood")
SLOTS = 8192
CALL = re.compile(r"\.(t|tc|tv|tn)\(")
# What is said by these goes through the table in `App.say`.
SAID = re.compile(r"(\.(fail|say)\(|\.Do\(|(what|said): )$")

# Lines of the log, and what is only looked for.
LOGGED = re.compile(r"(\b(on|tap)\(mut v, |note_down\(log, |note\(home, |begin_notes\(home, |with_header\(|stamp\(|contains\()$")


def shut(src, i):
    """Behind the bracket that closes the one at `i`."""
    depth = 0
    while True:
        if src[i] == '"':
            i = string_end(src, i)
            continue
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return i


def arguments(src, i):
    """The spans of the arguments of the call whose bracket is at `i`."""
    end, out, at, depth = shut(src, i) - 1, [], i + 1, 0
    k = at
    while k < end:
        if src[k] == '"':
            k = string_end(src, k)
            continue
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(src[k], 0)
        if src[k] == "," and depth == 0:
            out.append((at, k))
            at = k + 1
        k += 1
    return out + [(at, end)]


def shape(key):
    return re.sub(r"\{[a-z_0-9]+\}", "\x00", key)


def gather():
    """Keys with where they stand; sentences put down with values in them; and what passes the table by."""
    keys, told, loose, every = {}, {}, [], set()
    for f in sources():
        if f.endswith("_tests.blood"):
            continue
        src = read(f)
        all_ = texts(f, src)
        for t in all_:
            # The table has the keys of Windows and Linux; a Mac's shortcuts stay as they are.
            t.body = t.body.replace("$CTRL", "Ctrl")
        spans = []
        # A word in capitals looks like a sign of the program, but not where it is drawn.
        loose += [(f, m.group()) for m in re.finditer(r'(say|cut|sign_word|width_of)\(mut v, "(?!KREW)[A-Z]{4,}"', src)]
        for m in CALL.finditer(src):
            args = arguments(src, m.end() - 1)
            pick = {"t": args[:1], "tc": args[1:2], "tv": args[:1], "tn": args[1:3]}[m.group(1)]
            spans += [(a, b, src[args[0][0]:args[0][1]].strip().strip('"') if m.group(1) == "tc" else "") for a, b in pick]
        for t in all_:
            every.add(shape(t.body))
            if t.place[1] == "test":
                continue
            where = f"{f}:{t.line}"
            before = src[max(0, t.start - 24):t.start]
            inside = [s for s in spans if s[0] <= t.start and t.end <= s[1]]
            if inside:
                if not re.search(r"(==|!=) $", before) and t.body:
                    if len(t.parts) > 1 and t.body.replace("\x00", "").strip():
                        loose.append((where, "values belong in {}: " + src[t.start:t.end]))
                    elif len(t.parts) == 1:
                        keys.setdefault((inside[0][2] + "|" if inside[0][2] else "") + t.body, where)
                continue
            if t.inside and not prose(t.body) or not prose(t.body) or listed(APART, t):
                continue
            if LOGGED.search(before) or len(t.parts) > 1 and t.place[2] == "slips_of":
                continue
            if listed(KEPT, t) or SAID.search(before):
                (told if len(t.parts) > 1 else keys).setdefault(shape(t.body) if len(t.parts) > 1 else t.body, where)
                continue
            loose.append((where, src[t.start:t.end]))
    # The two others that make sentences which are shown: what the desktop refuses and its menu, and the helper.
    desk = os.path.join(TOP, "pkg", "desk")
    for n in ("desk.blood", "child.blood"):
        with open(os.path.join(desk, n), encoding="utf-8") as g:
            src = g.read()
        for t in texts(n, src):
            if t.place[2] in ("tray_menu", "browser_note") and t.body or src[:t.start].endswith(".Cannot("):
                (told if len(t.parts) > 1 else keys).setdefault(t.body, "pkg/desk/" + n)
    for folder, _, names in os.walk(os.path.join(TOP, "helpers", "av", "src")):
        for n in (x for x in names if x.endswith((".cpp", ".hpp"))):
            with open(os.path.join(folder, n), encoding="utf-8") as g:
                for i, line in enumerate(g, 1):
                    for s in re.findall(r'(?<!L)"([A-Z][a-z]*\'?[a-z]* [^"]*\.)"', line.split(" // ")[0]):
                        keys.setdefault(s, f"helpers/av/src/{n}:{i}")
    return keys, told, loose, every


def table():
    """English to Spanish, and which of them are sentences made elsewhere (`~` before them)."""
    out, heard, last, twice = {}, [], None, []
    with open(TABLE, encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if line.startswith("    "):
                out[last] = line[4:]
            elif line and not line.startswith("# "):
                last = line.lstrip("~")
                if last in out:
                    twice.append(last)
                out[last] = ""
                if line.startswith("~"):
                    heard.append(last)
    return out, heard, twice


def mark(key):
    h = 0xCBF29CE484222325
    for b in raw(key).encode():
        h = (h ^ b) * 0x100000001B3 & (1 << 64) - 1
    return h ^ h >> 29


def raw(text):
    return text.replace("$$", "$").replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")


def made(out, heard):
    slots, names = [0] * SLOTS, list(out)
    for n, key in enumerate(names):
        i = mark(key) % SLOTS
        while slots[i]:
            i = (i + 1) % SLOTS
        slots[i] = n + 1
    lines = ["/// Krew's words in Spanish. Made by `tools/words.py --write` of `es.txt`: change them there.", "namespace krew", "",
             f"const WORD_SLOTS: u64 = {SLOTS}", "/// Where a key stands in `WORDS`, counted from 1, by its number.", f"const WORD_INDEX: [u16; {SLOTS}] = ["]
    lines += ["    " + ", ".join(map(str, slots[i:i + 32])) + "," for i in range(0, SLOTS, 32)]
    lines += ["]", f"const WORDS: [(str, str); {len(names)}] = ["] + [f'    ("{k}", "{out[k]}"),' for k in names] + ["]"]
    lines += ["/// Sentences that a task, the desktop or the helper puts down in English with values in them, the longest first.", f"const HEARD: [str; {len(heard)}] = ["]
    return "\n".join(lines + [f'    "{k}",' for k in sorted(heard, key=lambda k: (-len(shape(k)), k))] + ["]", ""])


def main():
    keys, told, loose, every = gather()
    out, heard, twice = table()
    wrong = [f"{w}: shown without t(): {s}" for w, s in loose] + [f"es.txt: twice: {k}" for k in twice]
    wrong += [f"{w}: no Spanish: {k}" for k, w in keys.items() if not out.get(k)]
    shapes = {shape(k) for k in heard}
    # What the helper says with a number or a reason in it.
    told.update({"The server answered \x00.": "web.cpp", "The connection failed: \x00.": "web.cpp", "Screen \x00": "screens.cpp"})
    wrong += [f"{w}: no Spanish (with ~): {k!r}" for k, w in told.items() if k not in shapes]
    for k, v in out.items():
        if sorted(re.findall(r"\{[a-z_0-9]+\}", k.split("|")[-1])) != sorted(re.findall(r"\{[a-z_0-9]+\}", v)):
            wrong.append(f"es.txt: other values: {k}")
        if v and k not in keys and shape(k) not in told and k != "During" and shape(k) not in every and k.split("|")[-1] not in every:
            wrong.append(f"es.txt: nobody says this any more: {k}")
    text = made(out, heard)
    if "--write" in sys.argv:
        with open(MADE, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        with open(MADE, encoding="utf-8") as f:
            if f.read().replace("\r\n", "\n") != text:
                wrong.append("table.blood is not what es.txt says: run tools/words.py --write")
    print("\n".join(wrong) if wrong else f"{len(out)} texts, all in Spanish")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
