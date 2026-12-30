"""Read dedicated VRAM of one child PID using Windows performance counters."""
import ctypes as ct
from ctypes import wintypes
import os


class _Value(ct.Structure):
    _fields_=[("status",wintypes.DWORD),("bytes",ct.c_longlong)]


class _Item(ct.Structure):
    _fields_=[("instance",ct.c_wchar_p),("value",_Value)]


def _check(status):
    if status:raise OSError("GPU counter unavailable")


class VoiceMemory:
    """The UI owns this query. Never start a speech worker to measure memory."""
    def __init__(self):
        self._query=None
        self._counter=None
        self._pdh=None

    def close(self):
        if self._query:self._pdh.PdhCloseQuery(self._query)
        self._query=None
        self._counter=None

    def _open(self):
        self._pdh=ct.WinDLL("pdh",winmode=0x800)
        self._query=ct.c_void_p()
        self._counter=ct.c_void_p()
        _check(self._pdh.PdhOpenQueryW(None,0,ct.byref(self._query)))
        path=r"\GPU Process Memory(*)\Dedicated Usage"
        _check(self._pdh.PdhAddEnglishCounterW(self._query,path,0,ct.byref(self._counter)))

    def read(self,pid):
        if not pid:
            self.close()
            return 0
        if os.name!="nt":return None
        try:
            if not self._query:self._open()
            _check(self._pdh.PdhCollectQueryData(self._query))
            size,count=wintypes.DWORD(),wintypes.DWORD()
            args=(self._counter,0x400,ct.byref(size),ct.byref(count))  # PDH_FMT_LARGE
            status=self._pdh.PdhGetFormattedCounterArrayW(*args,None)
            if status & 0xffffffff != 0x800007d2:return None  # PDH_MORE_DATA
            data=ct.create_string_buffer(size.value)
            _check(self._pdh.PdhGetFormattedCounterArrayW(*args,data))
            rows=ct.cast(data,ct.POINTER(_Item))
            prefix=f"pid_{pid}_"
            return sum(rows[i].value.bytes for i in range(count.value)
                       if rows[i].instance and rows[i].instance.lower().startswith(prefix)
                       and rows[i].value.status in (0,1))
        except (OSError,AttributeError,ValueError):
            self.close()
            return None

