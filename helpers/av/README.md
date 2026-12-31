# krew-av

The program beside `krew` for calls, screen shares, and the videos and sounds in messages. `krew`
starts it when it is needed and talks to it in lines of JSON; [PROTOCOL.md](PROTOCOL.md) has them all.
On Windows it is `krew-av.exe`, with `libdave.dll` beside it.

## Building

On Linux:

    ./build.sh OUTDIR          # leaves OUTDIR/krew-av and OUTDIR/libdave.so, which belong together

It needs a C++20 compiler, curl, and these libraries with their headers: opus, libpulse, libpipewire,
FFmpeg (avformat, avcodec, swscale, swresample, avutil), libsodium, OpenSSL's libcrypto, libcurl with
WebSockets, libsystemd, webrtc-audio-processing 1, rnnoise. Discord's libdave (MIT) is fetched once,
with its checksum checked, into `third_party/`; its licences are in `third_party/libdave/licenses` and
must go along with `libdave.so`. `third_party/` and `.build/` can be deleted at any time.

For Windows 10 1903 or newer, cross-built on Linux with llvm-mingw 20261215 (UCRT, x86-64):

    tools/release/windows-libs.sh        # builds the static libraries into .libs/windows/out and fetches libdave
    helpers/av/build-windows.sh OUTDIR   # leaves OUTDIR/krew-av.exe and OUTDIR/libdave.dll

`windows-libs.sh` needs the packages of `tools/release/windows-packages.sh` and builds llvm-mingw into
`.libs/llvm-mingw` unless `LLVM_MINGW` names one already unpacked. `build-windows.sh` takes `LLVM_MINGW`,
`AV_LIBS` and `AV_DAVE` to use other places. `krew-av.exe` is linked statically except for Windows'
own DLLs and `libdave.dll`; it uses FFmpeg, dav1d, OpenH264, curl with Schannel and WebSockets, opus,
libsodium, OpenSSL's libcrypto, RNNoise and WebRTC's audio processing. It needs no PulseAudio, PipeWire,
portal or systemd.

`KREW_AV_LOG=1` makes it say what it does on its error output. Tokens and keys are never in there.

## How it is put together

| `src/` | |
|---|---|
| `main`, `os` | reads commands, keeps time, ends when its input or its parent does; what differs in sockets, files and waiting |
| `doubled` | finds out whether a watched stream carries the call's voices too |
| `congestion` | how fast a share may send, and sending evenly |
| `call`, `rtp`, `voice`, `dave` | a call: gateway, packets, one person's voice, end-to-end encryption |
| `encoder`, `card`, `scale` | what turns pictures into what goes over the line; pictures that stay on the graphics card; one good scaling on the processor |
| `video`, `camera`, `screen`, `pattern`, `screens` | decoding what is watched, encoding what is shown; the made-up camera is shared; `screens` lists what can be shared and keeps the panel's small live pictures |
| `play`, `web`, `film` | the player; all its reading goes through libcurl; pictures handed to `krew` in a file on Linux and named shared memory on Windows |
| `sound`, `pulse`, `ogg` | microphone, mixing, chimes, recordings; `pulse` is Linux, while Windows uses WASAPI in `src/win/sound.cpp` with the same `pulse` interface |
| `sandbox` | no new privileges and (Landlock) no files but those it needs on Linux; a job object, mitigations and a fixed DLL search on Windows |

| `src/win/` | |
|---|---|
| `sound.cpp` | WASAPI, behind the same `namespace pulse` as `pulse.cpp` |
| `camera.cpp` | Media Foundation cameras |
| `screen.cpp` | Windows.Graphics.Capture for the display or window the panel listed |
| `shrink.cpp`, `shrink.hlsl` | leaves captured pictures on the card, scales them there and turns them into NV12; `shrink.py` compiles the shaders into `shrink_shaders.inc` |
| `screens.cpp` | the list of screens and windows and their small pictures; minimised windows are left out |
| `sandbox.cpp` | the Windows sandbox |
| `os.cpp`, `win.hpp` | UTF-8 and UTF-16, COM, sockets, waiting, files and the other shared parts |

A share leaves the line free (`congestion`): it goes by how long packets wait on the way, told by the quickest one of each tenth of
a second, because a full line makes all packets late and a busy computer only some. Pictures leave evenly, voice before them, and the
encoder leaves pictures out when too much waits. `test/line_sim.cpp` tries this in made-up time; `test/line_check.py BINARY FOLDER`
measures the whole helper on a made-up narrow line, also with a busy processor (`--cases busy5,pause5,...`).

FFmpeg opens nothing by itself: no files, no playlists, no other addresses. Calls are only made to
`wss://`, and to `ws://` on this machine.

## Pictures out

A `Share` (`video.hpp`) takes the pictures of one source, scales them once and encodes them; what comes out goes to `Send`.
Nothing goes through memory that need not:

    screen.cpp ── whole picture on the card (AV_PIX_FMT_D3D11, BGRA)
       └─ Share ── CardScaler (card.hpp): Lanczos in linear light, NV12 ── open_card_encoder: NVENC, AMF, Media Foundation
                └─ fetch() ── Scaler (scale.hpp): bicubic ─────────────── open_soft_encoder: x264 or OpenH264

- **Several at once.** A captured picture is whole and may be handed to as many `Share`s as one likes: each scales it to its own size
  on the card and has an encoder of its own. A picture is only read, and goes back to its pool when the last one lets go of it.
  `f->hw_frames_ctx` tells that one lies on a card; whoever needs its pixels calls `fetch()`.
- **An encoder alone** takes `EncoderPlan` (codec, size, pictures and bits a second, the card's frames) and gives whole pictures to
  `Out`. `encode()` answers false when it broke: open another one. `rate()` may be called at any time; NVENC takes it with the next
  picture, AMF and Media Foundation have to be opened again for it and so do it in larger and rarer steps. `by_time()` false means that
  it shares its bits out by `plan.fps`; when pictures come more slowly, give it that much more.
- **When a card fails**, in the middle too, the processor goes on with the next picture; the card gets two more chances, ten seconds
  apart. On a computer without a usable card everything goes the lower way.
- **Which codec** goes out is the server's word (opcodes 4 and 14): the first of ours that everybody else in the call takes. AV1 and
  H265 are announced for one's own screen once the card has shown that it encodes them (`card_codecs`), and when those who watch ask for a
  key picture on and on, H264 is used for the rest of that share.
- **Pictures that stand still** are repeated until that makes them no sharper, a second at most, then once a second.
- **Too few bits.** `Yield` follows how coarse the encoder had to be. "Smooth" makes the picture smaller, "Clear" leaves pictures out.

### How many bits

`share_natural_rate` is 6 Mbit/s for 1280x720 at 30 and grows with the pixels and with the 0.7th power of the pictures a second. Above
8 Mbit/s nothing is sent unless Discord's server allows it, and the line decides below that. Measured with `test/quality.py`: a game in
motion on a 1440p screen, judged at 1440p (VMAF), OpenH264:

| Mbit/s | 2 | 3 | 4 | 5 | 6 | 8 | 11 |
|---|---|---|---|---|---|---|---|
| 720p30 | 32 | 42 | 50 | 57 | 63 | 72 | 79 |
| 720p60 | 24 | 33 | 42 | 48 | 54 | 63 | 72 |
| 1080p30 | 25 | 33 | 40 | 48 | 54 | 63 | 73 |
| 1080p60 | 18 | 23 | 29 | 36 | 43 | 54 | 65 |

With few bits the smaller picture is the better one, which is why "Smooth" gives way in size.

## Testing

On Linux:

    test/run.sh                # everything, about half a minute
    test/run.sh camera sounds  # only these
    test/run.sh asan           # with sanitizers, and fuzzing; about a minute
    test/run.sh asan fuzz      # only the fuzzing

`test/server.py` stands in for Discord's voice servers and `test/mls.py` for its part in the
encryption groups; the real libdave is on both ends. Sound, screen and camera are made up: the tests
bring their own D-Bus, PipeWire and PulseAudio, and never reach the desktop's. They need Python 3,
the `ffmpeg` program, PipeWire with WirePlumber, `pactl`, `pacat` and `dbus-daemon`; the voice gate and
echo checks also want the sounds of `alsa-utils`, and pass with a word about it without them.

On Windows:

    python helpers/av/test/check.py krew-av.exe build/av-test

The checks that need Linux's own desktop (`sound_server`, `screen_and_its_sound`, `real_cameras`) are
left out there. The others use made-up sound devices; screen sharing and the panel's list use windows
of the test's own (`test/window.py`, through `KREW_AV_TEST_WINDOW`), never the desktop's. As `test/README.md` says,
they need Python 3.13, `ffmpeg` and `ffprobe` on the path, and `libdave.dll` beside `krew-av.exe`;
the voice checks need ffmpeg's `flite` filter, and pass with a word about it without them. The
`stream_sound` check plays sines of its own on two real outputs, at most 0.01 loud. Name them, each by a
part of its name, in `KREW_AV_TEST_OUTPUT` and `KREW_AV_TEST_OTHER_OUTPUT`; without them it is skipped.
`others_stay_loud` opens the system's own microphone and output, so it runs only with `KREW_TEST_MACHINE=1`, on a machine made for tests.
`.github/workflows/windows-sound.yml` runs all of these on GitHub, on two made-up sound cards, for every branch named `try/…`.

`test/quality.py` judges scalers and encoders with made-up scenes (`test/picture.cpp`), and `test/packets.cpp` packs real streams and takes
them apart again. Both are built by hand against the helper's objects; their first lines say how to use them.

`test/card_sim.cpp` says what sharing costs on one graphics card, and how long a window takes that draws beside it: build with `AV_CARD_SIM=1`, on
Windows. The AMD graphics in a Ryzen 7 7700X, three sizes of 1280x720 at 60 made of 2560x1440: 90 % busy and 40 pictures a second each with a scaler that
worked out its weights for every pixel, and a window's picture took 16 ms; now 59 a second and 6 ms, where 4.6 is what it takes alone.

With `KREW_AV_TEST=1` `KREW_AV_NO_CARD=1` keeps everything off the graphics card, `KREW_AV_CARD_BREAKS=N` breaks its encoder after N
pictures, `KREW_AV_ENCODER` names the one to use (`h264_nvenc`, `openh264`, …) and `KREW_AV_NO_DECODE=AV1,H265` is somebody who cannot
take those.

With `KREW_AV_TEST=1` the program takes made-up devices (`tone:440`, `quiet:`, `raw:/file`, …) and
plays from `http://` too.

## Not done

- Never run against the real Discord; what it does there is from the documentation only.
- Sends in one size at a time. Tried are an NVIDIA card (RTX 4070) and AMD's graphics in a Ryzen 7 7700X, with H264 and H265; AV1 on AMD and Media Foundation are built in and untried.
- On Linux the processor scales and encodes. AV1 and H265 were never sent to another program than this one.
- On Linux, screens that a compositor offers only as GPU memory (dmabuf) cannot be shared.
- On Windows, the helper lists screens and windows itself; the tests capture only windows they make,
  and nobody has yet shared a desktop or a window against Discord in a real call. The helper's tests use
  made-up sound devices and cameras. A window that is minimised, a tool window or hidden from capture is
  left out of the list; windows are named by their version resource's FileDescription when they have one.
- With sound on Windows, a shared window sends the sound of its program and the programs it started. A
  shared screen sends the sound of programs playing on the output Krew uses or the default console
  and multimedia outputs; never Krew itself, the programs that started it, or a program
  that plays calls (Discord in all versions, Vesktop, Legcord, ArmCord, WebCord, another copy of Krew). A program that plays on a heard output and on
  a virtual cable at once is sent whole, because process loopback cannot tell its outputs apart. A
  program tree that holds a program playing only on an output the person does not listen with is not
  taken whole: the clean smaller trees of its players are taken instead, and what cannot be separated
  is left out. On Linux only streams on the chosen output or the default sink are taken (a virtual
  sink chosen as the output counts), those of the same programs are left out too, and there is no
  window source.
- A priority speaker does not make the others softer. One camera or screen for each call at a time.
- libdave 1.3.0 crashes on some empty fields inside encryption messages. Empty messages are kept
  from it; a member of the same call could still craft one that ends the helper.
