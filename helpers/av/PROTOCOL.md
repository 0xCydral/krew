# krew-av

`krew-av` (on Windows `krew-av.exe`) is the program beside `krew` that handles sound and
moving pictures: calls, screen shares, and the videos and sounds in messages. It is separate so that
`krew` stays small, gets its memory back when a call ends, and does not fall over a broken video a
stranger sent.

`krew` starts it when it is first needed, writes one JSON object per line to its standard input and
reads one per line from its standard output. It ends when its input closes, after leaving every call.
Snowflakes are strings, both ways. Unknown commands and fields are ignored.

## Commands

| `do` | fields | |
|---|---|---|
| `call` | `id`, `kind` (`voice`/`stream`), `endpoint`, `server`, `channel`, `user`, `session`, `token`, `group`, `own`, `rate`, `direct_known` | Joins. `rate` is the bitrate of the channel, which our voice gets; without it 64000. `id` is ours to choose. `group` is the number of the encryption group (the channel, or for a stream its `rtc_server_id` less one). `own` is true for the user's own stream. `endpoint` may carry `ws://` in tests; otherwise it is a host for `wss://`. The same `id` again moves the call to the new server. `direct_known` (optional) is what the program remembered about who is who: `[{member, user, ok}]`, Overlan member number and Discord user id. |
| `hang` | `id` | Leaves. |
| `mute` / `deaf` | `on` | The microphone / everything heard. |
| `volume` | `user`, `stream`, `to` | 0 to 200 percent, for one person: their voice, or with `stream` true the sound of the screen they show. |
| `input` | `device`, `gain`, `gate`, `noise`, `echo`, `open`, `hold` | `device` is "" for the system's own; `gain` and `gate` 0–100 (`gate` 0: automatic); `noise` is how it is taken out, `strong`, `gentle` or `off` (without it `clean` true or false means `strong` or `off`); `echo` switches echo removal; `open` true: all is sent, and `gate` does not count; `hold` true: only while `talk` is on. |
| `output` | `device`, `gain` | |
| `talk` | `on` | For `hold`. |
| `devices` | | Answered by `devices`. |
| `camera` | `id`, `on`, `device`, `w`, `h`, `fps` | |
| `screens` | `on`, `w`, `h` | The panel's list of screens and windows, with a small picture of each not larger than `w` x `h`. With `on` true the list is looked at once a second and each picture is renewed every two seconds; with `on` false, or when the helper ends, all the pictures go dark. No `screens` with `on` true for five minutes: it stops by itself. |
| `screen` | `id`, `on`, `source`, `w`, `h`, `fps`, `sound`, `clear` | Shares one of the sources of `screens`. On Windows `source` is needed: one of its ids; without it, or when it is gone, the answer is `sharing` with `is` false and `why` "Nothing was chosen." or "That window is not there any more.". On Linux `source` is ignored and the desktop's portal asks. `w` 0: as large as the source is, at most 3840x2160, even. When the line has too few bits for what moves, pictures get smaller; with `clear` true they stay as sharp and fewer are sent. A second `screen` with `on` true for the same `id` and another `source` changes the source while live: the stream goes on, `sharing` stays true, a key frame goes at once, and the picture's size may change. When the first picture of the new source has been sent, `sharing` with `is` true is sent again (with no `why`). If the new source cannot be opened, the old source keeps running and `sharing` with `is` true and a `why` says why; a running share never ends because a change failed. |
| `look` | `id`, `user`, `on`, `w`, `h` | Whether, and how large, that person's video is shown. Off by default. With the user's own number: what they show themselves. |
| `play` | `id`, `url`, `at`, `loop`, `quiet`, `film`, `w`, `h` | Plays a file from the web. `film` false: sound only. |
| `hold` | `id`, `on` | Pause. |
| `seek` | `id`, `to` | Seconds. |
| `loud` | `id`, `to` | 0–100. |
| `stop` | `id` | |
| `try` | `what` (`hear`, `play`, `stop`) | The user hears themselves as others would. `hear` takes in what is said, muted or not, and no call gets it meanwhile; `play` plays it back, which happens by itself after 10 seconds; `stop` ends it. |
| `record` | `path` | Records the microphone into an Ogg Opus file. `path` must be under `$XDG_RUNTIME_DIR`, `/tmp` or `~/.cache/krew` on Linux, or under the system's temporary folder (`%TEMP%`, `%TMP%` or `%SystemRoot%\Temp`) on Windows: the helper can write nowhere else. |
| `recorded` | `keep` | Ends that. |
| `sound` | `url`, `gain` | Plays a short sound once (soundboard). |
| `even` | `on` | Whether everybody's voice in a call is brought to about the same loudness, before `volume`. Off at the start. |
| `chime` | `what` (`join`, `leave`, `mute`, `unmute`, `ring`, `off`, `message`, `live`) | Made up on the spot, no files. `ring` goes on until `off`. `message` is for something meant for the user, `live` for somebody showing their screen in the call. |
| `seen` | `key` | The last picture of `key` has been taken; the next may be told. |
| `direct_limits` | `most`, `relay`, `sound` | For screens shared directly: at most `most` Mbit/s for all who watch together (0: what the line has), and whether what goes through Overlan's server may be as much as between two members (`relay` false: 8 Mbit/s for each, 20 together). `sound`: kbit/s of the screen's sound, 64 to 448, 320 as it comes. |
| `direct_who` | `id`, `member`, `user`, `ok` | The answer to `direct_ask` for that stream call: is that Overlan member really that Discord user? Remembered for this helper's life; the program keeps it across starts and passes it in `direct_known`. |

## Events

| `on` | fields | |
|---|---|---|
| `hello` | `version` | First of all. |
| `call` | `id`, `state` (`joining`, `up`, `again`, `ended`), `secure`, `why`, `code` | `secure`: end-to-end encrypted. `ended` with `why` in plain words and Discord's close code or 0. |
| `ping` | `id`, `ms` | Every few seconds. |
| `talk` | `id`, `user`, `is` | Whether that person speaks, including the user's own microphone. |
| `video` | `id`, `user`, `is`, `w`, `h` | Whether that person has a camera or stream to look at. |
| `sharing` | `id`, `what` (`camera`, `screen`), `is`, `why` | The user's own; off also when the desktop ended it. Sent with `is` true again after a source change (empty `why` when it worked, or why not while the old source runs on). |
| `screens` | `asks`, `items` | With `asks` true the system itself asks (Linux) and `items` is empty. Otherwise `items` is the list of `{id, kind, name, app, w, h}`: `kind` is `screen` or `window`; `id` is `m:<number>` or `w:<number>` and is good only while the source is there; `name` is the window's title, or "Screen 1"; `app` is the program's name for people ("Microsoft Edge", else the executable's name without its ending), empty for screens; `w`, `h` its size. Screens come first, from left to right, then windows, those used last first, 24 items at most together. Sent again whenever the list changes. |
| `film` | `key`, `path`, `size` | Where the pictures of `key` are: `call:<id>:<user>`, `play:<id>` or `pick:<id>` for a source of `screens`. On Linux and macOS `path` is a file; on Windows it is the name of a shared memory object. Sent before the first `frame`, and again when they move. |
| `frame` | `key`, `w`, `h` | A new picture. Not sent again for this `key` before `seen`. |
| `dark` | `key` | No more pictures. |
| `time` | `id`, `at`, `of`, `held` | A player's place, four times a second and at each change. |
| `end` | `id`, `why` | A player is done; `why` is empty unless it failed. |
| `level` | `to` | The microphone's loudness 0–100, ten times a second, while recording, trying the microphone or in a call. |
| `try` | `what` (`plays`, `over`), `secs`, `heard` | `plays`: what was said is played back, so long. `over`: the microphone is the calls' again; `heard` false if nothing of it would have been sent. |
| `voices` | `id`, `all` | `all` is `{"<user>": 0..100, ...}`, how loud each of the others in that call is right now as heard before the person's own loudness for them: smoothed (fast up, slower down), ten times a second while somebody in that call speaks, then once with every value 0 when it is quiet, and nothing at all while quiet. Normal speech is about 40 to 70. Voice calls only, not a stream (`kind` `stream`). |
| `encoder` | `name`, `card` | What turns a share's pictures into H264, H265 or AV1 now, as `h264_nvenc` or `openh264`; `card` when it is the graphics card. Said at the start of a share and when it changes. |
| `note` | `text` | While something is shown: what that costs, in English, some lines every ten seconds, each with the time of day. Names of graphics cards and encoders, and numbers; nothing about people, windows or programs. `krew` keeps them in `share.txt`. |
| `echo` | `id`, `user` | The sound of the stream `id`, shown by `user`, carries the call's voices a second time (others' or the person's own). Said at most once for each stream watched, some seconds after somebody spoke. Nothing is changed in the sound. |
| `recorded` | `path`, `secs`, `wave` | `wave`: base64 of up to 256 bytes of loudness, as Discord wants it. |
| `devices` | `inputs`, `outputs`, `cameras` | Each a list of `{id, name}`. |
| `trouble` | `text` | Something to tell the user. |
| `direct` | `id`, `overlan`, `secure`, `sharing`, `peers`, `watches`, `viewers` | A call's direct side ([DIRECT.md](DIRECT.md)): when it changes, and once a second while pictures come directly. `overlan`: the Overlan service answered with our address. `secure`: the call is up with its end-to-end key. `peers` is who was heard over Overlan in this call: `{member, name, user, ok, sharing, path, rtt, loss}`, `ok` when the user said that this Overlan member is that Discord user. `watches`, for each person looked at: `{user, way, why, sound}`, `sound` whether that comes directly as well, `way` being `direct`, `trying` or `discord`, `why` in English and for the log, and while there is a line `{w, h, fps, rtt, loss, held, kbit, pictures, freezes, frozen}`. `viewers`, who watches ours directly: `{user, on, rtt, loss, kbit, queue, again}`. Times in milliseconds, loss in percent. |
| `direct_ask` | `id`, `member`, `overlan`, `user` | Once for each Overlan member and Discord user: "AkiraRub in Overlan says to be NAME. Is that right?" Ask the user and answer with `direct_who`. |

## Pictures

On Linux and macOS, `path` is a file under `$XDG_RUNTIME_DIR` (0600, removed at the end) to be mapped. On
Windows it is the name of a named shared memory object,
`Local\krew-av-<pid>-<n>-<16 random hex digits>`, made with `CreateFileMappingW(INVALID_HANDLE_VALUE,
<only this user>, PAGE_READWRITE, ...)`; an existing name is an error and the helper keeps the mapping
for as long as it keeps a file on Linux. In JSON the two backslashes are written as `\\`. `krew` opens
the name with `OpenFileMappingW(FILE_MAP_READ)`, maps it, and takes its size from `VirtualQuery`. What is
inside is the same everywhere, little-endian:

| offset | |
|---|---|
| 0 | `u32` magic `0x46434256` ("VBCF") |
| 4 | `u32` which of the two pictures is the newest, 0 or 1 |
| 8 | `u32` w, `u32` h of picture 0; at 16 the same of picture 1 |
| 24 | `u64` where picture 0 starts; at 32 where picture 1 starts |
| 64… | RGBA, 8 bits each, opaque, rows without gaps |

The helper only writes the picture that is not the newest, and only after `seen` (or before the first
`frame`), so what `krew` reads never changes under it. A `film` event with a new `path` follows when
a picture outgrows the file or memory. Pictures are scaled down to what `look`/`play` asked for, never up,
with an even width and height and the shape kept. A source of `screens` is a film with the key
`pick:<id>`, not larger than the `w` x `h` of the last `screens` command and renewed every two seconds;
its picture and its mapping go away with `dark` when the source leaves the list, when `screens` goes
false, or when the helper ends. Titles and pictures of windows are never written to a log or a file
except the small pictures in shared memory for the panel.

With `KREW_AV_TEST=1`, `screens` lists only the window of `KREW_AV_TEST_WINDOW` (and more of
them, comma separated), and never a screen or another window; without it, the list is empty.
