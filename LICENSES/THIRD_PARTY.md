# Компоненты портативной сборки

Исходники Lyona и лаунчера, скрипт компиляции лаунчера и файлы с версиями зависимостей входят в EXE-архив. В папке для GitHub [лицензия сборок Lyona](../SOURCE/LICENSE) находится в каталоге `SOURCE`, а оригинальные уведомления из пакетов — в [packages](packages).

| Компонент | Версия и условия |
| --- | --- |
| CPython, Tcl/Tk | Python 3.11.9 x64 и Tcl/Tk 8.6.12. [Лицензия CPython](Python-3.11.9-LICENSE.txt), [лицензия Tk](Tk-license.terms), [исходники CPython](https://www.python.org/downloads/release/python-3119/). |
| OBS WebSocket | obsws-python 1.8.1, GPL-3.0-only. Python-исходники библиотеки находятся в `runtime/packages/obsws_python` в EXE-архиве. [Лицензия из пакета](packages/obsws-python-1.8.1/licenses/LICENSE), [исходники проекта](https://github.com/aatikturk/obsws-python). |
| pygame и SDL | pygame 2.6.1 (LGPL-2.1), SDL 2.28.4, SDL_image 2.0.5, SDL_ttf 2.20.1 и SDL_mixer 2.6.2. Уведомления и LGPL находятся в `LICENSES/audio`. Исходные архивы pygame и SDL_mixer находятся в `LICENSES/source`. Библиотеки сохраняются отдельными DLL и расширениями, их можно заменить совместимыми сборками для отладки и модификации на условиях LGPL. |
| PyAudio и PortAudio | PyAudio 0.2.14 и PortAudio V19.7.0-devel из пакета PyAudio. [Лицензия PyAudio](packages/PyAudio-0.2.14/LICENSE.txt), [уведомление PortAudio](audio/PortAudio-LICENSE.txt), [исходники PortAudio](https://github.com/PortAudio/portaudio). |
| SoundFile | SoundFile 0.14.0 (BSD-3-Clause) и libsndfile 1.2.2 (LGPL-2.1). [Лицензия SoundFile](packages/soundfile-0.14.0/LICENSE), [лицензия libsndfile](audio/libsndfile-COPYING.txt), [уведомления о кодеках из пакета SoundFile](audio/SoundFile-license-notes.md), [исходный архив libsndfile](source/libsndfile-1.2.2.tar.gz). |
| Qwen Native | RealtimeTTS 0.8.10, realtimetts-qwen-native 0.2.0. Уведомления из пакетов и информация о лицензиях GGUF находятся в `LICENSES`. [RealtimeTTS](https://github.com/KoljaB/RealtimeTTS), [Qwen Native](https://github.com/KoljaB/realtimetts-qwen-native). |
| NVIDIA CUDA | CUDA Runtime 12.9.79, cuBLAS 12.9.2.10 и NVRTC 12.9.86. [Состав и оригинальные тексты NVIDIA EULA](runtime-NVIDIA-license-notes.md). |
| Microsoft Visual C++ Runtime | В EXE-архиве DLL среды выполнения поставляются с CPython и пакетом Qwen Native. [Условия распространения Microsoft Visual C++](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files). |
| NLTK | Код NLTK 3.10.4 распространяется с лицензией Apache-2.0. Для данных `punkt_tab` проект NLTK не подтверждает лицензию на распространение, поэтому EXE использует уже загруженный набор либо получает тот же файл с сервера NLTK при первом запуске. [Сведения NLTK о лицензиях данных](https://github.com/nltk/nltk_data/blob/gh-pages/LICENSE-OVERVIEW.md). |

Windows PowerShell, Windows OCR, Media Foundation и драйвер видеокарты предоставляет Windows или поставщик драйвера.
