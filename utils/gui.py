import cairo
from gi.repository import GLib, Gdk, GdkPixbuf, Gio

from loguru import logger as log

AVATAR_SIZE = 32


def bytes_to_texture(data: bytes) -> "Gdk.Texture | None":
    """Convert raw image bytes to a Gdk.Texture."""
    try:
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
        pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, AVATAR_SIZE, AVATAR_SIZE, True, None)
        return Gdk.Texture.new_for_pixbuf(pixbuf)
    except Exception as ex:
        log.warning(f"Failed to decode bytes to texture: {ex}")
        return None
