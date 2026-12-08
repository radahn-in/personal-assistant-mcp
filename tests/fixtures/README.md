# Live test fixtures

The live speech tests (`uv run pytest -m live -v -s`) need two clips recorded
by hand. Each test skips with a reason until its clip exists. Both must be
about 2 s, 16 kHz, mono, 16-bit WAV.

- `say_what_tasks.wav`: you saying "what tasks do I have", clearly.
- `room_noise.wav`: quiet room noise, no speech.

Record each from a WSLg/PulseAudio microphone:

```sh
ffmpeg -f pulse -i default -ac 1 -ar 16000 -sample_fmt s16 -t 2 tests/fixtures/say_what_tasks.wav
ffmpeg -f pulse -i default -ac 1 -ar 16000 -sample_fmt s16 -t 2 tests/fixtures/room_noise.wav
```

Start speaking as soon as the command starts: the clip is only 2 s long. On
WSLg the microphone source may not be called `default`; `pactl list short
sources` shows the names to pass to `-i`. Don't synthesise the speech: the test
is meant to check real speech.

## Which device ran Whisper

The live tests print the device and model (for example `cpu small.en`). Under
pytest the CUDA libraries are not on `LD_LIBRARY_PATH`, so `auto` usually falls
back to the CPU there. The GPU check is: install `--extra voice-gpu`, run
`uv run python -m voice.service`, and confirm there is no "GPU speech-to-text
unavailable" line.
