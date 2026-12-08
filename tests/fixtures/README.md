# Live test fixtures

The live speech tests (`uv run pytest -m live -v -s`) need two clips recorded
by hand. They're a recording of your voice, so they're gitignored and stay on
your machine: never commit them. Each test skips with a reason until its clip exists. Both must be
about 2 s, 16 kHz, mono, 16-bit WAV.

- `say_what_tasks.wav`: you saying "what tasks do I have" (or "what task do I have"), clearly.
- `room_noise.wav`: quiet room noise, no speech.

Record them in Windows and convert. WSLg's microphone (`ffmpeg -f pulse`)
hands back a burst of buffered audio instead of recording in real time, so
recording from inside WSL gives a near-silent clip.

1. Allow the mic: Windows Settings → Privacy & security → Microphone, with
   desktop apps allowed.
2. Record each clip in Windows **Sound Recorder** (2–4 s each). Right-click a
   recording → **Show in folder** to find it, usually
   `C:\Users\<you>\Documents\Sound Recordings`.
3. Convert each one here (Windows drives are under `/mnt/c`):

```sh
ffmpeg -y -i "/mnt/c/Users/<you>/Documents/Sound Recordings/<speech>.m4a" -ac 1 -ar 16000 -sample_fmt s16 tests/fixtures/say_what_tasks.wav
ffmpeg -y -i "/mnt/c/Users/<you>/Documents/Sound Recordings/<quiet>.m4a" -ac 1 -ar 16000 -sample_fmt s16 tests/fixtures/room_noise.wav
```

Don't synthesise the speech: the test is meant to check real speech. The
speech test passes if Whisper hears "task" (either "task" or "tasks").

## Which device ran Whisper

The live tests print the device and model (for example `cpu small.en`). Under
pytest the CUDA libraries are not on `LD_LIBRARY_PATH`, so `auto` usually falls
back to the CPU there. The GPU check is: install `--extra voice-gpu`, run
`uv run python -m voice.service`, and confirm there is no "GPU speech-to-text
unavailable" line.
