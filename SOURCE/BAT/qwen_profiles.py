"""Local model files and reference audio for Qwen voices."""
import os
from pathlib import Path

from qwen_candidates import REFERENCE_VARIANTS

BASE = Path(__file__).resolve().parent


MODEL_FILENAMES = ('qwen-talker-1.7b-base-Q8_0.gguf', 'qwen-tokenizer-12hz-Q8_0.gguf')
MODEL_DOWNLOAD_BASE = ('https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF/'
                       'resolve/b7ee2e8c7459c3bea99da23e3d178125a7d1713c/')


class MissingQwenModels(ValueError):
    def __init__(self, directory: Path, missing: list[str]):
        super().__init__(f'В папке {directory} не найдены файлы: ' + ', '.join(missing))


def qwen_models_directory(folder: str = '') -> Path:
    return Path(folder) if folder else Path(os.environ['LOCALAPPDATA']) / 'LyonaSubtitleReader' / 'models'


def qwen_model_files(folder: str = '') -> tuple[Path, Path]:
    directory = qwen_models_directory(folder)
    talker, codec = (directory / name for name in MODEL_FILENAMES)
    missing = [path.name for path in (talker, codec) if not path.is_file()]
    if missing:
        raise MissingQwenModels(directory, missing)
    return talker, codec


def voice_profile(model: str, folder: str = '') -> dict:
    name, ref_text = REFERENCE_VARIANTS[model]
    data_dir = Path(os.environ['LOCALAPPDATA']) / 'LyonaSubtitleReader'
    sample = BASE / 'qwen_assets' / 'voice_candidates' / f'{name}.wav'
    talker, codec = qwen_model_files(folder)
    if not sample.is_file():
        raise ValueError(f'Не найден файл профиля Qwen 1.7B: {sample}')
    return {
        'sample': sample,
        'name': name,
        'ref_text': ref_text,
        'engine': {
            'model_id': 'Qwen/Qwen3-TTS-12Hz-1.7B-Base',
            'quant': 'Q8_0',
            'talker_path': talker,
            'codec_path': codec,
            'local_files_only': True,
            'voice_cache_dir': data_dir.with_name('LyonaSubtitleReaderBAT1226') / 'voices' / 'cache',
            'seed': 42,
            'temperature': 0.72,
            'top_k': 35,
        },
    }
