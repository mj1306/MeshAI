import queue
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import onnxruntime as rt
import sounddevice as sd
from kokoro_onnx import Kokoro

from mesh.gpu import configure_cuda_dll_search_path
from mesh.logging import get_logger

logger = get_logger(__name__)

configure_cuda_dll_search_path()

_PREFERRED_PROVIDERS = ["CUDAExecutionProvider", "CPUExecutionProvider"]

def _prepare_for_speech(text: str) -> str:
    """
    LLM replies are prompted to avoid markdown, but that's an
    instruction, not a guarantee - this makes sure it's actually unsayable
    syntax (asterisks, bullets, headers, links) never reaches the TTS
    engine even when the model doesn't fully comply.

    Normalizes degree symbol glued directly to numbers (e.g. "23.3°C", the shape
    any tool or search result quoting a temperature verbatim would
    naturally produce) - Kokoro misreads the decimal point
    as end-of-sentence when a non-letter symbol follows it with no space,
    rather than saying "point"."""
    text = re.sub(r"(\d)\s*°\s*C\b", r"\1 degrees Celsius", text)
    text = re.sub(r"(\d)\s*°\s*F\b", r"\1 degrees Fahrenheit", text)
    text = re.sub(r"(\d)\s*°", r"\1 degrees", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)  # links
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)  # headers
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)  # bullets
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)  # numbered lists
    text = re.sub(r"^\s*[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)  # horizontal rules
    text = re.sub(r"`([^`]+)`", r"\1", text)  # inline code
    text = re.sub(r"\*\*\*(.+?)\*\*\*", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*", r"\1", text)
    text = re.sub(r"___(.+?)___", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"_(.+?)_", r"\1", text)

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lines = [line if line[-1] in ".!?:" else line + "." for line in lines]
    return " ".join(lines)


class Speaker:
    def __init__(self,
                 model_path: Path,
                 voices_path: Path,
                 voice: str,
                 speed: float = 1.0,
                 volume: float = 1.0
                 ) -> None:

        available = rt.get_available_providers()
        providers = [p for p in _PREFERRED_PROVIDERS if p in available] or ["CPUExecutionProvider"]
        logger.info("tts_providers_selected", providers=providers)
        session_options = rt.SessionOptions()
        session_options.log_severity_level = 3  # errors only; CUDA EP is chatty at warning level
        session = rt.InferenceSession(
            str(model_path), sess_options=session_options, providers=providers
        )
        self._kokoro = Kokoro.from_session(session, str(voices_path))
        self._voice = voice
        self._speed = speed
        self._volume = volume

        # playback on its own thread so the next sentence synthesizes while this one plays
        self._audio_queue: "queue.Queue[tuple[np.ndarray, int, str, int]]" = queue.Queue()
        # bumped by stop(); anything queued under an older epoch gets dropped
        self._epoch = 0
        # called with each sentence as its audio starts (subtitles)
        self.on_play: Callable[[str], None] | None = None
        threading.Thread(target=self._playback_loop, daemon=True).start()

    def configure(
        self,
        voice: str | None = None,
        speed: float | None = None,
        volume: float | None = None,
    ) -> None:
        """
        Change the voice mid-run, from the console's settings page. Each of
        these is read afresh inside speak(), so the next sentence picks the
        new value up; anything already synthesized and queued still plays as
        it was made.
        """
        if voice is not None:
            self._voice = voice
        if speed is not None:
            self._speed = speed
        if volume is not None:
            self._volume = volume
        logger.info("tts_reconfigured", voice=self._voice, speed=self._speed, volume=self._volume)

    def _playback_loop(self) -> None:
        while True:
            audio, sample_rate, text, epoch = self._audio_queue.get()
            if epoch != self._epoch:
                self._audio_queue.task_done()
                continue
            logger.info("tts_playback_start")
            if self.on_play is not None:
                try:
                    self.on_play(text)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("tts_on_play_failed", error=str(exc))
            start = time.perf_counter()
            sd.play(audio, sample_rate)
            sd.wait()
            logger.info(
                "tts_playback_complete",
                duration_ms=round((time.perf_counter() - start) * 1000),
            )
            self._audio_queue.task_done()

    def speak(self, text: str) -> None:
        epoch = self._epoch
        logger.info("tts_synthesis_start", chars=len(text))
        start = time.perf_counter()
        audio, sample_rate = self._kokoro.create(
            _prepare_for_speech(text), voice=self._voice, speed=self._speed, lang="en-us"
        )
        logger.info(
            "tts_synthesis_complete",
            duration_ms=round((time.perf_counter() - start) * 1000),
        )
        if epoch != self._epoch:
            return  # stopped mid-synthesis
        if self._volume != 1.0:
            audio = np.clip(audio * self._volume, -1.0, 1.0)
        self._audio_queue.put((audio, sample_rate, text, epoch))

    def stop(self) -> None:
        """Stop playback and drop anything still queued."""
        self._epoch += 1
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break
            self._audio_queue.task_done()
        sd.stop()
        logger.info("tts_stopped")

    def wait_until_done(self) -> None:
        """Block until everything queued so far has finished playing."""
        self._audio_queue.join()
