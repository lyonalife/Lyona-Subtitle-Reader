"""Start the existing reader using the runtimes shipped with the EXE."""
import ctypes
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from app_paths import APP_DIR, DATA_DIR, DICTIONARY_PATH, VOICE_PYTHON


def configure():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not DICTIONARY_PATH.exists():
        temporary = None
        try:
            with NamedTemporaryFile(dir=DATA_DIR, delete=False) as file:
                temporary = Path(file.name)
                file.write((APP_DIR / DICTIONARY_PATH.name).read_bytes())
            temporary.rename(DICTIONARY_PATH)
        except FileExistsError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    os.environ["NLTK_DATA"] = str(VOICE_PYTHON.parent / "nltk_data")
    os.environ["HF_HOME"] = str(DATA_DIR / "huggingface")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["NUMBA_CACHE_DIR"] = str(DATA_DIR / "numba")
    os.environ["QWENTTS_CPP_LIBRARY"] = str(
        VOICE_PYTHON.parent / "site-packages" / "qwentts_cpp" / "lib" / "qwen.dll"
    )
    os.environ["GGML_BACKEND"] = "CUDA0"


if __name__ == "__main__":
    try:
        configure()
        from subtitle_reader import main
        main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(
            None, f"Не удалось запустить Lyona Subtitle Reader.\n\n{exc}",
            "Lyona Subtitle Reader", 0x10,
        )
        raise
