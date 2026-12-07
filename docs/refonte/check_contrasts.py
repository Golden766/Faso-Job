"""Small local contrast check for the light Faso Job design tokens."""

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
TOKENS = ROOT / "static" / "css" / "refonte" / "tokens.css"


def luminance(hex_color):
    hex_color = hex_color.lstrip("#")
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [
        channel / 12.92 if channel <= 0.04045
        else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    lighter = max(luminance(first), luminance(second))
    darker = min(luminance(first), luminance(second))
    return (lighter + 0.05) / (darker + 0.05)


token_text = TOKENS.read_text(encoding="utf-8").split("@media (prefers-color-scheme:", 1)[0]
tokens = dict(re.findall(r"--([\w-]+)\s*:\s*(#[0-9a-fA-F]{6})", token_text))
tokens = {key: value for key, value in tokens.items()}

pairs = [
    ("ink on surface", "--fj-ink", "--fj-surface", 4.5),
    ("text on canvas", "--fj-text", "--fj-canvas", 4.5),
    ("muted on surface", "--fj-muted", "--fj-surface", 4.5),
    ("action text", "--fj-on-action", "--fj-action", 4.5),
    ("action hover text", "--fj-on-action", "--fj-action-hover", 4.5),
    ("success text", "--fj-success-text", "--fj-success-bg", 4.5),
    ("info text", "--fj-info-text", "--fj-info-bg", 4.5),
    ("warning text", "--fj-warning-text", "--fj-warning-bg", 4.5),
    ("danger text", "--fj-danger-text", "--fj-danger-bg", 4.5),
    ("input border", "--fj-input-border", "--fj-surface", 3.0),
    ("focus ring", "--fj-action", "--fj-surface", 3.0),
]

dark_pairs = [
    ("dark ink on surface", "#e5e9f0", "#111a2c", 4.5),
    ("dark text on canvas", "#e5e9f0", "#0b1220", 4.5),
    ("dark muted on surface", "#a3aec2", "#111a2c", 4.5),
    ("dark action text", "#0b1220", "#5aaee6", 4.5),
    ("dark action hover text", "#0b1220", "#7cc0f0", 4.5),
    ("dark success text", "#6ee7b7", "#0f2a22", 4.5),
    ("dark danger text", "#fca5a5", "#3a1518", 4.5),
    ("dark warning text", "#fcd34d", "#33260a", 4.5),
    ("dark input border", "#6b7c99", "#111a2c", 3.0),
]

failed = False
for label, foreground, background, minimum in pairs:
    foreground_value = tokens[foreground.lstrip("-")]
    background_value = tokens[background.lstrip("-")]
    ratio = contrast(foreground_value, background_value)
    ok = ratio >= minimum
    print(f"{label}: {ratio:.2f}:1 {'OK' if ok else 'FAIL'}")
    failed = failed or not ok

for label, foreground_value, background_value, minimum in dark_pairs:
    ratio = contrast(foreground_value, background_value)
    ok = ratio >= minimum
    print(f"{label}: {ratio:.2f}:1 {'OK' if ok else 'FAIL'}")
    failed = failed or not ok

sys.exit(1 if failed else 0)
