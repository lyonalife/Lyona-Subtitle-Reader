"""Runtime data belonging to this copy of Lyona."""
import os
from portable_layout import APP_DIR as APP_DIR, DATA_DIR


def configure_runtime():
    temp = DATA_DIR / 'tmp'
    temp.mkdir(parents=True, exist_ok=True)
    cuda_cache = DATA_DIR / 'cuda-cache'
    cuda_cache.mkdir(exist_ok=True)
    os.environ.update({
        'TEMP': str(temp), 'TMP': str(temp),
        'CUDA_CACHE_PATH': str(cuda_cache),
        'NUMBA_CACHE_DIR': str(DATA_DIR / 'numba'),
        'XDG_CACHE_HOME': str(DATA_DIR / 'cache'),
        'HF_HOME': str(DATA_DIR / 'huggingface'),
        'HF_HUB_CACHE': str(DATA_DIR / 'huggingface' / 'hub'),
        'HUGGINGFACE_HUB_CACHE': str(DATA_DIR / 'huggingface' / 'hub'),
        'HF_ASSETS_CACHE': str(DATA_DIR / 'huggingface' / 'assets'),
        'HF_XET_CACHE': str(DATA_DIR / 'huggingface' / 'xet'),
        'TORCH_HOME': str(DATA_DIR / 'torch'),
        'PIP_CONFIG_FILE': os.devnull,
        'PIP_NO_CACHE_DIR': '1',
        'PYTHONNOUSERSITE': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
