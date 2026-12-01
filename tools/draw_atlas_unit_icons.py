"""Draw the small monochrome unit glyphs used on map medallions."""
from pathlib import Path

from PIL import Image, ImageDraw


def main():
    output = Path(__file__).resolve().parents[1] / "assets" / "icons" / "units"
    output.mkdir(parents=True, exist_ok=True)
    ink = "#10212b"
    light = "#f0d59a"

    cannon = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(cannon)
    draw.polygon([(14, 50), (70, 26), (78, 30), (81, 41), (23, 62)], fill=ink)
    draw.line([(19, 65), (61, 64), (80, 73)], fill=ink, width=7)
    draw.ellipse((33, 45, 66, 78), fill=ink)
    draw.ellipse((41, 53, 58, 70), fill=light)
    draw.ellipse((46, 58, 53, 65), fill=ink)

    musketeer = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(musketeer)
    draw.polygon([(19, 65), (34, 51), (71, 25), (80, 34), (40, 62), (31, 77)], fill=ink)
    draw.line([(40, 50), (79, 20)], fill=ink, width=5)
    draw.line([(42, 53), (67, 35)], fill=light, width=3)

    for name, image in (("cannon", cannon), ("musketeer", musketeer)):
        image.resize((64, 64), Image.Resampling.LANCZOS).save(output / f"{name}.png")


if __name__ == "__main__":
    main()
