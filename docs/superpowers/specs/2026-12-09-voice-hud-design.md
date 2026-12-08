# Part 4: talk to the assistant from the HUD

Date: 2026-12-09. Branch: `part4-voice-hud`.

## Intent

The user sits at their desk and wants to talk to the assistant, not type
to it. They speak, the words become text, the existing voice client
(Part 3: Agent SDK on their Pro login, MCP pass-through, terminal y/N for
deletes) handles them, and the reply is spoken back. Two ways to talk, as
buttons in the HUD they already keep open:

- **Hold to talk:** record while the button (or Space) is held; answer on release.
- **Continuous:** a toggle. While on, it listens, notices when they stop
  talking, answers, and listens again.

Typing stays as a fallback in the same panel.

## Goals

- A spoken round trip from the HUD: mic → speech-to-text → assistant → spoken reply.
- Hold-to-talk (button and Space key) and a continuous-listening toggle.
- One conversation per run of the service, so "delete that one" works across turns.
- Audio and transcripts stay on this machine. Reply speech is local too, or not spoken at all.
- Nothing Part 3 made safe gets weaker: only a person at the terminal can say yes.

## Non-goals

Interrupting the reply by talking over it; streaming the reply while it's spoken;
a spoken or HUD "yes"; a wake word; a cross-run conversation memory;
better TTS voices (Piper etc.); remote or phone access.

## Anti-goals (failure even if it "works")

- Anything other than the HUD page, opened on this machine, able to start a turn
  (another device on the network, or any other website open in the browser).
- Two turns running at once on the one session.
- Speech or typing that arrives during a turn, or while a delete waits for the
  terminal, being queued and run afterwards.
- A clip of silence, keyboard noise or a Whisper hallucination ("Thank you for
  watching.") reaching the model. Each one is a call against the Pro limit.
- Reply text sent to a cloud voice (Edge's "Natural" voices send text to Microsoft).
- Voice not working at all because the GPU setup broke.

## Constraints (checked 2026-12-09)

- WSL2 with WSLg. The browser runs on Windows and has the microphone, so audio
  capture and playback happen in the browser and never touch WSL's audio.
- Browsers allow the microphone only in a secure context. `http://localhost` and
  `http://127.0.0.1` count; a LAN address doesn't.
- RTX 3070 (8 GB), 16 cores, 15 GB RAM. `libcuda.so` is passed through to WSL
  (`/usr/lib/wsl/lib`), but no cuBLAS or cuDNN is installed system-wide.
  faster-whisper (CTranslate2) needs both, in the versions it expects.
- The existing HUD (`hud/server.py`, stdlib `http.server`, 127.0.0.1:8420, polls
  `/api/state` every 5 s and `/api/graph`) is synchronous. The voice client is async
  and keeps one `ClaudeSDKClient` alive across turns.
- Pro usage is shared with the user's other Claude use.

## Approaches

- **A. Buttons in the HUD, audio in the browser. Chosen.** The browser
  records and plays sound and sends clips to a local service. That avoids WSL audio,
  gives true hold-to-talk (keydown/keyup) and builds on the HUD.
- **B. Keys in the terminal, audio through WSLg.** Everything in one terminal,
  including y/N. Rejected: WSLg audio would be a new risk, and a terminal can't
  tell when a key is held, so hold-to-talk becomes press-to-start/press-to-stop.
- Cloud speech-to-text/TTS was considered and rejected for now. It needs an API key,
  costs per use, and sends audio off the machine. The local GPU makes Whisper fast.

## Design

### One process, one origin

A new async **voice service** (`voice/service.py`) replaces running
`hud/server.py` when you want voice. It serves the HUD page and the HUD's existing
JSON endpoints (reusing `hud/server.py`'s data functions, not copying them), plus
the voice endpoints. Page and API share one origin, so the Origin check is exact
and no CORS is needed. `hud/server.py` stays runnable as the read-only dashboard.

- Starlette app on uvicorn. Both go in the `voice` extra.
- Binds **127.0.0.1 only**, port 8420 (same as the HUD; one or the other runs).
  It prints `http://localhost:8420` as the address to open.
- **One address: `http://localhost:8420`.** Browsers treat `localhost` and
  `127.0.0.1` as different origins, so only one can be the page's origin. A GET to
  `127.0.0.1:8420` gets a 308 redirect to the same path on `localhost:8420`.
- **Origin check on every non-GET request:** the `Origin` header must be exactly
  `http://localhost:8420`. A missing or other Origin gets 403.
- **Host check on every request** blocks DNS rebinding. Host must be
  `localhost:8420`, or `127.0.0.1:8420` (only to be redirected). Anything else gets 403.
- Command endpoints are POST with a JSON or binary body, never GET, so a link or
  `<img>` on another site can't trigger one.
- On start it opens the upstream server and pass-through (Part 3's
  `open_upstream` + `build_passthrough`, `TerminalConfirmer` reading this
  process's terminal) and one `ClaudeSDKClient` with `build_options`. They stay
  open until the service stops.

### Endpoints

| Method | Path | Does |
|---|---|---|
| GET | `/`, `/api/state`, `/api/graph` | as today |
| POST | `/api/voice/turn` | body: WAV clip (`audio/wav`) or `{"text": ...}`; runs one turn; returns the transcript, the reply, or why it was dropped |
| GET | `/api/voice/status` | `idle` / `transcribing` / `thinking` / `awaiting_confirmation` (with the server's question, shown inert) |
| POST | `/api/voice/reset` | starts a new conversation (new `ClaudeSDKClient`); refused while a turn runs |

### One turn at a time

A single lock guards the session. If a turn is running, `POST /api/voice/turn`
returns **409 busy** at once. Nothing is queued or held. The page shows "still
working on the last one". The clip or text is gone, and the user can say it again.
Mic and text box share this lock. The page also disables both while a turn runs,
but the server's lock is the guarantee.

### A turn

1. **Clip in.** The browser sends 16 kHz mono 16-bit WAV, for both talk modes.
2. **Clip checks (before Whisper):** drop if shorter than 0.4 s, or if its RMS
   is below a quiet threshold. → response `dropped: too short / too quiet`.
3. **Transcribe** with faster-whisper: `vad_filter=True`, `language="en"`,
   `condition_on_previous_text=False`.
4. **Transcript checks (before the model):** drop if empty; if it's only
   punctuation or filler; if every segment has a high `no_speech_prob`; or if the
   whole transcript matches the known-hallucination list ("thank you for
   watching", "thanks for watching", "subtitles by …", "you", etc.;
   case- and punctuation-insensitive, whole-transcript match only, so a real
   sentence containing "thank you" passes). It will sometimes drop a real bare
   "thank you". That's accepted, because the log shows it. The list is for known Whisper
   hallucinations only and must not grow into general filtering. → `dropped: didn't catch that`,
   with the raw transcript included so the log can show it.
5. **Ask the assistant:** `client.query(transcript)`, then collect the final
   assistant text from `receive_response()`. Status is `thinking`.
6. **Reply out:** the response carries the **raw transcript, exactly as Whisper
   returned it** (no cleanup), and the reply text.

Typed text skips steps 1–4. The same checks run in both talk modes.
Push-to-talk rarely trips them, and a dropped clip costs nothing.

### When a turn fails, hangs, or nobody's watching (my calls)

- **Turn time limit: 240 s.** That is longer than Claude Code's 180 s per-tool limit, which
  itself is longer than the 60 s y/N, so the inner limits always fire first. After 240 s the turn ends,
  and the lock is released.
- **The model call errors** (for example, the Pro usage limit): the client is kept, and so
  is the conversation. The response is `error` with a short reason. The page shows it and
  speaks a fixed phrase: "I couldn't reach Claude: usage limit reached" or
  "…something went wrong; details in the terminal". It's never shown as "dropped".
- **The turn times out, or the Claude Code process dies:** the client can't be
  trusted any more, so the service closes it and opens a fresh one. The response is
  `error` with `conversation_reset: true`. The page says "I lost the thread
  and started a new conversation" and adds a divider to the log. Losing the context
  is better than a service stuck on 409 until restart.
- **Reset** is still refused while a turn is running, and allowed as soon as it ends,
  including after a failed turn.
- **The browser goes away mid-turn** (tab closed, reloaded, fetch aborted): the turn
  keeps running. Cancelling the SDK mid-response risks leaving the client unusable, and
  every delete is still gated by the terminal y/N. Its result goes into the history below.
- **Turn history:** the service keeps the last 50 turns in memory, with their raw
  transcript, reply and outcome. `/api/voice/status` returns them, so a reloaded page
  rebuilds its log, including a turn that finished while the tab was closed. The history
  isn't kept across restarts.
- **SDK and MCP clients run on one worker task.** They're bound to the async context
  they were opened in, so request handlers hand turns to that worker through a queue
  of size 1, and the 409 check happens before anything is enqueued. They never call
  the clients directly.

### Deletes during voice

`TerminalConfirmer` is wrapped by `AnnouncingConfirmer` (same `Confirmer`
signature). Before it asks, it sets status `awaiting_confirmation` with the
server's message, and clears it after. `fail_closed` still wraps everything, so
the yes path is unchanged: only `True` from the terminal, in time, accepts.

The page polls `/api/voice/status` every 500 ms while a turn runs. On
`awaiting_confirmation` it:
- says out loud "I need your OK in the terminal" (fixed phrase; never the
  model-written title),
- shows the question in the panel as inert text,
- keeps the mic closed through **every** ending of the confirmation (yes, no,
  timeout, cancel). Only the end of the turn reopens it. In continuous mode it
  doesn't listen at all until the turn ends; the 409 lock is the backstop.

### Speech-to-text and the CPU fallback

- **GPU:** `large-v3-turbo`, `compute_type="int8_float16"` (fits in 8 GB).
  cuBLAS and cuDNN come from pip wheels (`nvidia-cublas-cu12`,
  `nvidia-cudnn-cu12`) in an optional `voice-gpu` extra. CTranslate2 only
  finds them if their folders are on `LD_LIBRARY_PATH` **when the process starts**.
  Setting it from inside Python is too late. So `python -m voice.service` works out
  the wheels' `lib` folders and, if they're missing from `LD_LIBRARY_PATH`, re-execs
  itself once with them added. That happens before anything imports faster-whisper.
- The usual failure shows up on the **first transcription**, not at load time. That's
  why the warm-up transcription is part of the GPU check: a load that succeeds followed
  by a warm-up that fails still falls back to the CPU.
- Whisper models download on first use into the default Hugging Face cache, and the
  first start says so ("downloading speech model, ~1.5 GB, once").
- **CPU fallback:** `small.en`, `compute_type="int8"`. Used automatically if
  loading or a warm-up transcription on the GPU fails. One readable line says
  "GPU speech-to-text unavailable (<reason>); using CPU". Voice keeps working,
  slower.
- `VOICE_STT_DEVICE=cpu|cuda|auto` (default `auto`) forces either way.
- The model loads once at start-up, and a short warm-up clip runs, so the first turn
  isn't slow.

### Reply speech (browser)

- Only voices with `voice.localService === true` are used. Pick the first
  local English voice. If there is none, the reply is shown as text, not spoken,
  with a one-time note in the panel.
- In continuous mode the mic is closed while speaking and reopens after `onend`,
  so it doesn't hear itself.
- The model is told its replies will be spoken: short, plain sentences, no
  markdown, no lists of IDs. This is added to the system prompt (`append`) in
  `build_options` for the service only; `voice/test_client.py` is unchanged.

### The voice panel (HUD)

```
┌─ Voice ─────────────────────────────────────────┐
│  [ 🎙 Hold to talk ]  (Space)   Continuous: ( ) │
│  status: listening… / transcribing… / thinking… │
│          / waiting for your OK in the terminal  │
│  [ type instead…                       ] [Send] │
│                                                 │
│  you (heard): what's on my calendar tomorrow    │
│  jarvis: You've got the dentist at 10.          │
│  (didn't catch that: "Thank you for watching.") │
│                              New conversation   │
└─────────────────────────────────────────────────┘
```

- **Hold to talk:** pointer down/up on the button. Space keydown/keyup does the same
  unless focus is in the text box; key repeat is ignored. Release sends the clip.
- **Continuous:** the browser's own end-of-speech detector, energy-based on the
  mic stream, with two settings as named constants:
  - **Minimum speech length:** about 300 ms. The level must stay above the threshold
    this long before a clip starts, so keyboard clicks don't start one.
  - **Silence wait:** about 750 ms below the threshold ends the clip, so a pause
    mid-sentence doesn't cut the user off.

  A pre-roll of about 0.3 s keeps first syllables.
  Silence and short noises are then caught by the server's checks above.
  A Silero-based detector is a later upgrade if false starts annoy.
- The log shows what Whisper heard, word for word, dropped clips included
  (dimmed), so a misheard command is visible. **Busy drops are logged too**
  ("dropped: still working on the last one, say it again"), so a hold-to-talk clip
  refused with 409 never looks like Jarvis ignored you.
- No third-party scripts or CDNs. Everything the page loads comes from this service.

### Files

- `voice/service.py`: app, routes, Origin/Host checks, lock, start-up/shut-down.
- `voice/stt.py`: model loading with the fallback, clip checks, transcript checks.
- `voice/turns.py`: one turn: checks → transcribe → query → reply. Takes an
  injected transcriber and client, so it's testable without a GPU or Claude.
- `voice/confirm.py`: add `AnnouncingConfirmer`.
- `hud/index.html`: voice panel and its script. `hud/server.py`: data functions
  made importable if they aren't already.

## Tests

Free (default suite):
1. **Origin/Host:** POST with no Origin, a foreign Origin, Origin
   `http://127.0.0.1:8420`, or a foreign Host → 403, and no turn runs. Origin
   `http://localhost:8420` → OK. A GET on `127.0.0.1:8420/` → 308 to
   `localhost:8420/`. A GET on a command path is not allowed.
2. **Bind:** the service's configured host is `127.0.0.1`.
3. **Busy:** a second turn while one is blocked → 409, and the fake client saw one
   query. Reset during a turn → refused.
4. **Clip checks:** too short and too quiet are dropped, a normal clip passes.
5. **Transcript checks:** empty, punctuation-only, the hallucination list, and
   all-high `no_speech_prob` are dropped, with no query. "Thank you, delete the dentist
   task" passes. The raw transcript is returned unchanged.
6. **Announcing confirmer:** status is `awaiting_confirmation` while the inner
   confirmer waits, and is cleared after yes, no, timeout and error. A late `True` after the
   timeout still doesn't delete (re-run of Part 3's check through the wrapper).
7. **Fallback:** a fake GPU loader that raises → CPU model chosen, one readable line.
   A fake GPU model that loads but raises on the warm-up transcription → also
   CPU, one readable line. The re-exec helper adds missing wheel `lib` folders
   to `LD_LIBRARY_PATH` and does nothing when they're already there (no exec loop).
8. **Typed turn** skips speech-to-text and reaches the client verbatim.
8a. **Failures:** a fake client that raises → `error`, the lock is released, and the same client
   is kept. A fake client that hangs past the (shortened) turn limit → `error` with
   `conversation_reset: true`, a new client is built, and the next turn runs. Reset after a
   failed turn is allowed.
8b. **History:** a turn whose caller disconnected still finishes and appears in
   `/api/voice/status` history. The history is capped at 50.

Live (`-m live`, run once before merge):
9. A real WAV fixture of a short spoken sentence → GPU (or CPU) transcript contains
   the expected words. A fixture of room noise → dropped before the model.
10. One spoken turn end-to-end through the real client ("what tasks do I have").

Manual checklist (in the PR): mic prompt appears at `http://localhost:8420`;
hold-to-talk by button and Space; continuous on/off; echo guard; a delete
announces itself, and the mic stays closed after yes, no and a timeout until the turn ends;
`127.0.0.1:8420` redirects to `localhost`; a busy drop shows in the log; only local voices
speak; the log shows raw transcripts.

## Left to the builder

- The exact RMS and silence thresholds (tune by ear; keep them as named constants).
- The exact hallucination list (start from the common ones and keep it short).
- How the page encodes WAV (AudioWorklet or ScriptProcessor → 16 kHz PCM).
- Status polling vs server-sent events, if SSE turns out simpler.
- Whether `/api/state` and `/api/graph` move into a shared module or are
  imported from `hud/server.py` as-is.
- When `hud/server.py` (read-only) serves the page, the voice panel finds no
  `/api/voice/status` and hides itself or shows "voice service not running".
