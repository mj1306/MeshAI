import tempfile
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

SAMPLE_RATE = 16_000
CHANNELS = 1


def record_until_enter() -> Path:
    """
    Push-to-talk over the terminal. 
    Enter starts, Enter stops.
    """
    frames: list[np.ndarray] = []

    def callback(indata, _frame_count, _time_info, _status):
        frames.append(indata.copy())

    input("Press Enter to start recording...")
    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32", callback=callback
    )
    stream.start()
    input("Recording... press Enter to stop.")
    stream.stop()
    stream.close()

    audio = np.concatenate(frames, axis=0) if frames else np.zeros((0, CHANNELS))
    out_path = Path(tempfile.gettempdir()) / "mesh_capture.wav"
    sf.write(out_path, audio, SAMPLE_RATE)
    return out_path
