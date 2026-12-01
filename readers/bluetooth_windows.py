import asyncio
import ctypes
import uuid
from ctypes import wintypes
from typing import Optional

from readers.models import BatteryReading, DeviceType

_CM_GETIDLIST_FILTER_PRESENT = 0x00000100
_CM_LOCATE_DEVNODE_NORMAL = 0x00000000
_CR_SUCCESS = 0
_DEVPROP_TYPE_BYTE = 0x00000003
_DEVPROP_TYPE_UINT32 = 0x00000007
_DEVPROP_TYPE_STRING = 0x00000012


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", wintypes.ULONG),
    ]


def _make_propkey(d1: int, d2: int, d3: int, d4: tuple[int, ...], pid: int) -> _DEVPROPKEY:
    guid = _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
    return _DEVPROPKEY(guid, pid)


# {104EA319-6EE2-4701-BD47-8DDBF425BBE5}, 2  (Bluetooth/PnP Battery %)
_DEVPKEY_BATTERY = _make_propkey(
    0x104EA319, 0x6EE2, 0x4701, (0xBD, 0x47, 0x8D, 0xDB, 0xF4, 0x25, 0xBB, 0xE5), 2
)
# {A45C254E-DF1C-4EFD-8020-67D146A850E0}, 14 (FriendlyName)
_DEVPKEY_FRIENDLY_NAME = _make_propkey(
    0xA45C254E, 0xDF1C, 0x4EFD, (0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0), 14
)
# {B725F130-47EF-101A-A5F1-02608C9EEBAC}, 10 (Device Name fallback)
_DEVPKEY_NAME = _make_propkey(
    0xB725F130, 0x47EF, 0x101A, (0xA5, 0xF1, 0x02, 0x60, 0x8C, 0x9E, 0xEB, 0xAC), 10
)
# {A45C254E-DF1C-4EFD-8020-67D146A850E0}, 9 (Device Class)
_DEVPKEY_CLASS = _make_propkey(
    0xA45C254E, 0xDF1C, 0x4EFD, (0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0), 9
)

_CFG = ctypes.windll.cfgmgr32
_CFG.CM_Get_Device_ID_List_SizeW.argtypes = [
    ctypes.POINTER(wintypes.ULONG),
    wintypes.LPCWSTR,
    wintypes.ULONG,
]
_CFG.CM_Get_Device_ID_List_SizeW.restype = wintypes.ULONG

_CFG.CM_Get_Device_ID_ListW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.ULONG,
    wintypes.ULONG,
]
_CFG.CM_Get_Device_ID_ListW.restype = wintypes.ULONG

_CFG.CM_Locate_DevNodeW.argtypes = [
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPCWSTR,
    wintypes.ULONG,
]
_CFG.CM_Locate_DevNodeW.restype = wintypes.ULONG

_CFG.CM_Get_DevNode_PropertyW.argtypes = [
    wintypes.DWORD,
    ctypes.POINTER(_DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG),
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
    wintypes.ULONG,
]
_CFG.CM_Get_DevNode_PropertyW.restype = wintypes.ULONG


def _get_prop_byte(devinst: int, key: _DEVPROPKEY) -> Optional[int]:
    ptype = wintypes.ULONG(0)
    buf = (ctypes.c_ubyte * 8)()
    size = wintypes.ULONG(8)
    res = _CFG.CM_Get_DevNode_PropertyW(
        devinst, ctypes.byref(key), ctypes.byref(ptype), buf, ctypes.byref(size), 0
    )
    if res != _CR_SUCCESS or size.value < 1:
        return None
    if ptype.value in (_DEVPROP_TYPE_BYTE, _DEVPROP_TYPE_UINT32):
        val = int(buf[0])
        if 0 <= val <= 100:
            return val
    return None


def _get_prop_str(devinst: int, key: _DEVPROPKEY) -> str:
    ptype = wintypes.ULONG(0)
    size = wintypes.ULONG(512)
    buf = ctypes.create_unicode_buffer(256)
    res = _CFG.CM_Get_DevNode_PropertyW(
        devinst, ctypes.byref(key), ctypes.byref(ptype), buf, ctypes.byref(size), 0
    )
    if res == _CR_SUCCESS and ptype.value == _DEVPROP_TYPE_STRING:
        return buf.value.strip()
    return ""


def _infer_device_type(name: str, dev_class: str) -> DeviceType:
    low = name.lower()
    cls = dev_class.lower()
    if "mouse" in cls or any(w in low for w in ("mouse", "mx ", "viper", "deathadder", "basilisk")):
        return "mouse"
    if "keyboard" in cls or any(w in low for w in ("keyboard", "teclado", "keychron", "k380", "k780", "mx keys")):
        return "keyboard"
    if any(w in low for w in ("controller", "gamepad", "xbox", "dualsense", "dualshock", "8bitdo", "joy-con")):
        return "controller"
    return "headset"


def read_bluetooth_pnp_devices() -> list[BatteryReading]:
    """Read battery percentages exposed natively via Windows PnP (Bluetooth Classic/LE/HID)."""
    sz = wintypes.ULONG(0)
    if _CFG.CM_Get_Device_ID_List_SizeW(ctypes.byref(sz), None, _CM_GETIDLIST_FILTER_PRESENT) != _CR_SUCCESS:
        return []
    if sz.value <= 1:
        return []

    buf = ctypes.create_unicode_buffer(sz.value)
    if _CFG.CM_Get_Device_ID_ListW(None, buf, sz.value, _CM_GETIDLIST_FILTER_PRESENT) != _CR_SUCCESS:
        return []

    raw = ctypes.wstring_at(buf, sz.value)
    device_ids = [item for item in raw.split("\x00") if item]

    readings: list[BatteryReading] = []
    seen_names: set[str] = set()

    for dev_id in device_ids:
        upper = dev_id.upper()
        # Focus on Bluetooth / BLE / HID peripherals, skip laptop ACPI batteries
        if not (upper.startswith("BTH") or upper.startswith("HID\\")):
            continue

        devinst = wintypes.DWORD(0)
        if _CFG.CM_Locate_DevNodeW(ctypes.byref(devinst), dev_id, _CM_LOCATE_DEVNODE_NORMAL) != _CR_SUCCESS:
            continue

        pct = _get_prop_byte(devinst.value, _DEVPKEY_BATTERY)
        if pct is None:
            continue

        name = _get_prop_str(devinst.value, _DEVPKEY_FRIENDLY_NAME) or _get_prop_str(devinst.value, _DEVPKEY_NAME)
        if not name:
            continue
        # Clean common Windows Hands-Free / Avrcp suffixes
        clean_name = (
            name.replace(" Hands-Free AG Audio", "")
            .replace(" Hands-Free", "")
            .replace(" Stereo", "")
            .strip()
        )
        norm = clean_name.lower()
        if norm in seen_names:
            continue
        seen_names.add(norm)

        dev_class = _get_prop_str(devinst.value, _DEVPKEY_CLASS)
        dtype = _infer_device_type(clean_name, dev_class)

        readings.append(
            BatteryReading(
                device_key=f"bt:{norm}",
                device_name=clean_name,
                percentage=pct,
                connected=True,
                status_text="Bluetooth",
                device_type=dtype,
            )
        )

    return readings


_BATTERY_SERVICE_UUID = uuid.UUID("0000180f-0000-1000-8000-00805f9b34fb")
_BATTERY_LEVEL_UUID = uuid.UUID("00002a19-0000-1000-8000-00805f9b34fb")


async def _query_ble_gatt_async() -> list[BatteryReading]:
    from winrt.windows.devices.bluetooth import (
        BluetoothCacheMode,
        BluetoothConnectionStatus,
        BluetoothLEDevice,
    )
    from winrt.windows.devices.bluetooth.genericattributeprofile import GattCommunicationStatus
    from winrt.windows.devices.enumeration import DeviceInformation
    from winrt.windows.storage.streams import DataReader

    selector = BluetoothLEDevice.get_device_selector_from_connection_status(
        BluetoothConnectionStatus.CONNECTED
    )
    devs = await DeviceInformation.find_all_async(selector, [])
    readings: list[BatteryReading] = []

    for info in devs:
        name = (info.name or "").strip()
        if not name:
            continue
        ble = await BluetoothLEDevice.from_id_async(info.id)
        if ble is None:
            continue
        try:
            srvs_res = await ble.get_gatt_services_for_uuid_async(
                _BATTERY_SERVICE_UUID, BluetoothCacheMode.UNCACHED
            )
            if srvs_res.status != GattCommunicationStatus.SUCCESS or not srvs_res.services:
                continue
            for srv in srvs_res.services:
                chars_res = await srv.get_characteristics_for_uuid_async(
                    _BATTERY_LEVEL_UUID, BluetoothCacheMode.UNCACHED
                )
                if chars_res.status != GattCommunicationStatus.SUCCESS or not chars_res.characteristics:
                    continue
                val_res = await chars_res.characteristics[0].read_value_async(
                    BluetoothCacheMode.UNCACHED
                )
                if val_res.status != GattCommunicationStatus.SUCCESS or val_res.value is None:
                    continue
                reader = DataReader.from_buffer(val_res.value)
                pct = max(0, min(100, int(reader.read_byte())))
                readings.append(
                    BatteryReading(
                        device_key=f"ble:{name.lower()}",
                        device_name=name,
                        percentage=pct,
                        connected=True,
                        status_text="Bluetooth LE",
                        device_type=_infer_device_type(name, ""),
                    )
                )
                break
        finally:
            try:
                ble.close()
            except Exception:
                pass

    return readings


def _read_ble_gatt_devices() -> list[BatteryReading]:
    try:
        return asyncio.run(asyncio.wait_for(_query_ble_gatt_async(), timeout=2.5))
    except Exception:
        return []


def read_bluetooth_devices() -> list[BatteryReading]:
    """Read battery from both Windows PnP Bluetooth and BLE GATT Battery Service."""
    pnp = read_bluetooth_pnp_devices()
    seen = {r.device_name.lower() for r in pnp}
    for ble_r in _read_ble_gatt_devices():
        if ble_r.device_name.lower() not in seen:
            seen.add(ble_r.device_name.lower())
            pnp.append(ble_r)
    return pnp
