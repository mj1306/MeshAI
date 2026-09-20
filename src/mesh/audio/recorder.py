import queue
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf
from openwakeword.vad import VAD

SAMPLE_RATE = 16_000
CHANNELS = 1
_VAD_FRAME_SAMPLES = 480

# cap for recordings with no VAD, so a stray click can't leave the mic open
MAX_UNGATED_RECORDING_S = 30.0


def wait_for_start(signal: threading.Event) -> None:
    signal.wait()
    signal.clear()


def _wait_for_silence_or_signal(
    vad: VAD,
    chunks: "queue.Queue[np.ndarray]",
    signal: threading.Event,
    vad_threshold: float,
    silence_duration_s: float,
    speech_timeout_s: float | None = None,
) -> None:
    frame_duration_s = _VAD_FRAME_SAMPLES / SAMPLE_RATE
    silence_frames_needed = int(silence_duration_s / frame_duration_s)
    consecutive_silence = 0
    speech_started = False
    buffer = np.zeros(0, dtype=np.int16)
    start_time = time.monotonic()

    while not signal.is_set():
        if (
            speech_timeout_s is not None
            and not speech_started
            and time.monotonic() - start_time >= speech_timeout_s
        ):
            return

        try:
            chunk = chunks.get(timeout=0.05)
        except queue.Empty:
            continue
        buffer = np.concatenate([buffer, chunk])

        while len(buffer) >= _VAD_FRAME_SAMPLES and not signal.is_set():
            frame, buffer = buffer[:_VAD_FRAME_SAMPLES], buffer[_VAD_FRAME_SAMPLES:]
            vad(frame, frame_size=_VAD_FRAME_SAMPLES)
            is_speech = vad.prediction_buffer[-1] >= vad_threshold

            if is_speech:
                speech_started = True
                consecutive_silence = 0
            elif speech_started:
                consecutive_silence += 1
                if consecutive_silence >= silence_frames_needed:
                    signal.set()
                    return


def record_until_signal(
    signal: threading.Event,
    vad: VAD | None = None,
    vad_threshold: float = 0.5,
    silence_duration_s: float = 1.2,
    speech_timeout_s: float | None = None,
) -> Path:
    frames: list[np.ndarray] = []
    vad_chunks: "queue.Queue[np.ndarray]" = queue.Queue()

    def callback(indata, _frame_count, _time_info, _status):
        frames.append(indata.copy())
        if vad is not None:
            vad_chunks.put_nowait((indata[:, 0] * 32767).astype(np.int16))

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32", callback=callback
    )
    stream.start()

    if vad is not None:
        _wait_for_silence_or_signal(
            vad, vad_chunks, signal, vad_threshold, silence_duration_s, speech_timeout_s
        )
    else:
        signal.wait(timeout=MAX_UNGATED_RECORDING_S)
    signal.clear()

    stream.stop()
    stream.close()

    audio = np.concatenate(frames, axis=0) if frames else np.zeros((0, CHANNELS))
    out_path = Path(tempfile.gettempdir()) / "mesh_capture.wav"
    sf.write(out_path, audio, SAMPLE_RATE)
    return out_path
