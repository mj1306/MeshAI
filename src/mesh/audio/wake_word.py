import queue
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd
from openwakeword.model import Model

from mesh.logging import get_logger

logger = get_logger(__name__)

SAMPLE_RATE = 16_000
FRAME_SAMPLES = 1280


def _load_wake_word_model(model_dir: Path, wake_word_name: str) -> Model:
    """Load openWakeWord across 0.4 (bundled models) and 0.6+ APIs."""
    model_path = str(model_dir / f"{wake_word_name}.onnx")
    melspec = str(model_dir / "melspectrogram.onnx")
    embedding = str(model_dir / "embedding_model.onnx")
    try:
        # 0.6+: wakeword_models + shortened feature path kwargs
        return Model(
            wakeword_models=[model_path],
            inference_framework="onnx",
            melspec_model_path=melspec,
            embedding_model_path=embedding,
        )
    except TypeError:
        # 0.4: wakeword_model_paths + *_onnx_model_path kwargs
        return Model(
            wakeword_model_paths=[model_path],
            melspec_onnx_model_path=melspec,
            embedding_onnx_model_path=embedding,
        )


class WakeWordDetector:
    def __init__(self, model_dir: Path, wake_word_name: str, threshold: float = 0.5) -> None:
        self._model = _load_wake_word_model(model_dir, wake_word_name)
        self._wake_word_name = wake_word_name
        self._threshold = threshold
        self._paused = threading.Event()
        self._paused.set()
        self._needs_reset = threading.Event()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._needs_reset.set()
        self._paused.clear()

    def run(self, signal: threading.Event, stop: threading.Event) -> None:
        chunks: "queue.Queue[np.ndarray]" = queue.Queue()

        def callback(indata, _frame_count, _time_info, _status):
            if not self._paused.is_set():
                chunks.put_nowait(indata[:, 0].copy())

        stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16", callback=callback
        )
        stream.start()
        self.resume()
        buffer = np.zeros(0, dtype=np.int16)
        try:
            while not stop.is_set():
                if self._needs_reset.is_set():
                    self._needs_reset.clear()
                    self._model.reset()
                    buffer = np.zeros(0, dtype=np.int16)
                    while True:
                        try:
                            chunks.get_nowait()
                        except queue.Empty:
                            break

                try:
                    buffer = np.concatenate([buffer, chunks.get(timeout=0.05)])
                except queue.Empty:
                    continue

                while len(buffer) >= FRAME_SAMPLES:
                    frame, buffer = buffer[:FRAME_SAMPLES], buffer[FRAME_SAMPLES:]
                    scores = self._model.predict(frame)
                    if scores.get(self._wake_word_name, 0.0) >= self._threshold:
                        logger.info("wake_word_detected", score=scores[self._wake_word_name])
                        signal.set()
        finally:
            stream.stop()
            stream.close()
