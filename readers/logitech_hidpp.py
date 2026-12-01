from typing import Optional

import hid

from readers.models import BatteryReading, DeviceType

LOGITECH_VID = 0x046D
HIDPP_USAGE_PAGE = 0xFF00
HIDPP_LONG_USAGE = 0x0002
HIDPP_LONG_REPORT_ID = 0x11
HIDPP_LONG_REPORT_LEN = 20
SW_ID = 0x0A

FEAT_IROOT = 0x00
FEAT_DEVICE_NAME = 0x0005
FEAT_BATTERY_LEVEL_STATUS = 0x1000
FEAT_UNIFIED_BATTERY = 0x1004

_CHARGING_STATUS = {
    0: "",
    1: "Carregando",
    2: "Quase cheio",
    3: "Carga completa",
    4: "Carregamento lento",
}

_LOGITECH_TYPE_MAP: dict[int, DeviceType] = {
    0: "keyboard",
    2: "keyboard",
    3: "mouse",
    4: "mouse",
    5: "mouse",
    8: "headset",
}


def _hidpp_request(
    dev: hid.device,
    dev_idx: int,
    feat_idx: int,
    func_idx: int,
    params: tuple[int, ...] = (),
    timeout_ms: int = 220,
) -> Optional[list[int]]:
    """Send a 20-byte HID++ 2.0 request and wait for the matching response."""
    req = [0x00] * HIDPP_LONG_REPORT_LEN
    req[0] = HIDPP_LONG_REPORT_ID
    req[1] = dev_idx
    req[2] = feat_idx
    req[3] = ((func_idx & 0x0F) << 4) | (SW_ID & 0x0F)
    for i, b in enumerate(params[:16]):
        req[4 + i] = b & 0xFF

    while dev.read(HIDPP_LONG_REPORT_LEN, timeout_ms=5):
        pass

    if dev.write(req) < 0:
        return None

    for _ in range(8):
        resp = dev.read(HIDPP_LONG_REPORT_LEN, timeout_ms=timeout_ms)
        if not resp:
            return None
        if len(resp) < 6 or resp[0] != HIDPP_LONG_REPORT_ID or resp[1] != dev_idx:
            continue
        if resp[2] in (0xFF, 0x8F) and resp[3] == feat_idx:
            return None
        if resp[2] == feat_idx and (resp[3] & 0x0F) == SW_ID:
            return resp
    return None


def _get_feature_index(dev: hid.device, dev_idx: int, feat_id: int) -> int:
    resp = _hidpp_request(
        dev,
        dev_idx,
        FEAT_IROOT,
        0x00,
        ((feat_id >> 8) & 0xFF, feat_id & 0xFF),
    )
    if not resp or resp[4] == 0:
        return 0
    return int(resp[4])


def _read_device_name_and_type(
    dev: hid.device, dev_idx: int, fallback_name: str
) -> tuple[str, DeviceType]:
    fidx = _get_feature_index(dev, dev_idx, FEAT_DEVICE_NAME)
    if not fidx:
        return fallback_name, "mouse"

    dtype: DeviceType = "mouse"
    type_resp = _hidpp_request(dev, dev_idx, fidx, 0x02)
    if type_resp:
        dtype = _LOGITECH_TYPE_MAP.get(int(type_resp[4]), "mouse")

    len_resp = _hidpp_request(dev, dev_idx, fidx, 0x00)
    if not len_resp or len_resp[4] == 0:
        return fallback_name, dtype

    name_len = min(48, int(len_resp[4]))
    chars: list[int] = []
    while len(chars) < name_len:
        chunk_resp = _hidpp_request(dev, dev_idx, fidx, 0x01, (len(chars),))
        if not chunk_resp:
            break
        chars.extend(chunk_resp[4:20])

    raw = bytes(chars[:name_len]).split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
    if not raw:
        return fallback_name, dtype
    name = raw if "logitech" in raw.lower() else f"Logitech {raw}"
    return name, dtype


def read_logitech_devices() -> list[BatteryReading]:
    """Discover all connected Logitech HID++ 2.0 wireless peripherals and their battery."""
    readings: list[BatteryReading] = []
    seen_keys: set[str] = set()

    for info in hid.enumerate(LOGITECH_VID, 0):
        if info.get("usage_page") != HIDPP_USAGE_PAGE or info.get("usage") != HIDPP_LONG_USAGE:
            continue
        path = info.get("path")
        if not path:
            continue

        pid = info.get("product_id", 0)
        product_str = (info.get("product_string") or "").strip() or "Logitech Wireless"
        dev = hid.device()
        try:
            dev.open_path(path)
            dev.set_nonblocking(0)

            found_on_receiver = False
            for dev_idx in (0x01, 0x02, 0x03, 0x04, 0x05, 0x06):
                bat_resp = None
                for feat_id in (FEAT_BATTERY_LEVEL_STATUS, FEAT_UNIFIED_BATTERY):
                    fidx = _get_feature_index(dev, dev_idx, feat_id)
                    if fidx:
                        bat_resp = _hidpp_request(dev, dev_idx, fidx, 0x00)
                        if bat_resp:
                            break
                if not bat_resp:
                    continue

                found_on_receiver = True
                key = f"logitech:{pid:04x}:{dev_idx}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                name, dtype = _read_device_name_and_type(dev, dev_idx, product_str)
                pct = max(0, min(100, int(bat_resp[4])))
                status_code = int(bat_resp[6]) if len(bat_resp) > 6 else 0
                readings.append(
                    BatteryReading(
                        device_key=key,
                        device_name=name,
                        percentage=pct,
                        connected=True,
                        status_text=_CHARGING_STATUS.get(status_code, ""),
                        device_type=dtype,
                        is_charging=status_code in (1, 2, 4),
                    )
                )

            # Direct USB/Bluetooth Logitech HID++ devices use dev_idx 0xFF
            if not found_on_receiver:
                for feat_id in (FEAT_BATTERY_LEVEL_STATUS, FEAT_UNIFIED_BATTERY):
                    fidx = _get_feature_index(dev, 0xFF, feat_id)
                    if not fidx:
                        continue
                    bat_resp = _hidpp_request(dev, 0xFF, fidx, 0x00)
                    if not bat_resp:
                        continue
                    key = f"logitech:{pid:04x}:ff"
                    if key in seen_keys:
                        break
                    seen_keys.add(key)
                    name, dtype = _read_device_name_and_type(dev, 0xFF, product_str)
                    pct = max(0, min(100, int(bat_resp[4])))
                    status_code = int(bat_resp[6]) if len(bat_resp) > 6 else 0
                    readings.append(
                        BatteryReading(
                            device_key=key,
                            device_name=name,
                            percentage=pct,
                            connected=True,
                            status_text=_CHARGING_STATUS.get(status_code, ""),
                            device_type=dtype,
                            is_charging=status_code in (1, 2, 4),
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
