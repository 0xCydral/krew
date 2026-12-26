# A shared screen straight from Krew to Krew

When two people in a call are also in the same [Overlan](PROTOCOL.md) network, the one who watches gets the
shared screen straight from the one who shares it. Discord's stream is always there; this is an extra, for
each viewer by themselves, and it gives way as soon as it is not the better of the two.

| The viewer | gets |
|---|---|
| has Krew, both are in the same Overlan network, the line is good enough | the direct stream |
| has Krew without Overlan, or the direct way fails or is worse | Discord's |
| uses Discord's own app | Discord's |

## Overlan, from outside

`overlan.cpp` asks the local service for its state (`get_state`, nothing else, ever) over its named pipe or
Unix socket, every 5 seconds during a call; every 30 when it is not there. It keeps the own address, and
of each member the number, name, address, whether they are online, the path and its quality. Chat, invitations
and addresses of the outside world are neither kept, shown nor logged. Another version, or anything
unexpected, reads as "not there". Only addresses of private networks are believed.

## Finding each other

One UDP socket, bound to the own Overlan address and to no other, only during a call. Its port is one of 16
(49800, 50824 and so on in steps of 1024). A fixed port will not do on Windows: its firewall asks the user about
every program that takes a port of its own choice, even with a rule that allows the whole network, and until they
answer it blocks. It does not ask about a port that Windows itself gives. So the helper takes ports from Windows
until it gets one of the 16, at most 1024 as a rule, which takes some milliseconds. Nothing of the firewall is
passed by: with no rule for the network only answers come in, and both sides greet.

A hello goes to every member online every 2 seconds: to all 16 ports until they have answered, then to theirs
alone; after five turns without an answer only every fifth. It holds what can be decoded, whether a screen is shared,
the Overlan numbers of sender and receiver, and the Discord user id, all of it sealed (XChaCha20-Poly1305).
In the voice call people only find each other, so that who shares knows whom it reaches; the stream call has
hellos of its own, and lines are made there alone. The key comes from the DAVE epoch authenticator of that call, which only the members of the call's MLS
group can compute, and which changes whenever somebody joins or leaves.

| Who | can |
|---|---|
| a member of the network who is not in the call | see that this PC runs Krew and is in a stream; not read a hello, make one, or send one on as their own |
| Discord | neither read nor make one: its servers do not have the authenticator |
| somebody who left the call | use the old key for 10 more seconds, no longer |
| somebody in the call | read the hellos, and claim to be another person in the call |

For the last one, the viewer is asked once: "AkiraRub in Overlan says to be NAME. Is that right?" Nothing is
shown directly before the answer is yes. The answer is kept by the Overlan member and the Discord id together;
the same number in another Overlan network counts as the same member. The one who shares does not have to
answer: whoever asks for the stream is in the call, and could watch it at Discord. A "no" from them refuses.

## The line

The viewer sends a join with half of an X25519 exchange, sealed like a hello; the answer holds the other half.
From then on each line has its own two keys, which nobody else has, not even others in the call. Each packet
is sealed (ChaCha20-Poly1305) with a counter, and taken once.

- UDP payload at most 1200 bytes, so 1228 with its IP and UDP heads. Overlan carries 1380, or 1232 on a
  narrower path.
- `Feed` gives the pictures of the one capture to a second encoder, for all direct viewers together:
  1440p60 up to 50 Mbit/s, 1080p60 to 30, 1080p30 to 18, by what the line has. Never larger than the screen. It is the
  graphics card's where that has one (README.md, "Pictures out"), and then AV1 or H265 at two thirds of the
  rate, when everybody it is for decodes that. No picture is encoded while 200 ms of them wait. The encoder
  goes three seconds after the last viewer.
- A picture is cut into pieces of 1148 bytes, whatever its codec. Above 2 % loss, 5 to 20 % parity comes with
  it (XOR over every n-th piece, so that a burst falls into different groups).
- `Congestion` sets the rate from the delay. A loss that is always there is taken for the line's own and does
  not hold the rate down; only what goes beyond it does. Voice goes first, as with Discord's stream.
- The viewer holds pictures back by 150 to 400 ms, as loss and round trip ask for, so that what is lost can be
  asked for up to three times. Pictures come evenly, at the time they were taken plus that.
- After more than 12 lost pictures in a row, or 700 ms past a picture's time, a key picture is asked for.
- Through Overlan's server: at most 8 Mbit/s for each and 20 together, unless `direct_limits` says otherwise.
- Several viewers: one encoder for all, at the rate of the thinnest line. Whose line has been full for one
  and a half seconds while another has room to spare goes to a second, smaller one, so that they cost the others nothing,
  and comes back when theirs has had room for twenty (longer each time that was too early). When a line
  stays under 2 Mbit/s for five seconds its viewer goes to Discord's stream, the worst line first and one at
  a time, for what they had may be enough for the rest.

- The sound of the screen has an encoder of its own: Opus, stereo, 48 kHz, 20 ms, 320 kbit/s (`direct_limits`: up
  to 448, which is what one packet takes). It goes before the pictures, twice on a line that loses packets, and
  is asked for again as they are. It is played at the time of the picture that was taken with it. When the pictures are held
  longer or shorter, the sound follows by 2 ms a second, which `Voice` can keep up with by playing 0.3 % slower or faster
  (`slew.hpp`). `test/direct_sim.cpp sound` counts what the ear would miss, on lines that others use too among them.

These packets carry no mark of urgency, so a game's inputs go first in Overlan.

## Changing over

Discord's pictures stand until the direct ones have been whole for a second at a fair rate, then the change
is made at a key picture. While somebody watches directly, Discord is told that they want no pictures of that
stream; when nobody wants any, its encoder rests. The same with the sound; what the one who shares sends of that to Discord goes on.

Silent for 0.6 s: Discord's pictures are asked for, and taken as soon as they are there. Silent for 1.5 s: it
is over in any case. The same when Overlan no longer reaches them, or when the pictures stood still for more
than 3 of the last 10 seconds. The last picture stands until the next one comes. The way then has to be quiet
and good for 10 seconds before pictures are sent over it again; after three changes in 5 minutes it stays with
Discord for 10.

## Tests

`test/direct_sim.cpp` runs the line in made-up time for every rate, delay and loss, and throws junk at it.
`test/direct_check.py` measures two real helpers over the made-up network of `test/overline.py`.
`check.py direct_hello direct_known direct_watch direct_falls overlan_pipe` checks the rest. None of them
touches a real Overlan: the pipe is `test/overlan.py`, the addresses are 127.x.
