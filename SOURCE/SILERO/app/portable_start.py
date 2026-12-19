"""Start the existing Lyona UI in the EXE's private Python runtime."""
import os
import platform
import sys
import threading
import traceback
from datetime import datetime

from portable_layout import LOG_DIR, enable_long_import_paths

enable_long_import_paths()


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / 'lyona.log'
    if log.exists() and log.stat().st_size > 1_000_000:
        log.replace(LOG_DIR / 'lyona.previous.log')
    with log.open('a', encoding='utf-8', buffering=1) as stream:
        sys.stdout = sys.stderr = stream
        try:
            print(f'\n{datetime.now().astimezone().isoformat(timespec="seconds")} · EXE Silero · {platform.platform()}')
            print(f'Python {platform.python_version()}, {platform.machine()}, isolated={sys.flags.isolated}')
            os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'
            threading.excepthook = lambda args: traceback.print_exception(
                args.exc_type, args.exc_value, args.exc_traceback, file=stream)
            import subtitle_reader
            subtitle_reader.main()
            print('Lyona завершена.')
        except Exception:
            traceback.print_exc()
            return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
