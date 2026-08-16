from pathlib import Path

import sounddevice as sd
from kokoro_onnx import Kokoro


class Speaker:
    def __init__(self, 
                 model_path: Path, 
                 voices_path: Path, 
                 voice: str, 
                 speed: float = 1.0
                 ) -> None:
        
        self._kokoro = Kokoro(str(model_path), str(voices_path))
        self._voice = voice
        self._speed = speed

    def speak(self, text: str) -> None:
        audio, sample_rate = self._kokoro.create(
            text, voice=self._voice, speed=self._speed, lang="en-us"
        )
        sd.play(audio, sample_rate)
        sd.wait()
