import ctypes
from typing import Optional

import hid

from readers.models import BatteryReading

_BATTERY_DEVTYPE_GAMEPAD = 0x00
_BATTERY_TYPE_DISCONNECTED = 0x00
_BATTERY_TYPE_WIRED = 0x01

_XINPUT_LEVEL_MAP: dict[int, tuple[int, str]] = {
    0: (10, "Crítico"),
    1: (35, "Baixo"),
    2: (70, "Médio"),
    3: (100, "Cheio"),
}

_SONY_VID = 0x054C
_DUALSHOCK4_PIDS = {0x05C4, 0x09CC}
_DUALSENSE_PIDS = {0x0CE6, 0x0DF2}


class _XInputBatteryInfo(ctypes.Structure):
    _fields_ = [
        ("BatteryType", ctypes.c_ubyte),
        ("BatteryLevel", ctypes.c_ubyte),
    ]


def _load_xinput() -> Optional[ctypes.WinDLL]:
    for dll_name in ("XInput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            lib = ctypes.windll.LoadLibrary(dll_name)
            if hasattr(lib, "XInputGetBatteryInformation"):
                return lib
        except OSError:
            continue
    return None


_XINPUT_DLL = _load_xinput()


def _read_xinput_controllers() -> list[BatteryReading]:
    if _XINPUT_DLL is None:
        return []

    readings: list[BatteryReading] = []
    for pad_idx in range(4):
        info = _XInputBatteryInfo()
        res = _XINPUT_DLL.XInputGetBatteryInformation(
            pad_idx, _BATTERY_DEVTYPE_GAMEPAD, ctypes.byref(info)
        )
        if res != 0 or info.BatteryType == _BATTERY_TYPE_DISCONNECTED:
            continue

        suffix = "" if pad_idx == 0 else f" #{pad_idx + 1}"
        if info.BatteryType == _BATTERY_TYPE_WIRED:
            readings.append(
                BatteryReading(
                    device_key=f"xinput:{pad_idx}",
                    device_name=f"Xbox Controller{suffix}",
                    percentage=100,
                    connected=True,
                    status_text="Conectado via cabo",
                    is_approximate=False,
                    device_type="controller",
                    is_charging=True,
                )
            )
            continue

        pct, label = _XINPUT_LEVEL_MAP.get(info.BatteryLevel, (0, "Desconhecido"))
        readings.append(
            BatteryReading(
                device_key=f"xinput:{pad_idx}",
                device_name=f"Xbox Controller{suffix}",
                percentage=pct,
                connected=True,
                status_text=label,
                is_approximate=True,
                device_type="controller",
            )
        )
    return readings


def _read_playstation_controllers() -> list[BatteryReading]:
    readings: list[BatteryReading] = []
    seen_paths: set[bytes] = set()

    for info in hid.enumerate(_SONY_VID, 0):
        pid = info.get("product_id", 0)
        if pid not in _DUALSHOCK4_PIDS and pid not in _DUALSENSE_PIDS:
            continue
        path = info.get("path")
        if not path or path in seen_paths:
            continue
        seen_paths.add(path)

        dev = hid.device()
        try:
            dev.open_path(path)
            dev.set_nonblocking(0)
            rep = dev.read(78, timeout_ms=120)
            if not rep:
                continue

            if pid in _DUALSENSE_PIDS:
                name = "DualSense Edge" if pid == 0x0DF2 else "DualSense"
                if rep[0] == 0x01 and len(rep) >= 55:
                    raw = rep[53]
                elif rep[0] == 0x31 and len(rep) >= 56:
                    raw = rep[54]
                else:
                    continue
                level = raw & 0x0F
                charge_state = (raw >> 4) & 0x0F
                pct = min(100, level * 10 + 5) if level < 10 else 100
                status = "Carregando" if charge_state == 1 else ("Carga completa" if charge_state == 2 else "")
            else:
                name = "DualShock 4"
                if rep[0] == 0x01 and len(rep) >= 32:
                    raw = rep[30]
                    is_cable = bool(raw & 0x10)
                    level = raw & 0x0F
                    pct = min(100, level * 10) if is_cable else min(100, level * 10 + 5)
                    status = "Carregando" if (is_cable and pct < 100) else ""
                elif rep[0] == 0x11 and len(rep) >= 34:
                    raw = rep[32]
                    level = raw & 0x0F
                    pct = min(100, level * 10 + 5)
                    status = ""
                else:
                    continue

            readings.append(
                BatteryReading(
                    device_key=f"sony:{pid:04x}",
                    device_name=name,
                    percentage=pct,
                    connected=True,
                    status_text=status,
                    device_type="controller",
                    is_charging=(status == "Carregando"),
                )
            )
        except OSError:
            continue
        finally:
            try:
                dev.close()
            except OSError:
                pass

    return readings


def read_all_gamepads() -> list[BatteryReading]:
    """Read battery status from all connected Xbox/XInput and PlayStation controllers."""
    return _read_xinput_controllers() + _read_playstation_controllers()
