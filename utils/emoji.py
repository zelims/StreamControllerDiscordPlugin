import cairo
from gi.repository import Pango, PangoCairo
from PIL import Image
from loguru import logger as log

EMOJI_SIZE = 72


def render_emoji_to_pil(emoji: str, size: int = EMOJI_SIZE) -> "Image.Image | None":
    """Render an emoji string to a PIL RGBA Image using PangoCairo."""
    if not emoji:
        return None
    try:
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        ctx = cairo.Context(surface)

        layout = PangoCairo.create_layout(ctx)
        layout.set_text(emoji, -1)

        desc = Pango.FontDescription()
        desc.set_family("emoji")
        desc.set_size(int(size * 0.50) * Pango.SCALE)
        layout.set_font_description(desc)

        # Center the glyph
        pw, ph = layout.get_pixel_size()
        ctx.translate((size - pw) / 2, (size - ph) / 2)

        PangoCairo.show_layout(ctx, layout)
        surface.flush()

        # cairo stores pixels as BGRA (little-endian ARGB32) - swap to RGBA for PIL
        buf = surface.get_data()
        img = Image.frombuffer("RGBA", (size, size), buf, "raw", "BGRA", 0, 1)
        return img.copy()
    except Exception as ex:
        log.warning(f"Failed to render emoji {emoji!r}: {ex}")
        return None
