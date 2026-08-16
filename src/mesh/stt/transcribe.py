from pathlib import Path

from faster_whisper import WhisperModel


class Transcriber:
    def __init__(self, 
                 model_size: str = "small") -> None:
        
        self._model = WhisperModel(model_size, device="cpu", compute_type="int8")

    def transcribe(self, audio_path: Path) -> str:
        segments, _info = self._model.transcribe(str(audio_path), beam_size=5)
        return " ".join(segment.text.strip() for segment in segments).strip()
