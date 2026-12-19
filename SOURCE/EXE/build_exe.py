from pathlib import Path
import os
import shutil
import subprocess
import sys
from zipfile import ZipFile


WORK = Path(__file__).resolve().parent
SOURCE = WORK / 'source' / 'Lyona_Reader_BAT_1226'
DIST = WORK / 'dist' / 'Lyona_Reader_EXE_1226'
INTERNAL = DIST / '_internal'


def build_runtime(kind, requirements):
    runtime = INTERNAL / kind
    with ZipFile(WORK / 'python-3.11.9-embed-amd64.zip') as archive:
        assert archive.testzip() is None
        for member in archive.namelist():
            if member not in ('pythonw.exe', 'python.cat'):
                archive.extract(member, runtime)
    paths = ['python311.zip', '.', 'site-packages', r'..\app']
    if kind == 'gui':
        paths.insert(2, 'Lib')
    (runtime / 'python311._pth').write_text('\n'.join(paths) + '\n', encoding='ascii')

    subprocess.run([
        sys.executable, '-B', '-m', 'pip', 'install', '--disable-pip-version-check',
        '--no-index', '--find-links', str(WORK / 'wheels'), '--only-binary=:all:',
        '--no-compile', '--target', str(runtime / 'site-packages'),
        '-r', str(SOURCE / requirements),
    ], check=True)
    scripts = runtime / 'site-packages' / 'bin'
    if scripts.is_dir():
        shutil.rmtree(scripts)


if __name__ == '__main__':
    assert sys.version_info[:3] == (3, 11, 9)
    DIST.mkdir(parents=True, exist_ok=False)
    app = INTERNAL / 'app'
    app.mkdir(parents=True)
    for path in SOURCE.iterdir():
        if path.suffix in ('.py', '.ps1', '.json') or path.name == 'qwen_assets':
            target = app / path.name
        elif path.name in ('LICENSE', 'LICENSES', 'README.md', 'README.en.md',
                           'requirements.txt', 'requirements-qwen.txt'):
            target = DIST / path.name
        else:
            continue
        if path.is_dir():
            shutil.copytree(path, target)
        else:
            shutil.copy2(path, target)

    for kind, requirements in [('gui', 'requirements.txt'), ('voice', 'requirements-qwen.txt')]:
        build_runtime(kind, requirements)

    python_home = Path(sys.base_prefix)
    gui = INTERNAL / 'gui'
    shutil.copytree(python_home / 'Lib' / 'tkinter', gui / 'Lib' / 'tkinter',
                    ignore=shutil.ignore_patterns('__pycache__', 'test'))
    for name in ('_tkinter.pyd', 'tcl86t.dll', 'tk86t.dll'):
        shutil.copy2(python_home / 'DLLs' / name, gui / name)
    for version in ('tcl8.6', 'tk8.6', 'tcl8'):
        shutil.copytree(python_home / 'tcl' / version, gui / 'tcl' / version)
    with ZipFile(WORK / 'punkt_tab.zip') as archive:
        assert archive.testzip() is None
        archive.extractall(INTERNAL / 'voice' / 'nltk_data' / 'tokenizers')

    compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    subprocess.run([
        str(compiler), '/nologo', '/target:winexe', '/platform:x64', '/optimize+',
        '/reference:System.Windows.Forms.dll', '/out:' + str(DIST / 'Lyona Subtitle Reader.exe'),
        str(WORK / 'Launcher.cs'),
    ], check=True)
