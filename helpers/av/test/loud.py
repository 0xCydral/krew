"""Windows: how loud the system's own output is, and a stream that makes Windows turn other programs down.

Windows turns down what all others play while a program plays on the device for calls (asked for by that role), or says that
its sound is a call. `Meter` hears what is left of the others; `Silence` plays nothing, opened in one of the ways a program can."""
import ctypes, time, uuid
from ctypes import wintypes

RENDER = 0
CONSOLE, COMMUNICATIONS = 0, 2                     # ERole
OTHER, CALL = 0, 3                                 # AUDIO_STREAM_CATEGORY

ole = ctypes.OleDLL("ole32")
ole.CoTaskMemFree.argtypes, ole.CoTaskMemFree.restype = [ctypes.c_void_p], None

def guid(text): return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)

class Properties(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("offload", wintypes.BOOL), ("category", ctypes.c_int), ("options", ctypes.c_int)]

def call(it, index, *args, types=()):
    """Method number `index` of a COM object."""
    table = ctypes.cast(it, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[index])(it, *args)

def release(it):
    table = ctypes.cast(it, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(table[2])(it)

P = ctypes.c_void_p

def device(flow, role, by_id=False):
    """The system's own device: as it is given for that role, or the same one asked for by its id."""
    ole.CoInitializeEx(None, 0)
    found = P(); ole.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23, guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ctypes.byref(found))
    try:
        dev = P(); call(found, 4, flow, role, ctypes.byref(dev), types=(ctypes.c_int, ctypes.c_int, P))
        if not by_id: return dev
        name = P(); call(dev, 5, ctypes.byref(name), types=(P,)); again = P()
        try: call(found, 5, name, ctypes.byref(again), types=(P, P))
        finally: ole.CoTaskMemFree(name); release(dev)
        return again
    finally: release(found)

def activated(dev, iid):
    it = P(); call(dev, 3, guid(iid), 23, None, ctypes.byref(it), types=(P, wintypes.DWORD, P, P))
    return it

class Meter:
    def __init__(self):
        dev = device(RENDER, CONSOLE)
        try: self.it = activated(dev, "C02216F6-8C67-4B5B-9D00-D008E73E0064")
        finally: release(dev)
    def loudest(self, seconds):
        most, end = 0.0, time.monotonic() + seconds
        while time.monotonic() < end:
            v = ctypes.c_float(); call(self.it, 3, ctypes.byref(v), types=(P,)); most = max(most, v.value); time.sleep(0.01)
        return most
    def close(self): release(self.it)

class Silence:
    """Every program has one session with all its streams, and that stays a call's: only the first one opened tells anything."""
    def __init__(self, role, category, by_id=False):
        dev = device(RENDER, role, by_id)
        try: self.it = activated(dev, "726778CD-F60A-4EDA-82DE-E47610CD78AA")            # IAudioClient2
        finally: release(dev)
        p = Properties(ctypes.sizeof(Properties), 0, category, 0); call(self.it, 16, ctypes.byref(p), types=(P,))
        form = P(); call(self.it, 8, ctypes.byref(form), types=(P,))
        try: call(self.it, 3, 0, 0, 10000000, 0, form, None, types=(ctypes.c_int, wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong, P, P))
        finally: ole.CoTaskMemFree(form)
        call(self.it, 10)
    def close(self): call(self.it, 11); release(self.it)
