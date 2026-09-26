from pathlib import Path

import ctranslate2
from faster_whisper import WhisperModel

from mesh.gpu import configure_cuda_dll_search_path
from mesh.logging import get_logger

logger = get_logger(__name__)

configure_cuda_dll_search_path()


class Transcriber:
    def __init__(self,
                 model: str = "small") -> None:
        # A size name ("small") or a folder holding the converted model; see
        # storage/models.py whisper_model() for which one Mesh passes.
        self._model = self._load_model(model)

    @staticmethod
    def _load_model(model: str) -> WhisperModel:
        if ctranslate2.get_cuda_device_count() > 0:
            try:
                loaded = WhisperModel(model, device="cuda", compute_type="float16")
                logger.info("stt_device_selected", device="cuda")
                return loaded
            except Exception as exc:
                logger.warning("stt_cuda_unavailable", error=str(exc))

        logger.info("stt_device_selected", device="cpu")
        return WhisperModel(model, device="cpu", compute_type="int8")

    def transcribe(self, audio_path: Path) -> str:
        segments, _info = self._model.transcribe(str(audio_path), beam_size=5)
        return " ".join(segment.text.strip() for segment in segments).strip()
