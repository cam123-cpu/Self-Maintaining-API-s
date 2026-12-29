"""A Windows job object: the one reliable way to kill a whole process tree, orphans included."""

import sys

if sys.platform == "win32":
    import ctypes
    import subprocess
    from ctypes import wintypes
    from typing import Self

    from sma.errors import RunnerError

    CREATE_SUSPENDED = 0x4
    _EXTENDED_LIMITS = 9  # JobObjectExtendedLimitInformation
    _KILL_ON_CLOSE = 0x2000
    _LIMIT_PROCESSES = 0x8
    _LIMIT_JOB_MEMORY = 0x200
    MAX_PROCESSES = 32
    MAX_MEMORY_BYTES = 2_000_000_000

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    class Job:
        def __init__(self) -> None:
            self._handle = _kernel32.CreateJobObjectW(None, None)
            if not self._handle:
                raise RunnerError("a job object could not be created")
            limits = _ExtendedLimits()
            basic = limits.BasicLimitInformation
            basic.LimitFlags = _KILL_ON_CLOSE | _LIMIT_PROCESSES | _LIMIT_JOB_MEMORY
            basic.ActiveProcessLimit = MAX_PROCESSES
            limits.JobMemoryLimit = MAX_MEMORY_BYTES
            size = ctypes.sizeof(limits)
            if not _kernel32.SetInformationJobObject(
                self._handle, _EXTENDED_LIMITS, ctypes.byref(limits), size
            ):
                self.close()
                raise RunnerError("the job object could not be limited")

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            self.close()

        def add_and_resume(self, process: subprocess.Popen[bytes]) -> None:
            handle = int(process._handle)  # type: ignore[attr-defined]
            if not _kernel32.AssignProcessToJobObject(self._handle, handle):
                raise RunnerError("the test process could not be put in a job object")
            if _ntdll.NtResumeProcess(handle) != 0:
                raise RunnerError("the test process could not be resumed")

        def kill(self) -> None:
            _kernel32.TerminateJobObject(self._handle, 1)

        def close(self) -> None:
            if self._handle:
                _kernel32.CloseHandle(self._handle)
                self._handle = None
