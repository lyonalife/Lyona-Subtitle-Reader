import hashlib
import io
import os
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
from urllib.request import urlopen
import zipfile

import subtitle_reader


PUNKT_URL = ('https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/'
             'packages/tokenizers/punkt_tab.zip')
PUNKT_SHA256 = 'e57f64187974277726a3417ca6f181ec5403676c717672eef6a748a7b20e0106'
PUNKT_FILES = ('abbrev_types.txt', 'collocations.tab', 'ortho_context.tab', 'sent_starters.txt')


def ensure_tokenizer():
    local = Path(os.environ['NLTK_DATA'])
    existing = Path(os.environ['APPDATA']) / 'nltk_data'
    for folder in (local, existing):
        english = folder / 'tokenizers' / 'punkt_tab' / 'english'
        if all((english / name).is_file() for name in PUNKT_FILES):
            return

    with urlopen(PUNKT_URL, timeout=12) as response:
        body = response.read(4_319_077)
    if hashlib.sha256(body).hexdigest() != PUNKT_SHA256:
        raise ValueError('Контрольная сумма punkt_tab не совпала.')
    target = local / 'tokenizers'
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        archive.extractall(target)


if __name__ == '__main__':
    try:
        ensure_tokenizer()
    except (OSError, ValueError, zipfile.BadZipFile):
        root = tk.Tk()
        root.withdraw()
        messagebox.showwarning('Данные NLTK',
                               'Не удалось подготовить данные NLTK для Qwen. Для первого запуска '
                               'Qwen подключитесь к интернету или распакуйте punkt_tab вручную '
                               'по инструкции в README. Inworld доступен без этих данных.',
                               parent=root)
        root.destroy()
    subtitle_reader.main()
