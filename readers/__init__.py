from readers.bluetooth_windows import read_bluetooth_devices
from readers.gamepads import read_all_gamepads
from readers.logitech_hidpp import read_logitech_devices
from readers.models import BatteryReading, DeviceType
from readers.vendor_hid import read_vendor_hid_devices


def read_all_devices() -> list[BatteryReading]:
    """Collect battery readings across Logitech HID++, XInput, PlayStation, Vendor HID, and Bluetooth."""
    results: list[BatteryReading] = []
    seen_names: set[str] = set()

    for reading in (
        read_logitech_devices()
        + read_all_gamepads()
        + read_vendor_hid_devices()
        + read_bluetooth_devices()
    ):
        norm = reading.device_name.lower()
        if norm in seen_names:
            continue
        seen_names.add(norm)
        results.append(reading)

    # Always keep at least one primary mouse & controller slot so tray icons stay anchored
    if not any(r.device_type == "mouse" for r in results):
        results.insert(
            0,
            BatteryReading(
                device_key="default:mouse",
                device_name="Mouse",
                percentage=None,
                connected=False,
                status_text="Desligado ou em repouso",
                device_type="mouse",
            ),
        )

    if not any(r.device_type == "controller" for r in results):
        results.append(
            BatteryReading(
                device_key="default:controller",
                device_name="Controle Xbox/PS",
                percentage=None,
                connected=False,
                status_text="Desconectado",
                device_type="controller",
            ),
        )

    return results


__all__ = ["BatteryReading", "DeviceType", "read_all_devices"]
