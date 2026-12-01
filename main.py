import argparse
import ctypes
import json
import os
import sys
import threading
import time
from dataclasses import replace

import hid
import pystray

from icon_renderer import render_battery_icon
from readers import BatteryReading, read_all_devices
from startup import is_startup_enabled, set_startup_enabled

POLL_INTERVAL_SECONDS = 30
SLEEP_CACHE_TTL_SECONDS = 900  # 15 minutes
LOW_BATTERY_THRESHOLD = 20
_ERROR_ALREADY_EXISTS = 183
_MUTEX_NAME = "Local\\MouseControleBateriaMonitorMutex"


def _app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(_app_dir(), "config.json")


def _acquire_single_instance_mutex():
    """Return a Win32 mutex handle if this is the only running instance, else None."""
    k32 = ctypes.windll.kernel32
    handle = k32.CreateMutexW(None, False, _MUTEX_NAME)
    if not handle:
        return None
    if k32.GetLastError() == _ERROR_ALREADY_EXISTS:
        k32.CloseHandle(handle)
        return None
    return handle


class BatteryTrayApp:
    """Manages dynamic Windows System Tray fuel-gauge icons across multiple peripherals."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._refresh_lock = threading.Lock()
        self._hidden_slots: set[str] = set()
        self._notify_low: bool = True
        self._load_config()

        self._sleep_cache: dict[str, tuple[BatteryReading, float]] = {}
        self._notified_low: set[str] = set()

        self._readings: list[BatteryReading] = self._apply_sleep_cache(read_all_devices())
        self._icons: dict[str, pystray.Icon] = {}
        self._sync_icons(spawn_threads=False)
        self._check_low_battery_alerts()

    def _load_config(self) -> None:
        if not os.path.exists(CONFIG_PATH):
            return
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._hidden_slots = {str(item) for item in data.get("hidden_slots", [])}
            self._notify_low = bool(data.get("notify_low", True))
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save_config(self) -> None:
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "hidden_slots": sorted(self._hidden_slots),
                        "notify_low": self._notify_low,
                    },
                    f,
                    indent=2,
                )
        except OSError:
            pass

    def _apply_sleep_cache(self, raw_readings: list[BatteryReading]) -> list[BatteryReading]:
        """Keep recent mouse battery visible with '(Em repouso)' while peripheral sleeps."""
        now = time.monotonic()
        processed: list[BatteryReading] = []

        for r in raw_readings:
            if r.connected and r.percentage is not None:
                self._sleep_cache[r.device_type] = (r, now)
                processed.append(r)
                continue

            if r.device_type == "mouse" and r.device_type in self._sleep_cache:
                cached, ts = self._sleep_cache[r.device_type]
                if (now - ts) <= SLEEP_CACHE_TTL_SECONDS:
                    processed.append(
                        replace(
                            cached,
                            connected=True,
                            is_charging=False,
                            status_text="Em repouso",
                        )
                    )
                    continue
                self._sleep_cache.pop(r.device_type, None)

            processed.append(r)

        return processed

    def _slot_assignments(self) -> dict[str, BatteryReading]:
        slots: dict[str, BatteryReading] = {}
        used_primary_mouse = False
        used_primary_ctrl = False

        for r in self._readings:
            if r.device_type == "mouse" and not used_primary_mouse:
                slots["primary_mouse"] = r
                used_primary_mouse = True
            elif r.device_type == "controller" and not used_primary_ctrl:
                slots["primary_controller"] = r
                used_primary_ctrl = True
            else:
                slots[r.device_key] = r
        return slots

    def _visible_slot_ids(self, slots: dict[str, BatteryReading]) -> list[str]:
        visible = [sid for sid in slots if sid not in self._hidden_slots]
        if not visible and slots:
            first = next(iter(slots))
            self._hidden_slots.discard(first)
            self._save_config()
            visible = [first]
        return visible

    def _make_toggle_slot_handler(self, slot_id: str):
        def _handler(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
            slots = self._slot_assignments()
            visible = self._visible_slot_ids(slots)
            if slot_id in self._hidden_slots:
                self._hidden_slots.discard(slot_id)
            else:
                if len(visible) <= 1 and slot_id in visible:
                    return
                self._hidden_slots.add(slot_id)
            self._save_config()
            self._sync_icons(spawn_threads=True)

        return _handler

    def _build_menu(self) -> pystray.Menu:
        def _visibility_items() -> list[pystray.MenuItem]:
            slots = self._slot_assignments()
            return [
                pystray.MenuItem(
                    reading.short_name,
                    self._make_toggle_slot_handler(slot_id),
                    checked=lambda _item, sid=slot_id: sid not in self._hidden_slots,
                )
                for slot_id, reading in slots.items()
            ]

        def _status_items() -> list[pystray.MenuItem]:
            items = [
                pystray.MenuItem(r.format_tooltip(), None, enabled=False)
                for r in self._readings
            ]
            items.extend(
                [
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Mostrar na bandeja", pystray.Menu(_visibility_items)),
                    pystray.MenuItem("Atualizar agora", self._on_refresh),
                    pystray.MenuItem(
                        f"Notificar bateria baixa (≤{LOW_BATTERY_THRESHOLD}%)",
                        self._on_toggle_notify,
                        checked=lambda _: self._notify_low,
                    ),
                    pystray.MenuItem(
                        "Iniciar com o Windows",
                        self._on_toggle_startup,
                        checked=lambda _: is_startup_enabled(),
                    ),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem("Sair", self._on_quit),
                ]
            )
            return items

        return pystray.Menu(lambda: _status_items())

    def _sync_icons(self, spawn_threads: bool = True) -> None:
        slots = self._slot_assignments()
        visible_ids = set(self._visible_slot_ids(slots))

        for slot_id in list(self._icons.keys()):
            if slot_id not in visible_ids:
                old_icon = self._icons.pop(slot_id)
                old_icon.stop()

        for slot_id in visible_ids:
            reading = slots[slot_id]
            img = render_battery_icon(
                reading.device_type,
                reading.percentage,
                reading.connected,
                is_charging=reading.is_charging,
            )
            tooltip = reading.format_tooltip()
            if slot_id in self._icons:
                icon = self._icons[slot_id]
                icon.icon = img
                icon.title = tooltip
                icon.update_menu()
            else:
                icon = pystray.Icon(
                    name=f"battery_{slot_id}",
                    icon=img,
                    title=tooltip,
                    menu=self._build_menu(),
                )
                self._icons[slot_id] = icon
                if spawn_threads:
                    threading.Thread(target=icon.run, daemon=True).start()

    def _check_low_battery_alerts(self) -> None:
        if not self._notify_low or not self._icons:
            return
        notifier_icon = next(iter(self._icons.values()))
        for r in self._readings:
            if not r.connected or r.percentage is None or r.is_charging:
                continue
            if r.percentage > LOW_BATTERY_THRESHOLD + 5:
                self._notified_low.discard(r.device_key)
                continue
            if r.percentage <= LOW_BATTERY_THRESHOLD and r.device_key not in self._notified_low:
                self._notified_low.add(r.device_key)
                try:
                    notifier_icon.notify(
                        f"{r.short_name} está com {r.percentage}% de bateria.",
                        "Bateria baixa",
                    )
                except Exception:
                    pass

    def refresh(self) -> None:
        if not self._refresh_lock.acquire(blocking=False):
            return
        try:
            self._readings = self._apply_sleep_cache(read_all_devices())
            self._sync_icons(spawn_threads=True)
            self._check_low_battery_alerts()
        finally:
            self._refresh_lock.release()

    def _on_refresh(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        threading.Thread(target=self.refresh, daemon=True).start()

    def _on_toggle_notify(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._notify_low = not self._notify_low
        self._save_config()
        for icon in list(self._icons.values()):
            icon.update_menu()

    def _on_toggle_startup(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        set_startup_enabled(not is_startup_enabled())
        for icon in list(self._icons.values()):
            icon.update_menu()

    def _on_quit(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self._stop_event.set()
        for icon in list(self._icons.values()):
            icon.stop()

    def _poll_loop(self) -> None:
        while not self._stop_event.wait(POLL_INTERVAL_SECONDS):
            self.refresh()

    def run(self) -> None:
        poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        poll_thread.start()

        for icon in list(self._icons.values()):
            threading.Thread(target=icon.run, daemon=True).start()

        self._stop_event.wait()


def _run_diagnostics() -> str:
    """Write HID enumeration and current battery readings to diagnostico_hid.txt."""
    out_path = os.path.join(_app_dir(), "diagnostico_hid.txt")
    lines: list[str] = ["=== Leituras Atuais ==="]
    for reading in read_all_devices():
        lines.append(f"- {reading.format_tooltip()} (type={reading.device_type}, key={reading.device_key})")

    lines.append("\n=== Dispositivos HID Conectados ===")
    for info in hid.enumerate():
        vid = info.get("vendor_id", 0)
        pid = info.get("product_id", 0)
        iface = info.get("interface_number", -1)
        up = info.get("usage_page", 0)
        u = info.get("usage", 0)
        prod = (info.get("product_string") or "").strip()
        lines.append(
            f"VID=0x{vid:04X} PID=0x{pid:04X} iface={iface} up=0x{up:04X} u=0x{u:04X} | {prod}"
        )

        # Sample read/feature reports for Attack Shark (0x1D57) & MCHOSE (0x291D)
        if vid in (0x1D57, 0x291D):
            path = info.get("path")
            if path:
                dev = hid.device()
                try:
                    dev.open_path(path)
                    dev.set_nonblocking(0)
                    r = dev.read(64, timeout_ms=150)
                    if r:
                        lines.append(f"  read(64): {[hex(b) for b in r[:20]]}")
                    for rid in (0x00, 0x01, 0x02, 0x03, 0x04, 0x05):
                        try:
                            fr = dev.get_feature_report(rid, 64)
                            if fr:
                                lines.append(f"  feat(0x{rid:02X}): {[hex(b) for b in fr[:20]]}")
                        except OSError:
                            pass
                except OSError as exc:
                    lines.append(f"  open err: {exc}")
                finally:
                    try:
                        dev.close()
                    except OSError:
                        pass

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Monitor de bateria multi-dispositivos na bandeja.")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Lê todos os dispositivos suportados uma vez, imprime no console e encerra.",
    )
    parser.add_argument(
        "--diagnostico",
        action="store_true",
        help="Gera diagnostico_hid.txt com os dispositivos HID e leituras atuais.",
    )
    args = parser.parse_args()

    if args.diagnostico:
        path = _run_diagnostics()
        print(f"Diagnostico salvo em: {path}")
        return

    if args.once:
        for reading in read_all_devices():
            print(reading.format_tooltip())
        return

    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        return

    try:
        app = BatteryTrayApp()
        app.run()
    finally:
        ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
