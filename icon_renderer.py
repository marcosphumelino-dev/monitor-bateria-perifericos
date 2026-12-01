import winreg
from typing import Optional

from PIL import Image, ImageChops, ImageDraw

from readers.models import DeviceType

ICON_SIZE = 64


def _is_light_taskbar() -> bool:
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return bool(val)
    except OSError:
        return False


def _outline_color(connected: bool, light_theme: bool) -> tuple[int, int, int, int]:
    if not connected:
        return (130, 138, 150, 215)
    return (35, 38, 46, 255) if light_theme else (242, 245, 248, 255)


def _empty_fill_color(light_theme: bool) -> tuple[int, int, int, int]:
    return (0, 0, 0, 28) if light_theme else (255, 255, 255, 28)


def _fuel_color(percentage: int, light_theme: bool) -> tuple[int, int, int, int]:
    if percentage <= 20:
        return (239, 68, 68, 255)
    if percentage <= 45:
        return (217, 150, 6, 255) if light_theme else (250, 204, 21, 255)
    return (22, 163, 74, 255) if light_theme else (34, 197, 94, 255)


def _fuel_top_highlight(percentage: int) -> tuple[int, int, int, int]:
    if percentage <= 20:
        return (254, 165, 165, 255)
    if percentage <= 45:
        return (254, 240, 138, 255)
    return (134, 239, 172, 255)


def _mouse_masks() -> tuple[Image.Image, Image.Image, int, int]:
    outer = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    ImageDraw.Draw(outer).rounded_rectangle([(12, 4), (52, 60)], radius=18, fill=255)

    inner = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    ImageDraw.Draw(inner).rounded_rectangle([(16, 8), (48, 56)], radius=14, fill=255)
    return outer, inner, 8, 56


def _draw_gamepad_shape(draw: ImageDraw.ImageDraw, inset: int, value: int) -> None:
    draw.rounded_rectangle(
        [(2 + inset, 12 + inset), (62 - inset, 38 - inset)],
        radius=max(4, 13 - inset),
        fill=value,
    )
    draw.polygon(
        [(2 + inset, 24), (62 - inset, 24), (62 - inset, 39), (2 + inset, 39)],
        fill=value,
    )
    draw.ellipse([(2 + inset, 24 + inset), (23 - inset, 54 - inset)], fill=value)
    draw.ellipse([(41 + inset, 24 + inset), (62 - inset, 54 - inset)], fill=value)
    draw.polygon(
        [(15 + inset, 34), (49 - inset, 34), (44 - inset, 43 - inset), (20 + inset, 43 - inset)],
        fill=value,
    )


def _controller_masks() -> tuple[Image.Image, Image.Image, int, int]:
    outer = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    _draw_gamepad_shape(ImageDraw.Draw(outer), inset=0, value=255)

    inner = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    _draw_gamepad_shape(ImageDraw.Draw(inner), inset=4, value=255)
    return outer, inner, 16, 50


def _keyboard_masks() -> tuple[Image.Image, Image.Image, int, int]:
    outer = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    ImageDraw.Draw(outer).rounded_rectangle([(2, 16), (62, 48)], radius=8, fill=255)

    inner = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    ImageDraw.Draw(inner).rounded_rectangle([(6, 20), (58, 44)], radius=5, fill=255)
    return outer, inner, 20, 44


def _draw_headset_shape(draw: ImageDraw.ImageDraw, inset: int, value: int) -> None:
    # Thick headband arch
    draw.pieslice(
        [(8 + inset, 6 + inset), (56 - inset, 54 - inset)],
        start=180,
        end=360,
        fill=value,
    )
    if inset == 0:
        draw.pieslice([(17, 15), (47, 45)], start=180, end=360, fill=0)
    else:
        draw.pieslice([(14, 12), (50, 48)], start=180, end=360, fill=0)

    # Left & right earcups
    draw.rounded_rectangle(
        [(6 + inset, 27 + inset), (23 - inset, 56 - inset)],
        radius=max(3, 8 - inset),
        fill=value,
    )
    draw.rounded_rectangle(
        [(41 + inset, 27 + inset), (58 - inset, 56 - inset)],
        radius=max(3, 8 - inset),
        fill=value,
    )


def _headset_masks() -> tuple[Image.Image, Image.Image, int, int]:
    outer = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    _draw_headset_shape(ImageDraw.Draw(outer), inset=0, value=255)

    inner = Image.new("L", (ICON_SIZE, ICON_SIZE), 0)
    _draw_headset_shape(ImageDraw.Draw(inner), inset=4, value=255)
    return outer, inner, 10, 52


def _render_fuel_gauge(
    outer_mask: Image.Image,
    inner_mask: Image.Image,
    top_y: int,
    bottom_y: int,
    percentage: Optional[int],
    connected: bool,
    light_theme: bool,
) -> Image.Image:
    img = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))

    empty_layer = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), _empty_fill_color(light_theme))
    img.paste(empty_layer, (0, 0), inner_mask)

    if connected and percentage is not None and percentage > 0:
        pct = max(0, min(100, percentage))
        fill_h = max(3, int(round((bottom_y - top_y) * (pct / 100.0))))
        fill_top = max(top_y, bottom_y - fill_h)

        fuel_layer = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
        fd = ImageDraw.Draw(fuel_layer)
        fd.rectangle([(0, fill_top), (ICON_SIZE, bottom_y)], fill=_fuel_color(pct, light_theme))
        if pct < 100:
            fd.rectangle(
                [(0, fill_top), (ICON_SIZE, min(bottom_y, fill_top + 2))],
                fill=_fuel_top_highlight(pct),
            )

        clipped_fuel = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
        clipped_fuel.paste(fuel_layer, (0, 0), inner_mask)
        img = Image.alpha_composite(img, clipped_fuel)

    outline_mask = ImageChops.subtract(outer_mask, inner_mask)
    outline_layer = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), _outline_color(connected, light_theme))
    outline_img = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    outline_img.paste(outline_layer, (0, 0), outline_mask)
    return Image.alpha_composite(img, outline_img)


def _add_mouse_details(img: Image.Image, connected: bool, light_theme: bool) -> Image.Image:
    outline = _outline_color(connected, light_theme)
    detail = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(detail)
    shadow = (20, 24, 30, 160)
    d.line([(16, 25), (48, 25)], fill=shadow, width=3)
    d.line([(16, 24), (48, 24)], fill=outline, width=2)
    d.line([(32, 7), (32, 24)], fill=shadow, width=4)
    d.line([(32, 7), (32, 24)], fill=outline, width=2)
    d.rounded_rectangle([(29, 10), (35, 21)], radius=3, fill=shadow, outline=outline, width=2)
    return Image.alpha_composite(img, detail)


def _add_controller_details(img: Image.Image, connected: bool, light_theme: bool) -> Image.Image:
    outline = _outline_color(connected, light_theme)
    detail = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(detail)
    shadow = (20, 24, 30, 170)

    d.rectangle([(12, 26), (22, 30)], fill=shadow)
    d.rectangle([(15, 23), (19, 33)], fill=shadow)
    d.line([(13, 28), (21, 28)], fill=outline, width=2)
    d.line([(17, 24), (17, 32)], fill=outline, width=2)

    for bx, by in ((44, 23), (48, 27), (44, 31), (40, 27)):
        d.ellipse([(bx - 2, by - 2), (bx + 2, by + 2)], fill=shadow)
        d.ellipse([(bx - 1, by - 1), (bx + 1, by + 1)], fill=outline)

    return Image.alpha_composite(img, detail)


def _add_keyboard_details(img: Image.Image, connected: bool, light_theme: bool) -> Image.Image:
    outline = _outline_color(connected, light_theme)
    detail = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(detail)
    shadow = (20, 24, 30, 160)

    # Top two key rows + bottom spacebar row
    for ry in (24, 31):
        for kx in range(11, 52, 8):
            d.rectangle([(kx - 1, ry - 1), (kx + 4, ry + 3)], fill=shadow)
            d.rectangle([(kx, ry), (kx + 3, ry + 2)], fill=outline)
    d.rectangle([(18, 37), (46, 41)], fill=shadow)
    d.rectangle([(19, 38), (45, 40)], fill=outline)

    return Image.alpha_composite(img, detail)


def _add_charging_bolt(img: Image.Image) -> Image.Image:
    """Overlay a crisp lightning bolt in the top-right corner when charging."""
    bolt = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(bolt)
    # Dark backing for crisp contrast at 16x16
    back_pts = [(50, 2), (37, 20), (45, 20), (41, 34), (58, 15), (49, 15)]
    d.polygon(back_pts, fill=(18, 22, 28, 235), outline=(18, 22, 28, 235))
    bolt_pts = [(50, 5), (40, 19), (47, 19), (43, 30), (55, 16), (48, 16)]
    d.polygon(bolt_pts, fill=(250, 204, 21, 255))
    return Image.alpha_composite(img, bolt)


def render_battery_icon(
    device_type: DeviceType,
    percentage: Optional[int],
    connected: bool,
    is_charging: bool = False,
) -> Image.Image:
    """Render a 64x64 fuel-gauge tray icon for mouse, controller, keyboard, or headset."""
    light_theme = _is_light_taskbar()

    if device_type == "mouse":
        outer, inner, top_y, bottom_y = _mouse_masks()
        img = _render_fuel_gauge(outer, inner, top_y, bottom_y, percentage, connected, light_theme)
        img = _add_mouse_details(img, connected, light_theme)
    elif device_type == "keyboard":
        outer, inner, top_y, bottom_y = _keyboard_masks()
        img = _render_fuel_gauge(outer, inner, top_y, bottom_y, percentage, connected, light_theme)
        img = _add_keyboard_details(img, connected, light_theme)
    elif device_type == "headset":
        outer, inner, top_y, bottom_y = _headset_masks()
        img = _render_fuel_gauge(outer, inner, top_y, bottom_y, percentage, connected, light_theme)
    else:
        outer, inner, top_y, bottom_y = _controller_masks()
        img = _render_fuel_gauge(outer, inner, top_y, bottom_y, percentage, connected, light_theme)
        img = _add_controller_details(img, connected, light_theme)

    if is_charging and connected:
        img = _add_charging_bolt(img)
    return img
