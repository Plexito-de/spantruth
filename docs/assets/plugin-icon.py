"""Purpose: draw the icon of the Claude plugin, a span waterfall with a check, into its folder.
Usage: uv run --with pillow python docs/assets/plugin-icon.py

The plugin directory takes the icon only once, when the plugin is first submitted, so a change
here does not change the listing. The colors are those of the link preview: the dark background,
the grey of its body text, and the green of its prompt.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[2] / "skills" / "spantruth" / ".claude-plugin" / "icon.png"
SIZE = 1024
SCALE = 4  # Draw four times as large, then shrink: Pillow draws no smooth edges of its own.
BACKGROUND = "#121417"
SPAN = "#a7aeb8"
CHECK = "#7fd49b"


def main() -> None:
    image = Image.new("RGB", (SIZE * SCALE, SIZE * SCALE), BACKGROUND)
    draw = ImageDraw.Draw(image)

    def span(x0: int, y0: int, x1: int) -> None:
        height = 92
        box = [v * SCALE for v in (x0, y0, x1, y0 + height)]
        draw.rounded_rectangle(box, radius=height * SCALE // 2, fill=SPAN)

    # The root span, then two child spans that each start later, as a trace view draws them.
    span(150, 175, 874)
    span(230, 327, 560)
    span(460, 479, 740)
    width = 100 * SCALE
    points = [(x * SCALE, y * SCALE) for x, y in ((556, 729), (648, 821), (850, 585))]
    draw.line(points, fill=CHECK, width=width, joint="curve")
    for x, y in (points[0], points[-1]):
        draw.ellipse([x - width // 2, y - width // 2, x + width // 2, y + width // 2], fill=CHECK)
    image.resize((SIZE, SIZE), Image.LANCZOS).save(OUT, optimize=True)
    print(OUT)


if __name__ == "__main__":
    main()
