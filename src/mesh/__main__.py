# freeze_support() has to run before anything that can reach multiprocessing -
# scikit-learn/joblib (via openwakeword), huggingface_hub and onnxruntime all
# can. macOS starts subprocesses with the 'spawn' method, which re-executes
# sys.executable; in a frozen build that IS this app, so without this every
# child re-runs the whole program. Measured during the packaging spike: 167
# processes before it was killed. Harmless in a normal checkout.
import multiprocessing

multiprocessing.freeze_support()

import asyncio  # noqa: E402

from mesh.core.orchestrator import main  # noqa: E402

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
