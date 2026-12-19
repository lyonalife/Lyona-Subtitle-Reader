from pathlib import Path


source = Path(__file__).parent / 'source' / 'Lyona_Reader_BAT_1226'
sections = {
    'README.md': (
        '## Установка и первый запуск', '## Захват и область субтитров',
        '''## Первый запуск

1. Используйте Windows 10 версии 2004 или новее либо Windows 11 x64 с Windows PowerShell 5.1. В настройках **Время и язык → Язык и регион** добавьте русский язык и установите компонент **Оптическое распознавание текста**. Менять язык интерфейса Windows не требуется. [Компоненты Windows для языков](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/features-on-demand-language-fod).
2. Распакуйте весь ZIP в одну папку и запустите `Lyona Subtitle Reader.exe`. Окружения Python, библиотеки приложения и компоненты CUDA входят в папку `_internal`. При переносе копируйте всю папку сборки.
3. Главное окно открывается без GGUF. Для озвучки настройте Qwen или Inworld по инструкции ниже. GGUF скачиваются вручную.

Для локального Qwen используйте видеокарту NVIDIA с поддержкой CUDA 12, актуальный драйвер и процессор x64 с AVX2, FMA, F16C и BMI2. Оставьте несколько гигабайт для распакованной программы и моделей. Для карты видеозахвата при необходимости установите драйвер производителя. [Платформы нативного движка Qwen](https://pypi.org/project/realtimetts-qwen-native/0.2.0/).

''',
        'Области, роли, выбранное устройство и другие параметры сохраняются в `settings.json` рядом с программой.',
        'Области, роли, выбранное устройство и другие параметры сохраняются в `%LOCALAPPDATA%\\LyonaSubtitleReaderEXE1226\\settings.json`. Кнопка словаря произношения открывает пользовательскую копию в том же каталоге.',
    ),
    'README.en.md': (
        '## Install and launch', '## Capture and subtitle area',
        '''## First launch

1. Use 64-bit Windows 10 version 2004 or later or Windows 11 with Windows PowerShell 5.1. Open **Time & language → Language & region**, add Russian and install the **Optical character recognition** language feature. You can keep your current Windows display language. [Windows language features](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/features-on-demand-language-fod).
2. Extract the entire ZIP into one folder and run `Lyona Subtitle Reader.exe`. The `_internal` folder provides the Python runtimes, app libraries and CUDA components. Keep the whole folder together when moving the app.
3. The app opens without GGUF files. To hear speech, set up Qwen or Inworld as described below. Download the GGUF files manually.

For local Qwen speech, use a CUDA 12-capable NVIDIA GPU with a current driver and an x64 CPU with AVX2, FMA, F16C and BMI2. Allow several gigabytes for the extracted app and models. For capture cards, install the manufacturer's driver if necessary. [Qwen native runtime platforms](https://pypi.org/project/realtimetts-qwen-native/0.2.0/).

''',
        'Areas, roles, audio output and other preferences are saved in `settings.json` in the app folder.',
        'Areas, roles, audio output and other preferences are saved in `%LOCALAPPDATA%\\LyonaSubtitleReaderEXE1226\\settings.json`. The pronunciation dictionary button opens your editable copy in the same folder.',
    ),
}

for name, (start, end, instructions, original_settings, exe_settings) in sections.items():
    path = source / name
    text = path.read_text(encoding='utf-8')
    text = text[:text.index(start)] + instructions + text[text.index(end):]
    assert original_settings in text
    text = text.replace('BAT 1226', 'EXE 1226').replace(original_settings, exe_settings)
    text = text.replace('LyonaSubtitleReaderBAT1226', 'LyonaSubtitleReaderEXE1226')
    path.write_text(text, encoding='utf-8')
