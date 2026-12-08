"""Speech to text: sanity checks on clips and transcripts, and the Whisper wrapper.

Whisper invents text for silence and noise ("Thank you for watching."), so a
clip is checked before transcription and the transcript after. Nothing here
decides what a transcript *means*; that stays with the assistant.

`faster_whisper` is imported only inside the default loaders: the process may
need to re-exec to set LD_LIBRARY_PATH before CTranslate2 loads.
"""

import io
import re
import wave
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import numpy

SAMPLE_RATE = 16_000
MIN_CLIP_S = 0.4
QUIET_RMS = 0.01
NO_SPEECH_PROB = 0.6

# Whole-transcript matches only, normalised: lowercase, no punctuation.
HALLUCINATIONS = frozenset(
    {
        "you",
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "um",
        "uh",
        "hmm",
    }
)

DIDNT_CATCH = "didn't catch that"


def decode_wav(data: bytes) -> numpy.ndarray:
    """16 kHz mono 16-bit WAV bytes -> float32 samples in [-1, 1]."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (
                SAMPLE_RATE,
                1,
                2,
            ):
                raise ValueError("audio must be 16 kHz, mono, 16-bit WAV")
            frames = w.readframes(w.getnframes())
    except (wave.Error, EOFError) as e:
        raise ValueError(f"not a readable WAV: {e}") from e
    return numpy.frombuffer(frames, dtype="<i2").astype(numpy.float32) / 32768.0


def clip_problem(samples: numpy.ndarray) -> str | None:
    if len(samples) < MIN_CLIP_S * SAMPLE_RATE:
        return "too short"
    if float(numpy.sqrt(numpy.mean(numpy.square(samples)))) < QUIET_RMS:
        return "too quiet"
    return None


@dataclass(frozen=True)
class Transcript:
    text: str
    no_speech_probs: tuple[float, ...]


def _normalise(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def transcript_problem(t: Transcript) -> str | None:
    if _normalise(t.text) in HALLUCINATIONS | {""}:
        return DIDNT_CATCH
    if t.no_speech_probs and all(p > NO_SPEECH_PROB for p in t.no_speech_probs):
        return DIDNT_CATCH
    return None


class Transcriber(Protocol):
    def transcribe(self, samples: numpy.ndarray) -> Transcript:
        """Blocking; callers run it in a thread."""
        ...

    def warm_up(self) -> None:
        """Run the model once so a broken GPU setup fails now, not on the first turn."""
        ...


class WhisperTranscriber:
    """Wraps a `faster_whisper.WhisperModel`."""

    def __init__(self, model: Any, device: str = "cpu", name: str = "") -> None:
        self._model = model
        self.device = device  # "cuda" or "cpu": which loader made this one
        self.name = name  # the model, e.g. "small.en"

    def transcribe(self, samples: numpy.ndarray) -> Transcript:
        segments, _info = self._model.transcribe(
            samples,
            language="en",
            vad_filter=True,
            condition_on_previous_text=False,
        )
        segments = list(segments)
        return Transcript(
            "".join(s.text for s in segments).strip(),
            tuple(s.no_speech_prob for s in segments),
        )

    def warm_up(self) -> None:
        # The VAD drops silence before the encoder runs, so a warm-up with it on
        # never touches cuBLAS/cuDNN. Turn it off and drain the lazy segments.
        segments, _info = self._model.transcribe(
            numpy.zeros(SAMPLE_RATE, numpy.float32),
            language="en",
            vad_filter=False,
            condition_on_previous_text=False,
        )
        list(segments)


_announced = False


def _announce_load() -> None:
    global _announced
    if not _announced:
        _announced = True
        print("Loading speech model (first run downloads it, ~1.5 GB)")


def _load_gpu() -> Transcriber:
    _announce_load()
    from faster_whisper import WhisperModel

    return WhisperTranscriber(
        WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16"),
        "cuda",
        "large-v3-turbo",
    )


def _load_cpu() -> Transcriber:
    _announce_load()
    from faster_whisper import WhisperModel

    return WhisperTranscriber(
        WhisperModel("small.en", device="cpu", compute_type="int8"), "cpu", "small.en"
    )


def load_transcriber(
    device: str = "auto",
    *,
    load_gpu: Callable[[], Transcriber] = _load_gpu,
    load_cpu: Callable[[], Transcriber] = _load_cpu,
    warn: Callable[[str], None] = print,
) -> Transcriber:
    """`auto` tries the GPU (load plus a 1 s warm-up) and falls back to the CPU."""
    if device == "cpu":
        return load_cpu()
    if device == "cuda":
        gpu = load_gpu()
        gpu.warm_up()
        return gpu
    try:
        gpu = load_gpu()
        gpu.warm_up()
        return gpu
    except Exception as e:  # noqa: BLE001 - any GPU failure means use the CPU
        reason = " ".join(str(e).split()) or type(e).__name__
        warn(f"GPU speech-to-text unavailable ({reason}); using CPU")
        return load_cpu()
