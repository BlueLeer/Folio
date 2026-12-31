"""生成理卷 · Folio 高分 macOS AppIcon.icns（Quicksilver 黑曜石几何折卷 + 酸橙精准锚角）。"""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image, ImageDraw


def render_master_icon(size: int = 1024) -> Image.Image:
    # 4x 超采样抗锯齿绘制，遵循 macOS Big Sur+ 图标视觉边距规范（画布内留 ~9.5% 呼吸边）
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.095)
    box = [pad, pad, s - pad, s - pad]
    radius = int((s - 2 * pad) * 0.225)

    # 1. 黑曜石圆角底（#08080A）+ 极细顶部高光边
    draw.rounded_rectangle(box, radius=radius, fill=(8, 8, 10, 255), outline=(44, 46, 54, 255), width=scale * 4)

    # 坐标映射到 36x36 logo.svg 坐标系，居中置于安全框内
    inner = s - 2 * pad
    def pt(x, y):
        return (pad + inner * (x / 36.0), pad + inner * (y / 36.0))

    # 2. 白色倾斜几何折卷主体（Quicksilver 风格平行四边形）
    draw.polygon([pt(13.5, 8.0), pt(27.5, 8.0), pt(21.5, 28.0), pt(7.5, 28.0)], fill=(255, 255, 255, 255))

    # 3. 酸橙精准锚角（#B8F200）
    draw.polygon([pt(22.8, 19.5), pt(29.0, 19.5), pt(26.8, 28.0), pt(20.6, 28.0)], fill=(184, 242, 0, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def build_icns(out_path: Path) -> None:
    master = render_master_icon(1024)
    specs = [
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024),
    ]
    with TemporaryDirectory(prefix="folio-icon-") as td:
        iconset = Path(td) / "AppIcon.iconset"
        iconset.mkdir()
        for fname, px in specs:
            master.resize((px, px), Image.Resampling.LANCZOS).save(iconset / fname, "PNG")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_path)], check=True)


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("AppIcon.icns")
    build_icns(dest)
    print(f"Generated {dest} ({dest.stat().st_size} bytes)")
