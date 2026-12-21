#!/usr/bin/env python3
"""Windows HID backend using native Win32 SetupAPI + hid.dll via ctypes.

Zero external dependencies. Enumerates present HID device interfaces, inspects
VID/PID and HIDP_CAPS (UsagePage, FeatureReportByteLength, Feature Report IDs),
and streams SET_FEATURE frames via HidD_SetFeature."""
import ctypes
from ctypes import wintypes
import struct

IS_WINDOWS = hasattr(ctypes, "windll")

if IS_WINDOWS:
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    _hid = ctypes.WinDLL("hid", use_last_error=True)

    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    DIGCF_PRESENT = 0x00000002
    DIGCF_DEVICEINTERFACE = 0x00000010

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3

    HIDP_STATUS_SUCCESS = 0x00110000
    HidP_Feature = 2

    # Win32 error codes indicating device disconnect / firmware reset
    GONE_WIN_ERRORS = {
        2,     # ERROR_FILE_NOT_FOUND
        5,     # ERROR_ACCESS_DENIED (sometimes on surprise removal)
        6,     # ERROR_INVALID_HANDLE
        21,    # ERROR_NOT_READY
        31,    # ERROR_GEN_FAILURE
        1167,  # ERROR_DEVICE_NOT_CONNECTED
        1168,  # ERROR_NOT_FOUND
    }

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("InterfaceClassGuid", GUID),
            ("Flags", wintypes.DWORD),
            ("Reserved", ctypes.c_size_t),
        ]

    class HIDD_ATTRIBUTES(ctypes.Structure):
        _fields_ = [
            ("Size", wintypes.DWORD),
            ("VendorID", wintypes.USHORT),
            ("ProductID", wintypes.USHORT),
            ("VersionNumber", wintypes.USHORT),
        ]

    class HIDP_CAPS(ctypes.Structure):
        _fields_ = [
            ("Usage", wintypes.USHORT),
            ("UsagePage", wintypes.USHORT),
            ("InputReportByteLength", wintypes.USHORT),
            ("OutputReportByteLength", wintypes.USHORT),
            ("FeatureReportByteLength", wintypes.USHORT),
            ("Reserved", wintypes.USHORT * 17),
            ("NumberLinkCollectionNodes", wintypes.USHORT),
            ("NumberInputButtonCaps", wintypes.USHORT),
            ("NumberInputValueCaps", wintypes.USHORT),
            ("NumberInputDataIndices", wintypes.USHORT),
            ("NumberOutputButtonCaps", wintypes.USHORT),
            ("NumberOutputValueCaps", wintypes.USHORT),
            ("NumberOutputDataIndices", wintypes.USHORT),
            ("NumberFeatureButtonCaps", wintypes.USHORT),
            ("NumberFeatureValueCaps", wintypes.USHORT),
            ("NumberFeatureDataIndices", wintypes.USHORT),
        ]

    _hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
    _hid.HidD_GetHidGuid.restype = None

    _hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
    _hid.HidD_GetAttributes.restype = wintypes.BOOLEAN

    _hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    _hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN

    _hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
    _hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN

    _hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
    _hid.HidP_GetCaps.restype = ctypes.c_long

    _hid.HidP_GetValueCaps.argtypes = [
        ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.USHORT), ctypes.c_void_p
    ]
    _hid.HidP_GetValueCaps.restype = ctypes.c_long

    _hid.HidP_GetButtonCaps.argtypes = [
        ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.USHORT), ctypes.c_void_p
    ]
    _hid.HidP_GetButtonCaps.restype = ctypes.c_long

    _hid.HidD_SetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
    _hid.HidD_SetFeature.restype = wintypes.BOOLEAN

    _setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
    ]
    _setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p

    _setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
        wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)
    ]
    _setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOLEAN

    _setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
    ]
    _setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOLEAN

    _setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    _setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOLEAN

    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOLEAN


def open_handle(device_path, write=True):
    """Open a Windows HID device path. Falls back to query-only access (0) if
    write=False or if exclusive OS drivers hold R/W access."""
    access = (GENERIC_READ | GENERIC_WRITE) if write else 0
    h = _kernel32.CreateFileW(
        device_path, access, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None
    )
    if h == INVALID_HANDLE_VALUE:
        return None, ctypes.get_last_error()
    return h, 0


def close_handle(handle):
    if handle is not None and handle != INVALID_HANDLE_VALUE:
        _kernel32.CloseHandle(handle)


def _feature_report_ids(ppd, caps):
    """Extract declared feature Report IDs from preparsed data."""
    ids = set()
    # Both HIDP_VALUE_CAPS and HIDP_BUTTON_CAPS are 72 bytes, with ReportID at offset 2
    cap_size = 72
    if caps.NumberFeatureValueCaps > 0:
        n = wintypes.USHORT(caps.NumberFeatureValueCaps)
        buf = ctypes.create_string_buffer(n.value * cap_size)
        if _hid.HidP_GetValueCaps(HidP_Feature, buf, ctypes.byref(n), ppd) == HIDP_STATUS_SUCCESS:
            for i in range(n.value):
                ids.add(buf.raw[i * cap_size + 2])
    if caps.NumberFeatureButtonCaps > 0:
        n = wintypes.USHORT(caps.NumberFeatureButtonCaps)
        buf = ctypes.create_string_buffer(n.value * cap_size)
        if _hid.HidP_GetButtonCaps(HidP_Feature, buf, ctypes.byref(n), ppd) == HIDP_STATUS_SUCCESS:
            for i in range(n.value):
                ids.add(buf.raw[i * cap_size + 2])
    return ids


def enumerate_devices():
    """Yield dicts for every currently present HID interface on Windows:
    {path, usb, vid, pid, usage_page, usage, feature_len, report_ids, writable}."""
    if not IS_WINDOWS:
        return
    hid_guid = GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))
    dev_info = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if dev_info == INVALID_HANDLE_VALUE:
        return
    try:
        idx = 0
        iface_data = SP_DEVICE_INTERFACE_DATA()
        iface_data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
        cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        while _setupapi.SetupDiEnumDeviceInterfaces(
            dev_info, None, ctypes.byref(hid_guid), idx, ctypes.byref(iface_data)
        ):
            idx += 1
            req_size = wintypes.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info, ctypes.byref(iface_data), None, 0, ctypes.byref(req_size), None
            )
            if req_size.value < 6:
                continue
            detail_buf = ctypes.create_string_buffer(req_size.value)
            struct.pack_into("I", detail_buf, 0, cb_detail)
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                dev_info, ctypes.byref(iface_data), detail_buf, req_size.value, None, None
            ):
                continue
            path = ctypes.wstring_at(ctypes.addressof(detail_buf) + 4)

            writable = True
            h, _err = open_handle(path, write=True)
            if h is None:
                writable = False
                h, _err = open_handle(path, write=False)
                if h is None:
                    continue
            try:
                attrs = HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(HIDD_ATTRIBUTES)
                if not _hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                    continue
                ppd = ctypes.c_void_p()
                usage_page = usage = feature_len = 0
                report_ids = set()
                if _hid.HidD_GetPreparsedData(h, ctypes.byref(ppd)):
                    try:
                        caps = HIDP_CAPS()
                        if _hid.HidP_GetCaps(ppd, ctypes.byref(caps)) == HIDP_STATUS_SUCCESS:
                            usage_page = caps.UsagePage
                            usage = caps.Usage
                            feature_len = caps.FeatureReportByteLength
                            report_ids = _feature_report_ids(ppd, caps)
                    finally:
                        _hid.HidD_FreePreparsedData(ppd)
                usb = f"{attrs.VendorID:04x}:{attrs.ProductID:04x}"
                yield {
                    "path": path,
                    "usb": usb,
                    "vid": attrs.VendorID,
                    "pid": attrs.ProductID,
                    "usage_page": usage_page,
                    "usage": usage,
                    "feature_len": feature_len,
                    "report_ids": report_ids,
                    "writable": writable,
                }
            finally:
                close_handle(h)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(dev_info)


def matches_profile(info, profile):
    """True when this Windows HID interface matches the profile's USB ID and
    exposes its RGB feature report (Report ID + length on vendor usage page)."""
    if info["usb"] not in profile.usb_ids:
        return False
    if info["feature_len"] < profile.pkt_len:
        return False
    if info["report_ids"] and profile.report_id in info["report_ids"]:
        return True
    return info["usage_page"] >= 0xFF00 and info["feature_len"] == profile.pkt_len


def set_feature(handle, data):
    """Send a feature report via HidD_SetFeature. Raises OSError on failure."""
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    ok = _hid.HidD_SetFeature(handle, buf, len(data))
    if not ok:
        err = ctypes.get_last_error()
        e = OSError(err, ctypes.FormatError(err).strip())
        e.winerror = err
        raise e
