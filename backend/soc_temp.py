"""soc_temp.py — read the Studio's sensors without root, read-only.
Prints JSON {"temps": {sensor: celsius}, "power_w": total system power, "gpu_pct": GPU busy %}.
Temperatures: IOHIDEventSystem. Power: the SMC's PSTR key (whole-Mac power, what the wall sees
for this Mac). GPU: IORegistry PerformanceStatistics "Device Utilization %". Each part is
optional: a failure leaves that field out. Used by the dashboard (server.py, pages.py)."""
import ctypes, ctypes.util, json, sys
cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
iokit = ctypes.cdll.LoadLibrary(ctypes.util.find_library("IOKit"))
vp, c_long = ctypes.c_void_p, ctypes.c_long
cf.CFDictionaryCreateMutable.restype = vp
cf.CFDictionaryCreateMutable.argtypes = [vp, c_long, vp, vp]
cf.CFDictionarySetValue.argtypes = [vp, vp, vp]
cf.CFNumberCreate.restype = vp
cf.CFNumberCreate.argtypes = [vp, ctypes.c_int, vp]
cf.CFStringCreateWithCString.restype = vp
cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
cf.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, c_long, ctypes.c_uint32]
cf.CFArrayGetCount.restype = c_long; cf.CFArrayGetCount.argtypes = [vp]
cf.CFArrayGetValueAtIndex.restype = vp; cf.CFArrayGetValueAtIndex.argtypes = [vp, c_long]
cf.CFRelease.argtypes = [vp]
iokit.IOHIDEventSystemClientCreate.restype = vp; iokit.IOHIDEventSystemClientCreate.argtypes = [vp]
iokit.IOHIDEventSystemClientSetMatching.argtypes = [vp, vp]
iokit.IOHIDEventSystemClientCopyServices.restype = vp; iokit.IOHIDEventSystemClientCopyServices.argtypes = [vp]
iokit.IOHIDServiceClientCopyProperty.restype = vp; iokit.IOHIDServiceClientCopyProperty.argtypes = [vp, vp]
iokit.IOHIDServiceClientCopyEvent.restype = vp; iokit.IOHIDServiceClientCopyEvent.argtypes = [vp, ctypes.c_int64, ctypes.c_int32, ctypes.c_int64]
iokit.IOHIDEventGetFloatValue.restype = ctypes.c_double; iokit.IOHIDEventGetFloatValue.argtypes = [vp, ctypes.c_int32]
UTF8 = 0x08000100
kCFTypeDictionaryKeyCallBacks = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
kCFTypeDictionaryValueCallBacks = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryValueCallBacks")
def cfstr(s): return cf.CFStringCreateWithCString(None, s.encode(), UTF8)
def cfnum(n):
    v = ctypes.c_int32(n); return cf.CFNumberCreate(None, 3, ctypes.byref(v))
def pystr(ref):
    if not ref: return None
    buf = ctypes.create_string_buffer(256)
    return buf.value.decode() if cf.CFStringGetCString(ref, buf, 256, UTF8) else None
def read():
    match = cf.CFDictionaryCreateMutable(None, 0, ctypes.addressof(kCFTypeDictionaryKeyCallBacks), ctypes.addressof(kCFTypeDictionaryValueCallBacks))
    cf.CFDictionarySetValue(match, cfstr("PrimaryUsagePage"), cfnum(0xff00))
    cf.CFDictionarySetValue(match, cfstr("PrimaryUsage"), cfnum(5))
    client = iokit.IOHIDEventSystemClientCreate(None)
    iokit.IOHIDEventSystemClientSetMatching(client, match)
    services = iokit.IOHIDEventSystemClientCopyServices(client)
    out = {}
    if services:
        for i in range(cf.CFArrayGetCount(services)):
            svc = cf.CFArrayGetValueAtIndex(services, i)
            name = pystr(iokit.IOHIDServiceClientCopyProperty(svc, cfstr("Product")))
            ev = iokit.IOHIDServiceClientCopyEvent(svc, 15, 0, 0)       # kIOHIDEventTypeTemperature
            if name and ev:
                t = iokit.IOHIDEventGetFloatValue(ev, 15 << 16)          # temperature level field
                if 0 < t < 150: out[name] = round(t, 1)
                cf.CFRelease(ev)
    return out

# --- Power (SMC) ---------------------------------------------------------------------------
import struct, subprocess, re
class _KeyInfo(ctypes.Structure):
    _fields_ = [("dataSize", ctypes.c_uint32), ("dataType", ctypes.c_uint32), ("dataAttributes", ctypes.c_uint8)]
class _Vers(ctypes.Structure):
    _fields_ = [("major", ctypes.c_uint8), ("minor", ctypes.c_uint8), ("build", ctypes.c_uint8), ("reserved", ctypes.c_uint8), ("release", ctypes.c_uint16)]
class _PLimit(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint16), ("length", ctypes.c_uint16), ("cpuPLimit", ctypes.c_uint32), ("gpuPLimit", ctypes.c_uint32), ("memPLimit", ctypes.c_uint32)]
class _KeyData(ctypes.Structure):
    _fields_ = [("key", ctypes.c_uint32), ("vers", _Vers), ("pLimitData", _PLimit), ("keyInfo", _KeyInfo),
                ("result", ctypes.c_uint8), ("status", ctypes.c_uint8), ("data8", ctypes.c_uint8), ("data32", ctypes.c_uint32), ("bytes", ctypes.c_uint8 * 32)]

def smc_float(key):
    """One SMC float key (e.g. PSTR, total system power in W), or None."""
    libc = ctypes.CDLL(None)
    task = ctypes.c_uint.in_dll(libc, "mach_task_self_").value
    iokit.IOServiceMatching.restype = vp; iokit.IOServiceMatching.argtypes = [ctypes.c_char_p]
    iokit.IOServiceGetMatchingService.restype = ctypes.c_uint; iokit.IOServiceGetMatchingService.argtypes = [ctypes.c_uint, vp]
    iokit.IOServiceOpen.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint)]
    iokit.IOConnectCallStructMethod.argtypes = [ctypes.c_uint, ctypes.c_uint, vp, ctypes.c_size_t, vp, ctypes.POINTER(ctypes.c_size_t)]
    iokit.IOServiceClose.argtypes = [ctypes.c_uint]
    svc = iokit.IOServiceGetMatchingService(0, iokit.IOServiceMatching(b"AppleSMC"))
    conn = ctypes.c_uint()
    if not svc or iokit.IOServiceOpen(svc, task, 0, ctypes.byref(conn)) != 0:
        return None
    try:
        def call(i):
            o = _KeyData(); n = ctypes.c_size_t(ctypes.sizeof(_KeyData))
            r = iokit.IOConnectCallStructMethod(conn.value, 2, ctypes.byref(i), ctypes.sizeof(_KeyData), ctypes.byref(o), ctypes.byref(n))
            return None if (r or o.result) else o
        k = struct.unpack(">I", key.encode())[0]
        i = _KeyData(); i.key = k; i.data8 = 9                      # get key info
        o = call(i)
        if not o or o.keyInfo.dataSize != 4 or struct.pack(">I", o.keyInfo.dataType) != b"flt ":
            return None
        i = _KeyData(); i.key = k; i.keyInfo.dataSize = 4; i.data8 = 5   # read key
        o = call(i)
        if not o:
            return None
        v = struct.unpack("<f", bytes(o.bytes[:4]))[0]
        return round(v, 1) if 0 <= v < 2000 else None
    finally:
        iokit.IOServiceClose(conn.value)

def gpu_pct():
    try:
        g = subprocess.run(["/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    m = re.search(r'"Device Utilization %"=(\d+)', g)
    return int(m.group(1)) if m else None

def read_all():
    out = {}
    for name, fn in (("temps", read), ("power_w", lambda: smc_float("PSTR")), ("gpu_pct", gpu_pct)):
        try:
            v = fn()
        except Exception:
            v = None
        if v is not None:
            out[name] = v
    return out

if __name__ == "__main__":
    json.dump(read_all(), sys.stdout)
