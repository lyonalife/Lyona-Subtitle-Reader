"""Events and the startup gate used by Lyona's voice processes."""
import json
import sys

PREFIX = 'LYONA_EVENT::'


def emit(kind, **fields):
    print(PREFIX + json.dumps({'type': kind, **fields}, ensure_ascii=False), flush=True)


def await_worker_start():
    if sys.argv[-1] == '--wait':
        sys.argv.pop()
        if sys.stdin.buffer.readline().strip() != b'start':
            raise SystemExit(1)
