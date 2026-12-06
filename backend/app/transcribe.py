"""Local speech-to-text with word timestamps (faster-whisper). Runs on CPU if no GPU."""
from __future__ import annotations

from pathlib import Path

from . import config

_model = None
_model_name = None


class TranscribeError(RuntimeError):
    pass


def _load(name: str):
    global _model, _model_name
    if _model is not None and _model_name == name:
        return _model
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:  # pragma: no cover
        raise TranscribeError("faster-whisper is not installed. Run: pip install -r backend/requirements.txt") from e
    device = config.WHISPER_DEVICE
    if device == "auto":
        try:
            import ctranslate2
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    compute = "float16" if device == "cuda" else "int8"
    try:
        _model = WhisperModel(name, device=device, compute_type=compute)
    except Exception as e:
        raise TranscribeError(
            f"Could not load Whisper model '{name}'. The first run downloads it from Hugging Face "
            f"(tiny.en ~75 MB, base.en ~145 MB). Check your internet connection or set ICOS_WHISPER_MODEL. ({e})") from e
    _model_name = name
    return _model


def _read_wav(wav: Path):
    """16 kHz mono PCM WAV -> float32 array. Avoids PyAV, whose API changes between versions."""
    import wave

    import numpy as np
    with wave.open(str(wav), "rb") as f:
        if f.getframerate() != 16000 or f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise TranscribeError("Expected 16 kHz mono 16-bit WAV from the extract step.")
        raw = f.readframes(f.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(wav: Path, model_name: str | None = None) -> dict:
    model = _load(model_name or config.WHISPER_MODEL)
    # VAD skips long silences, which is where Whisper tends to invent words ("All right. Yeah.")
    segments, info = model.transcribe(_read_wav(wav), word_timestamps=True, vad_filter=True,
                                      vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 200},
                                      condition_on_previous_text=False,
                                      # keep disfluencies so they can be cut
                                      initial_prompt="Umm, so, uh, I mean, like, you know.")
    words = []
    for seg in segments:
        for w in seg.words or []:
            txt = w.word.strip()
            if txt and float(w.probability) >= 0.05:  # near-zero confidence = hallucinated
                words.append({"w": txt, "s": round(float(w.start), 3), "e": round(float(w.end), 3),
                              "p": round(float(w.probability), 3)})
    return {"words": words, "language": info.language, "model": _model_name}
