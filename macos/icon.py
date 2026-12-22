"""Build macOS .icns and favicon.ico from macos/FlockTrack-logo.jpg."""
from pathlib import Path
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parent.parent
src = Path(__file__).resolve().parent / "FlockTrack-logo.jpg"

logo = Image.open(src).convert("RGBA").resize((836, 836), Image.Resampling.LANCZOS)
mask = Image.new("L", (836, 836), 0)
ImageDraw.Draw(mask).rounded_rectangle((0, 0, 835, 835), radius=192, fill=255)

icon = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
icon.paste(logo, (94, 94), mask)

(root / "build").mkdir(parents=True, exist_ok=True)
(root / "dist").mkdir(parents=True, exist_ok=True)

icon.save(root / "build/FlockTrack.icns")
icon.resize((64, 64), Image.Resampling.LANCZOS).save(root / "build/favicon.ico")
icon.resize((512, 512), Image.Resampling.LANCZOS).save(root / "dist/FlockTrack-icon.png")
