#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate native 1x and 2x Aurora Plymouth password-prompt assets.

Produces crisp RGBA PNGs matching the Aurora boot splash (black background,
warm-amber to periwinkle-blue logo):
  aurora-entry-{1x,2x}.png   320x36 / 640x72  dark rounded input field
  aurora-lock-{1x,2x}.png    24x24  / 48x48   minimalist padlock glyph
  aurora-bullet-{1x,2x}.png  12x12  / 24x24   centered passphrase dot
"""
import math
import sys
from pathlib import Path
from PIL import Image, ImageDraw


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_rgb(c0, c1, t):
    return tuple(int(round(_lerp(a, b, t))) for a, b in zip(c0, c1))


def _rounded_rect_sdf(x, y, cx, cy, hx, hy, r):
    dx = abs(x - cx) - (hx - r)
    dy = abs(y - cy) - (hy - r)
    ox = max(dx, 0.0)
    oy = max(dy, 0.0)
    return math.hypot(ox, oy) + min(max(dx, dy), 0.0) - r


def make_entry(scale):
    """Dark rounded pill field with a subtle Aurora-tinted 1px border."""
    w, h = 320 * scale, 36 * scale
    cx, cy = w / 2.0, h / 2.0
    # Leave 0.5*scale inset so anti-aliased outer edge never clips.
    inset = 0.5 * scale
    hx = w / 2.0 - inset
    hy = h / 2.0 - inset
    radius = 9.0 * scale
    border = 1.0 * scale

    fill_top = (24, 25, 31)
    fill_bot = (17, 18, 23)
    # Subtle muted gradient echoing the Aurora logo (warm sand -> slate -> soft periwinkle).
    edge_left = (132, 114, 96)
    edge_mid = (102, 107, 126)
    edge_right = (96, 114, 174)

    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = im.load()

    for y in range(h):
        yf = y + 0.5
        ty = y / max(h - 1, 1)
        fill_rgb = _lerp_rgb(fill_top, fill_bot, ty)
        for x in range(w):
            xf = x + 0.5
            d = _rounded_rect_sdf(xf, yf, cx, cy, hx, hy, radius)
            if d >= 0.75:
                continue
            # Smooth outer coverage over 1 device pixel.
            outer_cov = min(max(0.5 - d, 0.0), 1.0)
            if outer_cov <= 0.0:
                continue

            tx = x / max(w - 1, 1)
            if tx <= 0.5:
                edge_rgb = _lerp_rgb(edge_left, edge_mid, tx * 2.0)
            else:
                edge_rgb = _lerp_rgb(edge_mid, edge_right, (tx - 0.5) * 2.0)

            # Blend from fill (d <= -border) to border (-border < d <= 0).
            inner_t = min(max((d + border + 0.5), 0.0), 1.0)
            rgb = _lerp_rgb(fill_rgb, edge_rgb, inner_t)
            alpha = int(round(outer_cov * 255.0))
            px[x, y] = (rgb[0], rgb[1], rgb[2], alpha)

    return im


def make_lock(scale):
    """Minimalist geometric closed padlock rendered at 8x supersampling."""
    w, h = 24 * scale, 24 * scale
    ss = 8
    sw, sh = w * ss, h * ss
    u = scale * ss  # 1 logical pixel in supersampled space

    im = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    # Shackle: rounded arch centered at x=12, outer radius 4.5, inner radius 2.5.
    cx = 12.0 * u
    arch_cy = 7.5 * u
    r_out = 4.5 * u
    r_in = 2.5 * u
    leg_bot = 11.5 * u

    # Draw shackle outer silhouette in crisp off-white.
    shackle_color = (224, 227, 236, 255)
    draw.ellipse(
        [cx - r_out, arch_cy - r_out, cx + r_out, arch_cy + r_out],
        fill=shackle_color,
    )
    draw.rectangle([cx - r_out, arch_cy, cx + r_out, leg_bot], fill=shackle_color)

    # Cut out shackle inner opening.
    draw.ellipse(
        [cx - r_in, arch_cy - r_in, cx + r_in, arch_cy + r_in],
        fill=(0, 0, 0, 0),
    )
    draw.rectangle([cx - r_in, arch_cy, cx + r_in, leg_bot], fill=(0, 0, 0, 0))

    # Lock body: rounded rectangle [4.5..19.5] x [10.5..21.0].
    body_color = (232, 234, 242, 255)
    draw.rounded_rectangle(
        [4.5 * u, 10.5 * u, 19.5 * u, 21.0 * u],
        radius=2.4 * u,
        fill=body_color,
    )

    # Subtle keyhole cutout (dark interior matching the splash background).
    hole_color = (18, 20, 26, 255)
    kh_cy = 14.8 * u
    kh_r = 1.35 * u
    draw.ellipse(
        [cx - kh_r, kh_cy - kh_r, cx + kh_r, kh_cy + kh_r],
        fill=hole_color,
    )
    draw.rounded_rectangle(
        [cx - 0.72 * u, kh_cy, cx + 0.72 * u, 18.2 * u],
        radius=0.55 * u,
        fill=hole_color,
    )

    return im.resize((w, h), Image.Resampling.LANCZOS)


def make_bullet(scale):
    """Crisp anti-aliased passphrase dot centered in 12x12 (1x) or 24x24 (2x)."""
    w, h = 12 * scale, 12 * scale
    cx, cy = w / 2.0, h / 2.0
    radius = 3.25 * scale
    rgb = (242, 240, 236)

    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = im.load()

    for y in range(h):
        yf = y + 0.5
        for x in range(w):
            xf = x + 0.5
            d = math.hypot(xf - cx, yf - cy) - radius
            cov = min(max(0.5 - d, 0.0), 1.0)
            if cov > 0.0:
                px[x, y] = (rgb[0], rgb[1], rgb[2], int(round(cov * 255.0)))

    return im


def generate(out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for scale in (1, 2):
        suffix = f"{scale}x"
        make_entry(scale).save(out_dir / f"aurora-entry-{suffix}.png", format="PNG", optimize=True)
        make_lock(scale).save(out_dir / f"aurora-lock-{suffix}.png", format="PNG", optimize=True)
        make_bullet(scale).save(out_dir / f"aurora-bullet-{suffix}.png", format="PNG", optimize=True)


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    generate(target)
