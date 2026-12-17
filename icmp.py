import os
import re
import time
import ctypes
import socket
import struct
import platform
import subprocess

PING_HOST_RE = re.compile(r'^[A-Za-z0-9.\-:]+$')
PING_TIME_RE = re.compile(r'(?:time|durata|tempo|zeit|temps)\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms', re.IGNORECASE)

_IS_WINDOWS = platform.system().lower() == "windows"
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_ICMP_PAYLOAD = b"LinkSentinelProICMP"


class IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Ttl", ctypes.c_ubyte),
        ("Tos", ctypes.c_ubyte),
        ("Flags", ctypes.c_ubyte),
        ("OptionsSize", ctypes.c_ubyte),
        ("OptionsData", ctypes.c_void_p),
    ]


class ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [
        ("Address", ctypes.c_uint32),
        ("Status", ctypes.c_uint32),
        ("RoundTripTime", ctypes.c_uint32),
        ("DataSize", ctypes.c_uint16),
        ("Reserved", ctypes.c_uint16),
        ("Data", ctypes.c_void_p),
        ("Options", IP_OPTION_INFORMATION),
    ]


_iphlpapi = None
if _IS_WINDOWS:
    try:
        _iphlpapi = ctypes.WinDLL("iphlpapi")
        _iphlpapi.IcmpCreateFile.restype = ctypes.c_void_p
        _iphlpapi.IcmpCreateFile.argtypes = []

        _iphlpapi.IcmpCloseHandle.restype = ctypes.c_bool
        _iphlpapi.IcmpCloseHandle.argtypes = [ctypes.c_void_p]

        _iphlpapi.IcmpSendEcho.restype = ctypes.c_uint32
        _iphlpapi.IcmpSendEcho.argtypes = [
            ctypes.c_void_p,                  # IcmpHandle
            ctypes.c_uint32,                  # DestinationAddress
            ctypes.c_void_p,                  # RequestData
            ctypes.c_uint16,                  # RequestSize
            ctypes.POINTER(IP_OPTION_INFORMATION),  # RequestOptions
            ctypes.c_void_p,                  # ReplyBuffer
            ctypes.c_uint32,                  # ReplySize
            ctypes.c_uint32,                  # Timeout (ms)
        ]
    except Exception:
        _iphlpapi = None


def extract_host(raw_url):
    """Estrae host/IP pulito da un URL o stringa target."""
    host = str(raw_url or "").strip()
    host = host.replace("https://", "").replace("http://", "").split('/')[0]
    if host.startswith("[") and "]" in host:
        host = host[1:host.index("]")]
    else:
        host = host.split(':')[0]
    return host.strip()


def _native_win32_icmp_ping(ip_str, timeout_ms=1000):
    """Esegue un ping ICMP nativo su Windows tramite iphlpapi.dll (zero ping.exe)."""
    if _iphlpapi is None:
        return None  # Segnala di usare fallback

    handle = _iphlpapi.IcmpCreateFile()
    if not handle or handle == _INVALID_HANDLE:
        return None  # Fallback se il driver ICMP non è accessibile

    try:
        dest_addr = struct.unpack("<I", socket.inet_aton(ip_str))[0]
        reply_size = ctypes.sizeof(ICMP_ECHO_REPLY) + len(_ICMP_PAYLOAD) + 16
        reply_buf = ctypes.create_string_buffer(reply_size)
        req_buf = ctypes.create_string_buffer(_ICMP_PAYLOAD, len(_ICMP_PAYLOAD))

        count = _iphlpapi.IcmpSendEcho(
            handle,
            dest_addr,
            req_buf,
            len(_ICMP_PAYLOAD),
            None,
            reply_buf,
            reply_size,
            int(timeout_ms),
        )
        if count > 0:
            reply = ICMP_ECHO_REPLY.from_buffer_copy(reply_buf.raw[:ctypes.sizeof(ICMP_ECHO_REPLY)])
            if reply.Status == 0:  # IP_SUCCESS
                return ("UPLINK OK", max(1, int(reply.RoundTripTime)))
        return ("CONNECTION FAILED", "N/A")
    finally:
        _iphlpapi.IcmpCloseHandle(handle)


def _subprocess_ping(host, timeout_ms=1000):
    """Fallback ping tramite comando di sistema (per Linux/macOS o IPv6)."""
    startupinfo = None
    creation_flags = 0
    if _IS_WINDOWS:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        command = ["ping", "-n", "1", "-w", str(int(timeout_ms)), host]
    else:
        sec = max(1, round(timeout_ms / 1000))
        command = ["ping", "-c", "1", "-W", str(sec), host]

    start = time.perf_counter()
    try:
        res = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            startupinfo=startupinfo,
            creationflags=creation_flags,
            text=True,
            timeout=max(2.0, timeout_ms / 1000.0 + 1.0),
        )
        elapsed_ms = max(1, round((time.perf_counter() - start) * 1000))
        out = res.stdout or ""
        if res.returncode == 0 and "ttl=" in out.lower():
            match = PING_TIME_RE.search(out)
            if match:
                val = float(match.group(2).replace(",", "."))
                latency = 1 if (match.group(1) == "<" and val <= 1) else max(1, round(val))
            else:
                latency = elapsed_ms
            return ("UPLINK OK", latency)
        return ("CONNECTION FAILED", "N/A")
    except Exception:
        return ("CONNECTION FAILED", "N/A")


def ping_host(raw_url, timeout_ms=1000):
    """
    Esegue il ping verso un host o IP.
    Su Windows IPv4 usa l'API nativa Win32 IcmpSendEcho senza lanciare ping.exe.
    """
    host = extract_host(raw_url)
    if not host or host.startswith("-") or not PING_HOST_RE.match(host):
        return ("CONNECTION FAILED", "N/A")

    if _IS_WINDOWS and _iphlpapi is not None:
        try:
            # Risolve eventuale hostname in IPv4 (se già IPv4, non fa query DNS)
            infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_RAW)
            if infos:
                ip_str = infos[0][4][0]
                native_res = _native_win32_icmp_ping(ip_str, timeout_ms=timeout_ms)
                if native_res is not None:
                    return native_res
        except socket.gaierror:
            # Potrebbe essere IPv6 oppure DNS non raggiungibile: controlla se risolve in IPv6
            try:
                socket.getaddrinfo(host, None, socket.AF_INET6)
            except socket.gaierror:
                return ("CONNECTION FAILED", "N/A")
        except Exception:
            pass

    return _subprocess_ping(host, timeout_ms=timeout_ms)
