"""Speech-to-text checks: WAV decoding, clip and transcript sanity, GPU/CPU fallback."""

import io
import wave

import numpy
import pytest

from voice.stt import (
    Transcript,
    clip_problem,
    decode_wav,
    load_transcriber,
    transcript_problem,
)


def wav(samples=None, *, rate=16_000, channels=1, sampwidth=2) -> bytes:
    if samples is None:
        samples = numpy.zeros(rate, numpy.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        w.writeframes(samples.tobytes() if sampwidth == 2 else bytes(len(samples)))
    return buf.getvalue()


def tone(seconds: float, amplitude: float = 0.5) -> numpy.ndarray:
    t = numpy.arange(int(16_000 * seconds)) / 16_000
    return (amplitude * numpy.sin(2 * numpy.pi * 440 * t)).astype(numpy.float32)


def test_decode_wav_roundtrip():
    pcm = (tone(1.0, 0.5) * 32767).astype(numpy.int16)
    out = decode_wav(wav(pcm))
    assert out.dtype == numpy.float32
    assert out.shape == (16_000,)
    assert abs(float(out.max()) - 0.5) < 0.01


def test_decode_wav_rejects_wrong_format():
    for bad in [
        b"",
        b"ID3 not a wav",
        wav(rate=44_100),
        wav(channels=2),
        wav(sampwidth=1),
    ]:
        with pytest.raises(ValueError):
            decode_wav(bad)


def test_clip_problem():
    assert clip_problem(tone(0.3)) == "too short"
    assert clip_problem(numpy.zeros(16_000, numpy.float32)) == "too quiet"
    assert clip_problem(tone(1.0)) is None


@pytest.mark.parametrize(
    "text",
    ["", "   ", "...", "Thank you for watching.", "thanks for watching!", "you", "Um."],
)
def test_junk_transcripts_dropped(text):
    assert transcript_problem(Transcript(text, (0.1,))) == "didn't catch that"


def test_high_no_speech_dropped():
    assert (
        transcript_problem(Transcript("delete the task", (0.9, 0.8)))
        == "didn't catch that"
    )


def test_real_sentences_pass():
    assert (
        transcript_problem(Transcript("Thank you, delete the dentist task.", (0.1,)))
        is None
    )
    assert transcript_problem(Transcript("What's on tomorrow?", (0.7, 0.1))) is None


class Fake:
    def __init__(self, fail=None):
        self.fail = fail

    def transcribe(self, samples):
        if self.fail:
            raise self.fail
        return Transcript("ok", (0.0,))


def test_gpu_load_failure_falls_back_to_cpu():
    cpu, warnings = Fake(), []

    def load_gpu():
        raise RuntimeError("no cuDNN")

    got = load_transcriber(
        load_gpu=load_gpu, load_cpu=lambda: cpu, warn=warnings.append
    )
    assert got is cpu
    assert len(warnings) == 1
    assert warnings[0].startswith("GPU speech-to-text unavailable (")
    assert "using CPU" in warnings[0] and "no cuDNN" in warnings[0]
    assert "\n" not in warnings[0]


def test_gpu_warmup_failure_falls_back_to_cpu():
    cpu, warnings = Fake(), []
    got = load_transcriber(
        load_gpu=lambda: Fake(RuntimeError("cublas missing")),
        load_cpu=lambda: cpu,
        warn=warnings.append,
    )
    assert got is cpu
    assert len(warnings) == 1
    assert warnings[0].startswith("GPU speech-to-text unavailable (")
    assert "cublas missing" in warnings[0]


def test_gpu_used_when_it_works():
    gpu = Fake()
    assert (
        load_transcriber(load_gpu=lambda: gpu, load_cpu=lambda: Fake(), warn=print)
        is gpu
    )


def test_forced_devices():
    cpu = Fake()

    def never():
        raise AssertionError("GPU must not load")

    assert load_transcriber("cpu", load_gpu=never, load_cpu=lambda: cpu) is cpu

    def broken():
        raise RuntimeError("no cuDNN")

    with pytest.raises(RuntimeError):
        load_transcriber("cuda", load_gpu=broken, load_cpu=lambda: cpu)
