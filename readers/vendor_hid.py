import threading
import time
from typing import Optional

import hid

from readers.models import BatteryReading, DeviceType

# Razer (VID 0x1532) wireless mice/keyboards supporting standard Razer 90-byte feature report
_RAZER_VID = 0x1532
_RAZER_WIRELESS_PIDS: dict[int, tuple[str, DeviceType]] = {
    0x007B: ("Razer Viper Ultimate", "mouse"),
    0x008A: ("Razer Viper Ultimate (Dongle)", "mouse"),
    0x00A6: ("Razer Viper V2 Pro", "mouse"),
    0x00AA: ("Razer Basilisk V3 Pro", "mouse"),
    0x0088: ("Razer DeathAdder V2 Pro", "mouse"),
    0x00B7: ("Razer DeathAdder V3 Pro", "mouse"),
    0x0090: ("Razer Orochi V2", "mouse"),
    0x0271: ("Razer BlackWidow V3 Pro", "keyboard"),
}

# SteelSeries (VID 0x1038) wireless headsets
_STEELSERIES_VID = 0x1038
_STEELSERIES_PIDS: dict[int, tuple[str, DeviceType, bytes]] = {
    0x12AD: ("SteelSeries Arctis 7", "headset", bytes([0x06, 0x18])),
    0x12C2: ("SteelSeries Arctis 9", "headset", bytes([0x06, 0x18])),
    0x2202: ("SteelSeries Arctis Nova 7", "headset", bytes([0x00, 0xB0])),
}

# HyperX (VID 0x0951 / 0x03F0) wireless headsets
_HYPERX_PIDS: dict[tuple[int, int], tuple[str, DeviceType]] = {
    (0x0951, 0x16C4): ("HyperX Cloud Flight", "headset"),
    (0x0951, 0x1718): ("HyperX Cloud II Wireless", "headset"),
    (0x03F0, 0x098D): ("HyperX Cloud Alpha Wireless", "headset"),
}

# Attack Shark X11 (2.4 GHz dongle VID 0x1D57, PID 0xFA60)
_ATTACK_SHARK_VID = 0x1D57
_ATTACK_SHARK_X11_PID = 0xFA60

# MCHOSE headsets (2.4 GHz M HUB protocol: usage_page 0xFF90, report 0x55)
_MCHOSE_DEVICES: dict[tuple[int, int], str] = {
    (0x291D, 0x385D): "MCHOSE V9 Pro",
    (0x3837, 0x6045): "MCHOSE X9",
}

_LISTENER_LOCK = threading.Lock()
_x11_state: dict[str, object] = {"started": False, "pct": None, "ts": 0.0}


def _read_razer() -> list[BatteryReading]:
    readings: list[BatteryReading] = []
    seen_pids: set[int] = set()

    for info in hid.enumerate(_RAZER_VID, 0):
        pid = info.get("product_id", 0)
        if pid not in _RAZER_WIRELESS_PIDS or pid in seen_pids:
            continue
        if info.get("interface_number", 0) != 0:
            continue
        path = info.get("path")
        if not path:
            continue

        dev = hid.device()
        try:
            dev.open_path(path)
            # 90-byte Razer protocol report (Report ID 0x00 + 90 bytes)
            buf = [0x00] * 91
            buf[1] = 0x00   # status
            buf[2] = 0x1F   # transaction id
            buf[6] = 0x02   # data size
            buf[7] = 0x07   # command class: battery
            buf[8] = 0x80   # command id: get battery level
            # CRC (XOR of bytes 3..88)
            crc = 0
            for b in buf[3:89]:
                crc ^= b
            buf[89] = crc

            dev.send_feature_report(buf)
            resp = dev.get_feature_report(0x00, 91)
            if len(resp) >= 11 and resp[1] == 0x02:
                pct = max(0, min(100, int(round((resp[10] / 255.0) * 100))))
                seen_pids.add(pid)
                name, dtype = _RAZER_WIRELESS_PIDS[pid]
                readings.append(
                    BatteryReading(
                        device_key=f"razer:{pid:04x}",
                        device_name=name,
                        percentage=pct,
                        connected=True,
                        status_text="",
                        device_type=dtype,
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


def _read_steelseries() -> list[BatteryReading]:
    readings: list[BatteryReading] = []
    seen_pids: set[int] = set()

    for info in hid.enumerate(_STEELSERIES_VID, 0):
        pid = info.get("product_id", 0)
        if pid not in _STEELSERIES_PIDS or pid in seen_pids:
            continue
        if info.get("usage_page", 0) not in (0xFF43, 0xFFC0, 0xFF00):
            continue
        path = info.get("path")
        if not path:
            continue

        name, dtype, cmd = _STEELSERIES_PIDS[pid]
        dev = hid.device()
        try:
            dev.open_path(path)
            dev.set_nonblocking(0)
            pkt = list(cmd) + [0x00] * (32 - len(cmd))
            dev.write(pkt)
            resp = dev.read(32, timeout_ms=150)
            if resp and len(resp) >= 4:
                pct = max(0, min(100, int(resp[2])))
                seen_pids.add(pid)
                readings.append(
                    BatteryReading(
                        device_key=f"steelseries:{pid:04x}",
                        device_name=name,
                        percentage=pct,
                        connected=True,
                        status_text="",
                        device_type=dtype,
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


def _read_hyperx() -> list[BatteryReading]:
    readings: list[BatteryReading] = []
    seen: set[tuple[int, int]] = set()

    for (vid, pid), (name, dtype) in _HYPERX_PIDS.items():
        if (vid, pid) in seen:
            continue
        for info in hid.enumerate(vid, pid):
            path = info.get("path")
            if not path:
                continue
            dev = hid.device()
            try:
                dev.open_path(path)
                dev.set_nonblocking(0)
                dev.write([0x21, 0xBB, 0x01] + [0x00] * 17)
                resp = dev.read(20, timeout_ms=150)
                if resp and len(resp) >= 5 and resp[0] == 0x21:
                    pct = max(0, min(100, int(resp[4])))
                    seen.add((vid, pid))
                    readings.append(
                        BatteryReading(
                            device_key=f"hyperx:{vid:04x}:{pid:04x}",
                            device_name=name,
                            percentage=pct,
                            connected=True,
                            status_text="",
                            device_type=dtype,
                        )
                    )
                    break
            except OSError:
                continue
            finally:
                try:
                    dev.close()
                except OSError:
                    pass

    return readings


def _x11_listener_loop() -> None:
    """Background listener capturing async Interrupt-IN battery packets from Attack Shark X11."""
    while True:
        candidates = [
            info
            for info in hid.enumerate(_ATTACK_SHARK_VID, _ATTACK_SHARK_X11_PID)
            if info.get("interface_number") == 2 and info.get("path")
        ]
        # Prefer usage_page 0x000A, then 0x000C, then others
        candidates.sort(key=lambda d: (0 if d.get("usage_page") == 0x000A else (1 if d.get("usage_page") == 0x000C else 2)))
        if not candidates:
            time.sleep(5.0)
            continue

        opened = False
        for info in candidates:
            dev = hid.device()
            try:
                dev.open_path(info["path"])
                dev.set_nonblocking(0)
                opened = True
                while True:
                    resp = dev.read(64, timeout_ms=1000)
                    if not resp:
                        continue
                    if (
                        len(resp) >= 5
                        and resp[0] == 0x03
                        and resp[1] == 0x55
                        and resp[2] == 0x40
                        and resp[3] == 0x01
                    ):
                        pct = max(0, min(100, int(resp[4])))
                        with _LISTENER_LOCK:
                            _x11_state["pct"] = pct
                            _x11_state["ts"] = time.monotonic()
            except OSError:
                continue
            finally:
                try:
                    dev.close()
                except OSError:
                    pass
            if opened:
                break
        time.sleep(2.0)


def _read_attack_shark_x11() -> list[BatteryReading]:
    if not hid.enumerate(_ATTACK_SHARK_VID, _ATTACK_SHARK_X11_PID):
        return []

    with _LISTENER_LOCK:
        if not _x11_state["started"]:
            _x11_state["started"] = True
            threading.Thread(target=_x11_listener_loop, daemon=True).start()
        pct = _x11_state["pct"]
        ts = float(_x11_state["ts"])

    if isinstance(pct, int) and (time.monotonic() - ts) <= 1800:
        return [
            BatteryReading(
                device_key="attackshark:1d57:fa60",
                device_name="Attack Shark X11",
                percentage=pct,
                connected=True,
                status_text="",
                device_type="mouse",
            )
        ]

    return [
        BatteryReading(
            device_key="attackshark:1d57:fa60",
            device_name="Attack Shark X11",
            percentage=None,
            connected=False,
            status_text="Mova o mouse para ler",
            device_type="mouse",
        )
    ]


def _read_mchose_v9_pro() -> list[BatteryReading]:
    """Query MCHOSE V9 Pro / X9 battery via M HUB HID protocol (up=0xFF90, report 0x55)."""
    readings: list[BatteryReading] = []

    for (vid, pid), name in _MCHOSE_DEVICES.items():
        infos = [
            info
            for info in hid.enumerate(vid, pid)
            if info.get("usage_page") == 0xFF90 and info.get("usage") == 0x0001 and info.get("path")
        ]
        if not infos:
            continue

        pct_found: Optional[int] = None
        for info in infos:
            dev = hid.device()
            try:
                dev.open_path(info["path"])
                dev.set_nonblocking(0)

                # Drain stale buffered packets
                while dev.read(64, timeout_ms=5):
                    pass

                req = [0x00] * 64
                req[0] = 0x55  # REPORT_ID_STATUS
                req[1] = 0x65  # MSG_TYPE_VALUE
                req[2] = 0x01  # QUERY_BATTERY
                if dev.write(req) < 0:
                    continue

                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    rem_ms = max(10, int((deadline - time.monotonic()) * 1000))
                    resp = dev.read(64, timeout_ms=min(rem_ms, 250))
                    if not resp:
                        continue
                    if (
                        len(resp) >= 4
                        and resp[0] == 0x55
                        and resp[1] == 0x65
                        and resp[3] == 0x02
                    ):
                        pct_found = max(0, min(100, int(resp[2])))
                        break
                if pct_found is not None:
                    break
            except OSError:
                continue
            finally:
                try:
                    dev.close()
                except OSError:
                    pass

        if pct_found is not None:
            readings.append(
                BatteryReading(
                    device_key=f"mchose:{vid:04x}:{pid:04x}",
                    device_name=name,
                    percentage=pct_found,
                    connected=True,
                    status_text="",
                    device_type="headset",
                )
            )
        else:
            readings.append(
                BatteryReading(
                    device_key=f"mchose:{vid:04x}:{pid:04x}",
                    device_name=name,
                    percentage=None,
                    connected=False,
                    status_text="Desligado ou fora de alcance",
                    device_type="headset",
                )
            )

    return readings


def read_vendor_hid_devices() -> list[BatteryReading]:
    """Read battery from supported Razer, SteelSeries, HyperX, Attack Shark, and MCHOSE devices."""
    return (
        _read_razer()
        + _read_steelseries()
        + _read_hyperx()
        + _read_attack_shark_x11()
        + _read_mchose_v9_pro()
    )
