# Changes

What people who use Krew will notice, newest first.

## 0.9.8

- **Krew no longer gets slow while you share your screen on a small graphics chip**, such as the one in many processors. For every size that somebody gets, and
  for the small picture you see yourself, Krew makes the screen smaller on the graphics card. That took so much that such a chip was full, and the window, which it
  draws too, crawled. Now it takes a fraction for the same picture. Your own small picture is only made when the window can show it, thirty times a second at most.
- **AMD: a line that changes no longer starts the encoder anew**, which cost a large picture and a short stop each time. And AV1, for friends who get your screen
  straight, never worked on AMD, as Krew asked for it with a wrong word.
- While you share, Krew notes every ten seconds what that costs in `share.txt`, in `%LOCALAPPDATA%\krew` (`~/.cache/krew` on Linux): how busy the processor, the graphics
  cards and the line are, which encoder works and how long the window takes. No names of people, windows or programs, and it goes nowhere: it is for when something is slow.

## 0.9.7

- **A call no longer turns down everything else on Windows.** Windows lowers all other programs, by 80 % unless told otherwise, as long as a program plays
  in the way meant for phone calls. Krew did that whenever its output was left at the system's own. Now games, music and videos stay as loud as they were.
- **A shared screen no longer sounds double.** Programs that treat the sound of a PC, such as an equaliser, a mixer or the software of a headset, take what is
  played on one output and play it again on another. A share took both: the game twice, a little apart, or the voices of the call once more. Krew only knew such
  programs by name, and only those for calls. Now it hears by itself which program repeats what another plays, and leaves it out after some seconds.
  It counts what the one who shares has: **they need this version**, not those who watch.

## 0.9.6

- **Who is watching a stream stands on it.** An eye, a number and the first faces at the lower right of every stream you show or watch, also over the whole
  window and in the small picture. Rest the mouse on it for the names. Of a stream you have not opened Discord tells nobody who watches it.
- **A stream follows when Discord moves it to another server.** As soon as somebody else began to watch, Krew forgot which stream it was in at Discord, and
  could not go on after such a move.
- **Showing another window says when that did not work.** Krew closed the panel as if the new window was seen, while the others still saw the one before.
  Now the panel stays, and says what they still see and why.
- The microphone's button says "Speak" while you hear nothing, as a click on it lets the others hear you again. It said "Mute".

## 0.9.5

- **A click on another voice channel goes over to it again.** Who was in a call and clicked another voice channel was put out of the first and never came to the second:
  the end of the old call was taken for the end of the new one. It happened with every such change.
- Should Discord not answer such a change within five seconds, Krew asks once more by itself.

## 0.9.4

- **Sharing a screen no longer shows locks that do not count.** What goes straight to a friend over Overlan was never held back by Discord's limits, but the
  panel showed 1080p and 1440p with a lock all the same. When everybody in the call gets it straight, the locks are gone and it says "Straight, up to 1440p and 60 a second".
- When only some do, it says who gets it straight and who by way of Discord, and that the choice is for the latter.

## 0.9.3

- **The update button updates.** One click on **Update**, at the foot of the list of channels or under Settings, About: Krew fetches the new version, checks it
  against the fingerprint GitHub gives of it, closes, and opens again as it was, in the new version. Until now the button only opened the page of releases.
  In a call it asks first, as it ends the call. Should anything go wrong, the version you have comes back and Krew says so.
- A Krew that was only unpacked from the zip still leads to that page.

## 0.9.2

- **The sound of a friend's screen no longer breaks up when somebody uses the line too.** When a screen comes straight from a friend and the line got
  slower for a while, because of a game or a download, the sound was held back at one go and ran dry. It now follows gently, and what is missing is made up for by
  playing it so little slower or faster that nobody hears it, instead of leaving out or doubling small pieces. That holds for every stream one watches.
- **A shared screen's sound has no holes any more after some minutes.** The clock of a sound card and that of the computer never run alike. Until now Krew
  left out up to 70 ms, or had nothing to send for as long, each time they had come too far apart. This is on the side of who shares, so whoever shares needs this version.
- **Settings, Look is readable in large windows again.** Since the choice of the language came, the five looks lay over the switches at the right. The same would have
  happened under About as soon as a new version was out.

## 0.9.1

- **Signing in with the phone's code goes on after a captcha.** When Discord wants one, it opens in your browser, you solve it, and you are in with the code
  you scanned. Until now Krew dropped that code and wanted a second one scanned, which Discord then often refused.
- Each step of it is written down in `sign-in.txt` in Krew's folder, without passwords or codes, for when it does not work.

## 0.9.0

- **Krew speaks Spanish**, as it is spoken in Latin America: every page, menu, tip, notification and error, days and dates, the page for signing in and the
  menu beside the clock. By itself it takes the language of your account in Discord, and before you are signed in that of Windows. **Settings, Look,
  Language** puts it to English or Spanish for good, at once and without a restart. What people write stays as they wrote it.
- The settings are found by their Spanish and their English words, with or without the signs over letters, and the search over messages takes `de:`,
  `en:` or `tiene:` as well as `from:`, `in:` and `has:`.
- **Krew has its own bar at the top of the window**, on Windows, instead of the grey one: on the same dark ground as everything else, with back and
  forward at the left, the server or the person you are with in the middle, and quiet signs to minimise, maximise and close. It does all that the old one did:
  drag it, double click it, right click it, pull it to an edge, or rest the mouse on maximise to arrange windows. In the Teams look the buttons stand in its own bar.
  Should it give you trouble, **Settings, Look, Windows' own title bar** brings the old one back at once.
- **Check for updates at once**: Settings, About, **Check now**. It says whether there is one, and leads to it.
- By itself Krew now checks at every start and once an hour, instead of once a day.

## 0.8.2

- **The chat of a voice channel opens without joining it.** Rest the mouse on the channel and click the bubble at its right, or right click and choose
  **Open chat**. The bubble stays there while something in it is new. A click on the channel itself joins, as before.
- **Krew no longer stands still while you play on another screen.** An overlay that one sees through, such as those of graphics drivers and games, was
  taken for a window that hides Krew. Then streams and the rings around who speaks stopped as soon as another window had the keyboard, until you clicked on Krew.
- **A shared window no longer shakes.** With some shapes of a window and sizes of the frame it is shown in, the picture went back and forth between two
  sizes for good.
- **Twice the picture straight to friends in Overlan.** At 1440p and 60 frames up to 50 Mbit/s instead of 25, and with AV1 or H265 up to 32 instead of 16,
  as far as your line has it. When the friend's computer is busy for a moment, the picture no longer gets worse for want of news from them.
  With AV1 or H265 it also keeps its size and its 60 frames down to a third less.

## 0.8.1

- **Signing in with your browser works on slow computers too.** Krew waits a minute for the browser instead of 20 seconds, loads Discord's page again
  when a part of it was lost, however long the browser took to start, and no longer stumbles over a browser window that has not quite closed yet.
- While the browser opens, the page for signing in says so, says what takes long and what else you can do, and tells you to use the window only once it is there.
- **A Krew that stands still costs nothing.** What is on the screen already is not drawn again: with the same picture in it the window took 6 % of a
  processor core on a computer without a graphics card, and now takes nothing that can be measured. The graphics card is left alone too, also in busy servers.
- Behind other windows nothing is drawn at all.
- **A stream you cannot see costs almost nothing**: behind a game, minimised or beside the clock Krew stops fetching and unpacking its pictures after
  five seconds. You still hear it, and when you come back the last picture is there until the next one comes, a moment later. A screen that comes
  straight from a friend goes on as before.

## 0.8.0

- **A friend's screen straight from them.** When you watch someone who has Krew and is in the same Overlan network, their screen comes
  straight from their PC: up to 1440p with 60 pictures a second, whatever Discord allows the account. It stays whole on a line that loses
  packets. "1440p 60 · direct" stands beside "Live", and the mouse on the picture tells the way. Krew asks once, on the picture, whether
  that member of Overlan is your friend, and remembers it. Nothing else has to be set: without Overlan, or when the line gets
  worse, the picture goes on by Discord, and comes straight again once the line has been good for a while. Its sound comes with it, in a quality of 320 kbit/s.
- The panel **Share your screen** says who gets it straight. The menu of a friend in the call has "Direct: 81 ms, no loss" with a tick: take
  it away and theirs comes by Discord. Under Voice and video stand how much of the line such a screen may take at most, how good its
  sound is, and whether Overlan's server may carry all of it; as it comes, that server is spared.
- The panel **Share your screen** is calm: its choices lie in quiet rows, what is not allowed has a lock, and only **Go live** is bright. Who gets
  your screen straight stands under the choices it does not depend on. What you have chosen has a red edge.
- **Settings**: what belongs together lies on one card, and in a large window the cards stand in two columns, so that nearly every page is seen
  whole. The corner for the cards that tell of messages is chosen on a small picture of the desktop.
- **One hand**: a thread or post beside its channel begins with one quiet line at the top of its place. "New" is the same red sign in a forum as
  everywhere. What is pinned has a heading. The words that narrow a search look like something to click, and so do empty tick boxes. The menus say
  "Notifications", "Copy link" and "Leave the server", and small letters have fewer sizes.
- The page for signing in numbers the steps with the phone and says what happens to your password.
- The wheel scrolls the settings over a track too.
- In a narrow window the panel for sharing a screen keeps the locks on what is not allowed.
- The arrow **Back to everyone** is seen on light pictures too.
- **You choose how your voice is treated**, under Voice and video or in the menu beside the microphone: "Voice isolation" sends only your voice and is what
  you have unless you say otherwise, "Studio" sends all as the microphone hears it, and with "Custom" you set the noise, the echo and from how loud on you are heard.
- **Hear yourself as others do**: "Try it" listens, "Hear it" plays back what they would have heard. In a call too, which hears nothing of it.
- **A stream or a camera takes the whole screen**: F while it has the window, or the new button at its foot, and Escape gives the window back. The buttons
  go away while the mouse rests. Faces in the corner tell who is speaking, S hides them, and the arrow keys go to the next picture of the call.
- **A quiet microphone is heard.** Without a fixed level Krew listens for speech, however quiet; one that is turned far down no longer loses words.
- Taking the noise out is a little gentler on your voice in a quiet room.
- **Your voice sounds as good as the channel allows.** It is sent at the bitrate the channel is set to, up to 384 kbit/s, instead of always 64.
- **Voices break up less on an uneven or lossy line.** How long a voice waits before it is played now follows the line, by stretching it a little where
  nobody hears it, and there is always enough of it to bring a lost piece back. Before, pieces were dropped or made up.
- The sound of a shared screen comes sooner and fits its picture better, and starts anew more quickly after a loss.
- On Windows the devices "As the system has it" are now those Windows keeps for calls, and a headset that was unplugged is used again at once when it is back.
- **Even out how loud people are**, a switch in Voice and video: who speaks softly is turned up and who shouts is turned down, before
  your own dial for them. It is off until you turn it on.
- An open list of choices scrolls like every other list, its bar can be pulled, and it opens where the chosen one is.
- On Windows `KREW_AV_LOG=1` now says why a call or a shared screen does not come about, when Krew is started with a file for its errors.

## 0.7.0

- **Sharing the screen leaves your ping alone, and keeps its sharpness while a game takes the whole computer.** A share follows how long
  packets wait on your line and gives way before a game or the call notices. A busy computer is no longer taken for a full line, which
  used to make the picture poor for no reason.
- A stream one leaves and watches again shows its picture at once, also when nothing moves in it. Now and then it stayed empty.
- **Calls and streams begin a second sooner.** Joining waited that long for something that had already come.
- **Nobody hears you twice in your stream.** The sound of a shared screen leaves out every program that plays the call: Discord in all its
  versions, Vesktop, Legcord, ArmCord, WebCord, and another copy of Krew.
- When somebody else's stream has the call in it too, Krew notices it after a few seconds, says whose stream it is, and offers to
  silence that stream.
- **Your shared screen looks far better.** It is scaled once and well instead of softly, and 720p at 30 frames may use up to 6 Mbit/s where it
  had 1.9; how much really goes out still follows your line. Small text stays readable.
- **The graphics card does the work of sharing.** On a PC with an NVIDIA card (AMD, Intel and others are built in, but nobody has tried them yet)
  a 1440p window shared in 720p takes about 6 % of a processor core instead of 42, and at the same rate the picture is clearly better. When
  the card cannot, or fails in the middle, the processor goes on without a gap.
- When everybody in the call can take it, a screen goes out in AV1 or H.265, which look better still; it changes by itself when somebody
  comes who cannot.
- **Smooth or Clear**, a new choice when you share: when the line is too narrow, Smooth keeps the frames and makes the picture smaller, for games;
  Clear keeps it sharp and shows fewer frames, for text and desktops.
- What stands still in a shared screen gets sharp within half a second, on a slow line too.
- After a hole in the line a stream you watch goes on sooner: it waits as long as your ping makes sense of, not always 0.6 seconds.
- A camera is asked for a large and quick enough picture first; some gave 1080p at 5 frames.
- A shared window no longer stands still for good while it goes on moving on your own screen.
- **A thread opens beside its channel**: click it under a message, in the list or in "Threads". Both stay readable and both have a box of their own, with a draft each. Pull the edge
  between them; Escape or the cross closes the thread, the arrows give it the whole page. In a narrow window it has the page as before.
- **In a forum you just type to search.** The box at the foot is gone, which leaves more room for the posts; "New post" is above them, and files you drop there begin one.
- On Windows the blood in the icon beside the clock and on the taskbar button moves too: for two seconds when a message is told, and gently
  while somebody calls. Never with Calm, with Windows' own animations off, or while a game has the screen, and the red dot stays on it.
- On Windows the wheel moves the list under the mouse at once, also when the mouse has not moved since the window came up.
- The number on the taskbar button is no longer lost for good when Windows does not hand over the taskbar at once: Krew keeps trying.
- `krew --quit` ends the Krew that runs and waits for it; the setup uses it, so that an update leaves a call properly, and a silent one
  with `/RESTARTAPP` starts Krew again as it was. `krew --forget` takes the sign-in, drafts and last messages from this computer; removing Krew does that too.
- Quitting saves settings and drafts before anything else, and the window is gone at once.
- Krew does far less while nobody touches it, above all in busy servers and out of sight: the window is no longer built anew for every step of the blood, for every
  picture of a stream, or for what is said where you are not looking. Out of sight it does nothing at all.
- While a game or a film has the whole screen nothing in Krew moves by itself. A stream you watch goes on.
- The blood in Krew's sign sways at most every half minute, also in servers where messages never stop.
- In a call where nobody speaks Krew sleeps: it no longer hears ten times a second how loud your room is, unless you look at the level.
- Quitting never takes long any more: once everything is saved, Krew is gone within a third of a second, whatever hangs. Only a short message on its
  way gets two seconds. If something did hang, `quit.log` in Krew's cache folder says what.
- Alt+Left and Alt+Right go back and forward also while a field has the keyboard, so also out of a forum.
- Quitting Krew in a call, also for an update, tells Discord first, so the others see you leave at once.
- On Windows, Krew that is started again right after it was quit comes up. Before, nothing happened.

## 0.6.0

What you notice first:

- **Watching a stream is smooth, also beside a game.** Each picture of a large stream costs Krew a tenth of what it did, and a small stream shown
  large keeps its edges and its small text.
- **The search is there everywhere**, in forums and private chats too: the whole server or only this channel, with filters you click on and off. Ctrl+K
  finds posts, threads, people and settings by any word of their name.
- **A post opens beside its forum**, with its own box to write in, so that you never lose your place in the list. Pull the edge between them to where you
  like it; Escape closes the post.
- **See a shared screen before you watch it.** A small picture stands in its place in the call, on the person's card, and beside their name while
  the mouse rests there.
- **Wrong words get a fine line** on Windows, in Spanish and English at once. A right click has what you may have meant.
- **Who wrote to you in private stands above the servers**, with their face, until you have read it.
- **`/tts` reads a message aloud** to everyone who has the channel open. Under Notifications you say where you want to hear that, or never.
- **The soundboard** says how loud it is, has a star on each sound you like, and shows with their faces who played what.
- **Friends** are found by any of their names, and you can give them names of your own ("What you call them").
- **Older messages show names and colours** as the server has them, and in servers of your own you drag channels into order.

And besides:

- The blood in Krew's sign sways when a message for you comes, and lies still again.
- Everybody has one menu wherever you meet them. Removing a friend, blocking and signing out ask first.
- The right mouse button on Krew's sign marks everything as read; Shift+Esc does it for the open server. A category can be marked or folded with
  all others, and a server can hide its muted channels. What is muted says until when.
- A click on what a channel is about shows all of it. A name that is cut is shown whole under the mouse, and the mouse on a time shows the day.
- Each list of channels comes up where you left it, and says when you are mentioned farther up or down. A voice channel with few places says how full
  it is.
- A picture you look at has buttons to save, copy and open it. **Copy link** copies the link in a message.
- Every sign says what it does when the mouse rests on it. A right click where you write cuts, copies and pastes.
- Dates and hours are written as Windows is set to. Shift+Up replies to the last message, Ctrl+Alt+Up and Down go from server to server, Ctrl+P opens
  what is pinned; Ctrl+/ has all keys.
- The card of a person opens beside where you clicked, says since when they are there, and a click copies the name of their account.
- When the program for sound falls over at its start it is tried again, and the call goes on by itself. What cannot be saved is said, and tried again.
- Huge moving stickers no longer hold Krew up, a hidden link hides its preview too, and channels that need a role stay after connecting again.
- On Linux the screen can be shared again where the desktop refused it.

## 0.5.1

- **Forums can be searched.** Over the posts stand a search, the forum's marks and the order, last active or newest. Titles that are there are
  found while you type, by any of their words and without accents; Discord looks through the rest, old posts too, and more come as you scroll.
  Marks and order are remembered for each forum. Ctrl+F goes to the search, the arrows from post to post, Enter opens, Escape empties it.
- A post shows its marks, how much was written, whether something is new, when it was last active, its first picture, and whether it is pinned or
  locked. In a wide window two or three stand side by side. The way back from a post leads to where you were.
- In the list of channels at most five of the posts you follow stand under a forum, the last ones written in, with **Show N more** for the others.
- **New post** opens a form with title, text, marks and files. It stays until Discord has the post, so a refusal loses nothing.
- **The small picture of a call stays where you put it.** It can stand anywhere in the window, and is pulled larger or smaller at its corners. Krew
  remembers both. A double click on one of its corners puts it back.
- Krew has an icon of its own: a glass speech bubble, half full of blood.

## 0.5.0

- The soundboard has a loudness of its own, **Soundboard** under Voice and video, in the menu of the headphones and at the top of
  the shelf of sounds. A sound someone plays is heard at their loudness times that one; 0 is silent. "Mute their sounds" in the menu
  of someone in a call silences their soundboard alone, and who is silent for you with "Mute for me" is silent here too.
- Who played which sound is seen for four seconds: on their place in the call, beside their name in the list of channels and in the
  panel at the foot of the list ("Ana: airhorn"). Resting the mouse on the button "Soundboard" names the last three, and when. A right
  click on a sound in the shelf keeps it at hand, and the sounds kept stand first.
- **Nothing on its way is lost at Quit.** A message or upload still being sent when the program ends waits as failed in its
  channel at the next start, can be sent again under the same mark (Discord drops a second copy), and goes away by itself if
  Discord already has it. Quitting lets a short text finish for up to two seconds; the window closes at once, and uploads are
  not waited for.
- **Drafts keep everything.** What you were writing stays in its channel, with its files, their names, marks and descriptions, and the
  message it answered; it comes back after a restart too. A file that went away meanwhile is left out and one line says so. Signing
  out lets go of them.
- **Back to everyone** shrinks to an arrow when the mouse rests, so that it hides little of the picture.
- In a narrow window the head of a page keeps the channel's name for as long as it can: what the channel is about goes first, then the
  search gets narrower, and the signs move closer together.

## 0.4.0

- The messages of a call no longer go when a stream gets large: they stand beside it, with the box to write in. The edge between them can be
  pulled, and a double click puts it back. In a narrow window they take the page, and the call stands small in its corner.
- A sign in the head of the page opens and closes them, as does Ctrl+J. Each channel remembers it. While they are closed the sign counts
  what comes, and what is written passes once at the foot of the call; a click opens the messages.
- **Back to everyone** stands over a stream that has the stage for itself. Escape does the same.
- The two signs at the right say what they do: Larger or Smaller, and Whole window.
- Beside the messages a call uses all of its height: the others stand in rows below the picture, and in a crowd the other streams keep
  their pictures while everybody else has a seat with a name.

## 0.3.0

**bludcord is called Krew now.** Krew is the Polish word for blood, and sounds like the people you call. It goes its own way from here: a name, a
look and releases of its own. Your sign-in, settings and last messages come along at the first start, and the setup removes the program with the
old name. Krew comes from [bludcord](https://github.com/binoverfl0w/bludcord) by binoverfl0w and keeps its licence.

- **Stop watching** leaves someone's screen while the call goes on. It stands beside the buttons of the call, over a screen that has
  the whole window, on the small call in the corner and in the person's menu; before, only a cross on the picture did it, and only
  while the mouse was there. The menu of who shows their screen can also begin watching it.
- The word about a new version is about this one: it no longer leads to the original's releases, which would have put that program in
  the place of this one.

**A new look for `Blood`**

- Laid out as Discord is, in bone on black: the messages take the whole middle, categories fold and have a plus where you may add
  to them, and who is in a voice channel stands under it.
- It has depth. The page lies on a dark ground, the people beside it on the page, and light comes from above: buttons and cards
  stand out, what you write or search in is sunken, and corners are soft.
- Blood is only where it says something. The open channel lies in a pool: it pours
  to the next one behind a heavy drop, up or down.
  The line over what is new hangs in three drops, counts are beads, and the button that hangs up is one large drop. In a call it
  rises behind whoever speaks, as high as they are loud. **Calm** shows all of it at rest.
- What you watch in a call lights the wall behind it.
- A message in which you are called has a ground of its own.
- A call stands over its chat with what you watch large, everybody else in a row under it and the buttons below. Before
  anything is watched all have the same room.
- Everything is set in IBM Plex Sans, as you write it. Only the names of a server and of the open page stand in tall capitals.
- A shared screen over the whole window has its loudness too, and a menu opened there no longer ends it.
- The page for signing in is plain, and every other page is drawn in the same hand.
- Lines and edges are sharp where the display is set to 125 or 150 %.
- Night, Moon and Dawn have the new layout and keep their colours. Teams is as it was.
- Nothing is drawn while nobody can see the window: put away, or behind a game. An idle window draws nothing either.

**Reading**

- All lists glide when the wheel is turned, by the clock and up to 120 times a second. On Windows a notch goes as far as in
  browsers and as many lines as are set in Windows; before, it was a quarter of that.
- A bar over the messages says how many are new and since when. A click goes to the first of them; at its end you mark them as read.
  Farther up, a bar at the foot says what came meanwhile and leads back.
- The inbox at the top right (Ctrl+I) has who mentioned you and what is unread in all servers, with a look at the last words of a
  channel. Mark one channel, one server or everything as read.
- Back and forward work everywhere, with the buttons at the thumb or Alt+Left and Alt+Right.
- Slow mode counts down under the box for writing.
- A server's banner stands above its channels again, under the server's name; in a low window it is lower. The server's menu opens
  below it.

**Being told**

- On Windows Krew has cards of its own for what comes while you look elsewhere, above the clock: the face, the server, the name,
  where, and up to three lines as they were written, with a small picture. A place has one card, which counts, and no more than three
  stand there. They wait while the mouse is on them.
- A click opens the message. Under the mouse you can answer right there or mark it as read; the keyboard goes back to where it was.
- A private call has a card with buttons to take it or not, and stays until it is over.
- Nothing is put over a game, a film or a presentation, or while you are set to "do not disturb": afterwards one card says how many came.
- The settings say how you are told, whether with the words, in which corner, and whether the taskbar button flashes. A button shows one.
- Threads you are in, answers and mentions in muted places are told of as at Discord, and nobody you ignore is. Notices say what was sent: a
  picture, a sticker, a voice message.
- On Linux a click on the desktop's own notice opens the message, where its `notify-send` knows of clicks.

**Sending**

- Files wait in the box as cards: a small picture, the size, and buttons to cover, name, describe and remove each. Drag one to
  another place, or move it with Left and Right.
- What takes longer shows how far it is, and can be called off; what did not arrive can be sent once more.
- Files held over the window say where they would go, and how large they may be.
- Favourite emoji and GIFs, shared with Discord's own apps. A right click on an emoji or the star on a GIF makes it one; the emoji have
  a group of their own, the GIFs a star beside the search.
- An emoji that is still coming, or that your system's letters do not have, no longer leaves a hole among the others.

**Order**

- Servers and folders can be dragged in the rail; onto another server makes a folder. Whoever may move people drags them from one
  voice channel to another.

**Settings**

- They have pages now: Look, Habits, Notifications, Voice and video, Keys, Streamer mode, About. What you change holds at once.
- Everything can be larger or smaller, from 80 to 200 %: Ctrl +, Ctrl - and Ctrl 0, or under Look. The window stays as large as it
  is, and nothing gets larger than it has room for. While you watch a screen in a call these keys zoom that.
- **Messages close together** puts each on a line with its name and time, without pictures of people.
- Streamer mode hides account names, invitations and what notifications say. It comes on by itself while OBS or Streamlabs runs and
  goes off after it; what you set by hand stays.
- A quiet line over your name says when a new version is out, and leads to its page. GitHub is asked at most once a day and told
  nothing about you; nothing is fetched or started. It can be turned off under About.
- Ctrl+/ shows every key.

**Signing in**

- With the browser: one that leaves at once, because it has an update waiting or because Krew was started as an
  administrator, no longer ends it. It is started again, and then the next browser there is.
- With the phone: when Discord wants a captcha, its page opens by itself, and when it drops the code after that, the page shows
  a new one in the same window.

**Calls**

- Shared screens and cameras can be looked at closer: the wheel zooms to what is under the mouse, up to four times, pulling
  moves the picture, and Ctrl +, Ctrl - and Ctrl 0 do it by keys. A click gives it the stage, two clicks the whole window, Escape
  goes back a step. A finer picture is fetched when there is one.
- The menu of someone in your call has a slider for their voice and one for the screen they show, 0 to 200 %. A double click or the
  small arrow puts it back. **Mute for me** silences them for you alone.
- The arrows beside the microphone and the headphones, or a right click there, choose the device and its loudness. **Try it** shows
  whether the microphone hears you; nothing of that is kept.
- While you read elsewhere the screen or camera you watch stays small in a corner, with mute and leave under it. A click goes back,
  dragging puts it into another corner.
- Sharing your screen starts in Krew: a panel shows your screens and windows as small live pictures, with sharpness, frames
  a second and sound below. Nobody is told anything before you go live. While live the same button changes what is shown
  or stops. On Linux the desktop still asks what to show, once you go live. Sharpness and frames go as far as your account or
  the server's boosts do; the rest is shown dim and says what it needs.
- Windows: calls with camera, screen sharing (with its sound) and end-to-end encryption, the soundboard, voice messages,
  and films and sounds in the window, through `krew-av.exe` beside `krew.exe`. It needs Windows 10 1903 or newer,
  x86-64 and AVX2. It is cross-built on Linux with llvm-mingw and tested by a machine against made-up servers.

**Signing in**

- The code for the phone stands on the first page from the start, beside the way through the browser.
- Discord's page in the browser no longer stays white now and then: it is opened only once a part of it that fails to load is noticed.
- Windows: the browser opens as an ordinary window with its address bar. It is your default browser when that can be steered
  (Chrome, Chromium, Brave, Vivaldi, Edge or Opera), otherwise another that is there, with a sentence saying why. Its private
  profile refuses to sign itself in or to sync, and is removed afterwards, after a crash at the next start. Errors say what
  happened and name the other ways in.

**Also**

- The headings in the list of people count as Discord does, and say nothing where the number is not known.
- Windows: title bar, taskbar and notifications show Krew's own red drop. Closing the window keeps Krew running beside
  the clock: click the icon to bring the window back, right-click it to open the window, mute or unmute, leave a call or quit.
  **Keep running when closed** in the settings turns that off. Starting `krew.exe` again brings the running window to the
  front instead of opening a second one.

## 0.1.0

The first release, for Linux, macOS (Apple's processors) and Windows.

- Servers, channels, threads, forums, private and group conversations, friends, search, reactions, pins, polls, files,
  GIFs, stickers and emoji; making and running servers; slash commands, buttons and forms of bots.
- Chains: one conversation of a busy channel, beside it.
- Linux: calls with camera, screen sharing and end-to-end encryption, films in the window, voice messages. Calls have been
  tried against made-up voice servers, not yet against Discord's own.
- macOS and Windows: no calls or voice messages yet, and films open in the browser. Both have been built and drawn by a machine,
  but not used by anyone yet.
