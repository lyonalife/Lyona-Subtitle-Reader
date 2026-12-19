"""Own the Silero worker, including the Windows venv launcher and first-run installers."""
import ctypes as C
from ctypes import wintypes as W
from time import monotonic, sleep


class BasicLimits(C.Structure):
    _fields_ = [('process_time', C.c_int64), ('job_time', C.c_int64),
                ('flags', W.DWORD), ('min_working_set', C.c_size_t),
                ('max_working_set', C.c_size_t), ('process_limit', W.DWORD),
                ('affinity', C.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]


class ExtendedLimits(C.Structure):
    _fields_ = [('basic', BasicLimits), ('io_counters', C.c_uint64 * 6),
                ('process_memory', C.c_size_t), ('job_memory', C.c_size_t),
                ('peak_process_memory', C.c_size_t), ('peak_job_memory', C.c_size_t)]


class Accounting(C.Structure):
    _fields_ = [('times', C.c_int64 * 4), ('faults', W.DWORD),
                ('processes', W.DWORD), ('active_processes', W.DWORD),
                ('terminated_processes', W.DWORD)]


kernel = C.WinDLL('kernel32', use_last_error=True)
for name, result, arguments in (
    ('CreateJobObjectW', W.HANDLE, (C.c_void_p, W.LPCWSTR)),
    ('SetInformationJobObject', W.BOOL, (W.HANDLE, C.c_int, C.c_void_p, W.DWORD)),
    ('AssignProcessToJobObject', W.BOOL, (W.HANDLE, W.HANDLE)),
    ('OpenProcess', W.HANDLE, (W.DWORD, W.BOOL, W.DWORD)),
    ('TerminateJobObject', W.BOOL, (W.HANDLE, W.UINT)),
    ('QueryInformationJobObject', W.BOOL, (W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.c_void_p)),
    ('WaitForSingleObject', W.DWORD, (W.HANDLE, W.DWORD)),
    ('CloseHandle', W.BOOL, (W.HANDLE,)),
):
    function = getattr(kernel, name)
    function.restype = result
    function.argtypes = arguments


class WindowsJob:
    def __init__(self, pid):
        self.handle = kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        try:
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(self.handle, 9, C.byref(limits), C.sizeof(limits)):
                raise C.WinError(C.get_last_error())
            process = kernel.OpenProcess(0x101, False, pid)  # SET_QUOTA | TERMINATE
            if not process:
                raise C.WinError(C.get_last_error())
            try:
                if not kernel.AssignProcessToJobObject(self.handle, process):
                    raise C.WinError(C.get_last_error())
            finally:
                kernel.CloseHandle(process)
        except BaseException:
            self.close()
            raise

    def _active_pids(self):
        capacity = 8
        while True:
            data = C.create_string_buffer(8 + capacity * C.sizeof(C.c_size_t))
            if kernel.QueryInformationJobObject(self.handle, 3, data, len(data), None):
                _, listed = (W.DWORD * 2).from_buffer(data)
                return list((C.c_size_t * listed).from_buffer(data, 8))
            if C.get_last_error() != 234:  # ERROR_MORE_DATA
                raise C.WinError(C.get_last_error())
            capacity *= 2

    def stop(self):
        # The Job's active count can drop before a terminating process signals exit.
        handles = []
        try:
            for pid in self._active_pids():
                process = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
                if process:
                    handles.append(process)
                elif C.get_last_error() not in (87, 1168):  # Already exited
                    raise C.WinError(C.get_last_error())
            if not kernel.TerminateJobObject(self.handle, 1):
                raise C.WinError(C.get_last_error())
            deadline = monotonic() + 3
            for process in handles:
                remaining_ms = max(0, round((deadline - monotonic()) * 1000))
                status = kernel.WaitForSingleObject(process, remaining_ms)
                if status == 0xFFFFFFFF:
                    raise C.WinError(C.get_last_error())
                if status != 0:
                    raise RuntimeError('Не удалось завершить процессы Silero.')
            accounting = Accounting()
            while True:
                if not kernel.QueryInformationJobObject(
                    self.handle, 1, C.byref(accounting), C.sizeof(accounting), None
                ):
                    raise C.WinError(C.get_last_error())
                if not accounting.active_processes:
                    break
                if monotonic() >= deadline:
                    raise RuntimeError('Не удалось завершить процессы Silero.')
                sleep(0.005)
        finally:
            for process in handles:
                kernel.CloseHandle(process)
        self.close()

    def close(self):
        if self.handle:
            kernel.CloseHandle(self.handle)
            self.handle = None
