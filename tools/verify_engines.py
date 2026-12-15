import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
with tempfile.TemporaryDirectory() as profile:
    os.environ["PAPER_TRANSLATE_HOME"] = profile
    import runtime
    if "--beta" in sys.argv:
        runtime.BETA = True
    runtime.prepare(False)
    subprocess.run([str(runtime.engine_python(False)), "-m", "unittest", "discover",
                    "-s", str(root/"work")], check=True)
    runtime.prepare(True)
    subprocess.run([str(runtime.engine_python(True)), "-m", "unittest", "discover",
                    "-s", str(root/"work"), "-p", "test_mineru_math.py"], check=True)
