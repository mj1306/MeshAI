import numpy as np
import sounddevice as sd

_SAMPLE_RATE = 24_000
_FADE_S = 0.01


def _tone(freq: float, duration_s: float, volume: float) -> np.ndarray:
    t = np.linspace(0, duration_s, int(_SAMPLE_RATE * duration_s), endpoint=False)
    wave = np.sin(2 * np.pi * freq * t)
    fade_samples = min(len(wave) // 2, max(1, int(_SAMPLE_RATE * _FADE_S)))
    envelope = np.ones_like(wave)
    envelope[:fade_samples] = np.linspace(0, 1, fade_samples)
    envelope[-fade_samples:] = np.linspace(1, 0, fade_samples)
    return (wave * envelope * volume).astype(np.float32)


def play_listening_chime() -> None:
    notes = np.concatenate([_tone(587.33, 0.09, 0.2), _tone(783.99, 0.11, 0.2)])
    sd.play(notes, _SAMPLE_RATE)
    sd.wait()


def play_thinking_chime() -> None:
    sd.play(_tone(440.0, 0.08, 0.15), _SAMPLE_RATE)
