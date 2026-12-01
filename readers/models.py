from dataclasses import dataclass
from typing import Literal, Optional

DeviceType = Literal["mouse", "controller", "keyboard", "headset"]

_NOISE_WORDS = {
    "lightspeed",
    "wireless",
    "gaming",
    "mouse",
    "keyboard",
    "headset",
    "ag",
    "audio",
    "stereo",
}


def shorten_device_name(name: str) -> str:
    """Keep only the concise brand + model name (e.g. 'Logitech G305')."""
    words = name.split()
    filtered = [w for w in words if w.lower() not in _NOISE_WORDS]
    if not filtered or all(w.startswith("(") and w.endswith(")") for w in filtered):
        filtered = words

    chosen = filtered[:2]
    if len(filtered) >= 3 and len(" ".join(filtered[:3])) <= 18:
        chosen = filtered[:3]
    return " ".join(chosen)


@dataclass(frozen=True)
class BatteryReading:
    """Represents a battery status snapshot for a single peripheral."""

    device_key: str
    device_name: str
    percentage: Optional[int]
    connected: bool
    status_text: str
    is_approximate: bool = False
    device_type: DeviceType = "mouse"
    is_charging: bool = False

    @property
    def short_name(self) -> str:
        return shorten_device_name(self.device_name)

    def format_tooltip(self) -> str:
        name = self.short_name
        if not self.connected or self.percentage is None:
            return f"{name}: {self.status_text}"
        prefix = "~" if self.is_approximate else ""
        if self.status_text:
            return f"{name}: {prefix}{self.percentage}% ({self.status_text})"
        return f"{name}: {prefix}{self.percentage}%"
