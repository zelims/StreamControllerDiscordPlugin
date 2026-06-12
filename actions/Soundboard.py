import io
import cairo
from gi.repository import Adw, Gtk, GLib, Gdk, GdkPixbuf, Gio, Pango, PangoCairo
from PIL import Image

from loguru import logger as log

from .DiscordCore import DiscordCore
from src.backend.PluginManager.EventAssigner import EventAssigner
from src.backend.PluginManager.InputBases import Input

from ..discordrpc.commands import GET_SOUNDBOARD_SOUNDS, GET_GUILD

SETTING_SOUND_ID   = "sound_id"
SETTING_GUILD_ID   = "guild_id"
SETTING_SOUND_NAME = "sound_name"

AVATAR_SIZE = 32
EMOJI_SIZE = 72

class Soundboard(DiscordCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_configuration = True

        # {sound_id: {sound_id, guild_id, name, emoji, emoji_id}}
        self._sounds: dict[str, dict] = {}
        # {guild_id: {"name": str, "icon_bytes": bytes | None, "texture": Gdk.Texture | None}}
        self._guilds: dict[str, dict] = {}
        # {emoji_id: bytes}
        self._emoji_bytes: dict[str, bytes] = {}
        # {emoji_id: Gdk.Texture | None}
        self._emoji_textures: dict[str, "Gdk.Texture | None"] = {}

        # define UI
        self._sounds_list: Gtk.ListBox | None = None
        self._refresh_btn: Gtk.Button | None = None
        self._spinner: Gtk.Spinner | None = None
        self._rebuild_source_id: int = 0

        # register callbacks
        #self.plugin_base.add_callback(CALLBACK_SOUNDS, self._on_sounds_received)
        #self.plugin_base.add_callback(CALLBACK_GUILD, self._on_guild_name_received)
        self.plugin_base.connect_to_event(
                event_id=f"{self.plugin_base.get_plugin_id()}::{GET_SOUNDBOARD_SOUNDS}",
                callback=self._on_sounds_received,
                )
        self.plugin_base.connect_to_event(
                event_id=f"{self.plugin_base.get_plugin_id()}::{GET_GUILD}",
                callback=self._on_guild_name_received,
                )

    def on_ready(self):
        super().on_ready()
        settings = self.get_settings()
        name     = settings.get(SETTING_SOUND_NAME, "")
        emoji    = settings.get("sound_emoji", "")
        emoji_id = settings.get("sound_emoji_id", "")
        self.set_bottom_label(name or self.plugin_base.lm.get("actions.soundboard.no_sound_set"))

        # If the GET_SOUNDBOARD_SOUNDS event fired before this instance was
        # ready (e.g. actions on page 2), seed self._sounds from the backend cache.
        if not self._sounds:
            cached_sounds = getattr(self.backend, "_soundboard_sounds", {})
            for sid, s in cached_sounds.items():
                self._sounds[str(sid)] = {
                    "sound_id": str(s.get("sound_id", sid)),
                    "guild_id": str(s.get("guild_id", "0")),
                    "name":     str(s.get("name", "")),
                    "emoji":    str(s.get("emoji", "")),
                    "emoji_id": str(s.get("emoji_id", "")),
                }

        if emoji_id and emoji_id not in self._emoji_bytes:
            cached_emoji = getattr(self.backend, "_soundboard_emoji_bytes", {})
            raw = cached_emoji.get(emoji_id)
            if raw:
                self._emoji_bytes[emoji_id] = bytes(raw)

        self._update_key_image(emoji, emoji_id)

    def create_event_assigners(self):
        self.event_manager.add_event_assigner(
            EventAssigner(
                id="play-sound",
                ui_label="play-sound",
                default_event=Input.Key.Events.DOWN,
                callback=self._on_press,
            )
        )

    def _on_press(self, _):
        if not self.backend:
            self.set_bottom_label(self.plugin_base.lm.get("actions.soundboard.backend_error"))
            return
        if not self.backend.is_authed():
            self.set_bottom_label(self.plugin_base.lm.get("actions.soundboard.no_auth"))
            return

        settings = self.get_settings()
        sound_id = settings.get(SETTING_SOUND_ID, "")
        guild_id = settings.get(SETTING_GUILD_ID, None)

        if not sound_id:
            self.set_bottom_label(self.plugin_base.lm.get("actions.soundboard.pick_sound"))
            return

        log.debug(f"Playing sound {self._sounds.get(sound_id, {}).get('name', sound_id)}")

        self.backend.play_soundboard_sound(sound_id, guild_id)

    def get_config_rows(self) -> list:
        self._refresh_btn = Gtk.Button(
            label=self.plugin_base.lm.get("actions.soundboard.refresh")
        )
        self._refresh_btn.set_valign(Gtk.Align.CENTER)
        self._refresh_btn.connect("clicked", self._on_refresh_clicked)

        self._spinner = Gtk.Spinner()
        self._spinner.set_valign(Gtk.Align.CENTER)
        self._spinner.set_visible(False)

        refresh_row = Adw.ActionRow(
            title=self.plugin_base.lm.get("actions.soundboard.refresh_description")
        )
        refresh_row.add_suffix(self._spinner)
        refresh_row.add_suffix(self._refresh_btn)

        self._sounds_list = Gtk.ListBox()
        self._sounds_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._sounds_list.add_css_class("boxed-list")
        self._sounds_list.set_margin_top(8)

        # restore cached data
        cached_sounds      = getattr(self.backend, "_soundboard_sounds", {})
        cached_names       = getattr(self.backend, "_guild_names", {})
        cached_icons       = getattr(self.backend, "_guild_icons", {})
        cached_emoji_bytes = getattr(self.backend, "_soundboard_emoji_bytes", {})

        for sid, sound in cached_sounds.items():
            self._sounds[str(sid)] = {
                "sound_id": str(sound.get("sound_id", sid)),
                "guild_id": str(sound.get("guild_id", "0")),
                "name":     str(sound.get("name", "")),
                "emoji":    str(sound.get("emoji", "")),
                "emoji_id": str(sound.get("emoji_id", "")),
            }

        for gid, gname in cached_names.items():
            gid = str(gid)
            icon_bytes = bytes(cached_icons[gid]) if gid in cached_icons else None
            self._guilds[gid] = {
                "name": str(gname),
                "icon_bytes": icon_bytes,
                "texture": None
            }

        # load cached emoji bytes
        for eid, raw in cached_emoji_bytes.items():
            eid = str(eid)
            if eid not in self._emoji_bytes and raw:
                self._emoji_bytes[eid] = bytes(raw)

        if self._sounds:
            self._rebuild_sounds_list()
        else:
            self._set_loading(True)
            self._trigger_refresh()

        return [self._sounds_list, refresh_row]

    def _on_refresh_clicked(self, _btn):
        self._set_loading(True)
        self._trigger_refresh()

    def _trigger_refresh(self):
        """Request a fresh soundboard list from Discord."""
        if not self.backend:
            log.warning("Cannot refresh sounds: no backend")
            GLib.idle_add(self._set_loading, False)
            return
        if not self.backend.is_authed():
            log.warning("Cannot refresh sounds: not authenticated")
            GLib.idle_add(self._set_loading, False)
            return

        self.backend.clear_soundboard_sounds()
        self.backend.get_soundboard_sounds()

    def _set_loading(self, loading: bool):
        """Toggle spinner/button state."""
        if self._refresh_btn:
            self._refresh_btn.set_sensitive(not loading)
        if self._spinner:
            self._spinner.set_visible(loading)
            if loading:
                self._spinner.start()
            else:
                self._spinner.stop()

    def _on_sounds_received(self, *args, **kwargs):
        """Called when the full soundboard list arrives."""
        sounds = args[1]
        for sid, s in sounds.items():
            sound_id = str(sid)
            self._sounds[sound_id] = {
                "sound_id": str(s.get("sound_id", sound_id)),
                "guild_id": str(s.get("guild_id", "0")),
                "name":     str(s.get("name", "")),
                "emoji":    str(s.get("emoji", "")),
                "emoji_id": str(s.get("emoji_id", "")),
            }

        # Request guild info for any guild we haven't resolved yet
        guild_ids = {s["guild_id"] for s in self._sounds.values()}
        for guild_id in guild_ids:
            if guild_id == "0":
                self._guilds.setdefault("0", {
                        "name": self.plugin_base.lm.get("actions.soundboard.default_guild"),
                        "icon_bytes": None,
                        "texture": None
                    })
            elif guild_id not in self._guilds:
                self.backend.get_guild(guild_id)

        # fetch custom emoji bytes
        for sound in self._sounds.values():
            emoji_id = sound.get("emoji_id", "")
            if emoji_id and emoji_id not in self._emoji_bytes:
                raw = self.backend.get_soundboard_emoji_bytes(emoji_id)
                if raw:
                    self._emoji_bytes[emoji_id] = bytes(raw)

        self._schedule_rebuild()

    def _on_guild_name_received(self, *args, **kwargs):
        """Called for each GET_GUILD response."""
        data = args[1]
        guild_id   = str(data.get("guild_id", ""))
        guild_name = str(data.get("guild_name", guild_id))

        if not guild_id:
            return

        # get icon bytes
        raw = data.get("icon_bytes", None)
        icon_bytes = bytes(raw) if raw is not None else None
        has_icon = 'yes' if icon_bytes else 'no'

        log.debug(f"_on_guild_name_received(): {guild_id!r} -> {guild_name!r} icon={has_icon}")

        # Preserve existing texture
        existing = self._guilds.get(guild_id, {})
        texture  = existing.get("texture") if existing.get("icon_bytes") == icon_bytes else None

        self._guilds[guild_id] = {
            "name":       guild_name,
            "icon_bytes": icon_bytes,
            "texture":    texture,
        }
        self._schedule_rebuild()

    def _bytes_to_texture(self, data: bytes) -> "Gdk.Texture | None":
        """Convert raw image bytes to a Gdk.Texture."""
        try:
            stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
            pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(
                stream, AVATAR_SIZE, AVATAR_SIZE, True, None
            )
            return Gdk.Texture.new_for_pixbuf(pixbuf)
        except Exception as ex:
            log.warning(f"Failed to decode guild icon: {ex}")
            return None

    def _get_emoji_texture(self, emoji_id: str) -> "Gdk.Texture | None":
        """Return a cached Gdk.Texture for a custom emoji, decoding from local bytes if needed."""
        if emoji_id in self._emoji_textures and self._emoji_textures[emoji_id] is not None:
            return self._emoji_textures[emoji_id]

        raw = self._emoji_bytes.get(emoji_id)
        if not raw:
            return None

        texture = self._bytes_to_texture(raw)
        self._emoji_textures[emoji_id] = texture
        return texture

    def _schedule_rebuild(self):
        """Coalesce rapid successive rebuilds into one GTK-thread update."""
        if self._rebuild_source_id:
            GLib.source_remove(self._rebuild_source_id)
        self._rebuild_source_id = GLib.idle_add(self._rebuild_sounds_list)

    def _rebuild_sounds_list(self):
        """Tear down and rebuild the guild expander rows."""
        self._rebuild_source_id = 0
        if self._sounds_list is None:
            return GLib.SOURCE_REMOVE

        # Remove all existing children
        while (child := self._sounds_list.get_first_child()) is not None:
            self._sounds_list.remove(child)

        if not self._sounds:
            placeholder = Adw.ActionRow(
                title=self.plugin_base.lm.get("actions.soundboard.no_sounds_found")
            )
            placeholder.set_sensitive(False)
            self._sounds_list.append(placeholder)
            GLib.idle_add(self._set_loading, False)
            return GLib.SOURCE_REMOVE

        saved_id = self.get_settings().get(SETTING_SOUND_ID, "")

        # Group sounds by guild_id, then sort groups alphabetically by guild name
        groups: dict[str, list[str]] = {}
        for sound_id, sound in self._sounds.items():
            groups.setdefault(sound["guild_id"], []).append(sound_id)

        sorted_groups = sorted(
            groups.items(),
            key=lambda item: self._guilds.get(item[0], {}).get("name", item[0]).casefold()
        )

        for guild_id, sound_ids in sorted_groups:
            guild_info = self._guilds.get(guild_id, {})
            guild_name = guild_info.get("name", f"Guild {guild_id}")

            # Build texture from cached bytes on the GTK thread if not yet done
            texture = guild_info.get("texture")
            if texture is None and guild_info.get("icon_bytes"):
                texture = self._bytes_to_texture(guild_info["icon_bytes"])
                guild_info["texture"] = texture  # cache for next rebuild

            expander = Adw.ExpanderRow(title=guild_name)
            expander.set_margin_bottom(4)

            avatar = Adw.Avatar(size=AVATAR_SIZE, text=guild_name, show_initials=True)
            if texture:
                avatar.set_custom_image(texture)
            expander.add_prefix(avatar)

            if saved_id in sound_ids:
                expander.set_expanded(True)

            for sound_id in sound_ids:
                sound    = self._sounds[sound_id]
                emoji    = sound.get("emoji", "")
                emoji_id = sound.get("emoji_id", "")

                # use image prefix for custom; embed in title for unicode
                if emoji_id:
                    label   = sound["name"]
                    texture = self._get_emoji_texture(emoji_id)
                else:
                    label   = f"{emoji} {sound['name']}".strip()
                    texture = None

                row = Adw.ActionRow(title=label)
                row.set_activatable(True)

                if texture:
                    img = Gtk.Image.new_from_paintable(texture)
                    img.set_pixel_size(AVATAR_SIZE)
                    row.add_prefix(img)

                check = Gtk.Image.new_from_icon_name("object-select-symbolic")
                check.set_visible(sound_id == saved_id)
                row.add_suffix(check)

                row.connect("activated", self._on_sound_row_activated, sound_id, sound)
                expander.add_row(row)

            self._sounds_list.append(expander)

        GLib.idle_add(self._set_loading, False)

        return GLib.SOURCE_REMOVE

    def _on_sound_row_activated(self, _row, sound_id: str, sound: dict):
        emoji    = sound.get("emoji", "")
        emoji_id = sound.get("emoji_id", "")
        settings = self.get_settings()
        settings[SETTING_SOUND_ID]   = sound_id
        settings[SETTING_GUILD_ID]   = sound["guild_id"]
        settings[SETTING_SOUND_NAME] = sound["name"]
        settings["sound_emoji"]      = emoji
        settings["sound_emoji_id"]   = emoji_id
        self.set_settings(settings)
        self.set_bottom_label(sound["name"])

        self._update_key_image(emoji, emoji_id)
        self._schedule_rebuild()

    def _update_key_image(self, emoji: str, emoji_id: str = ""):
        """Render the emoji and push it to the key."""
        img = None

        if emoji_id:
            raw = self._emoji_bytes.get(emoji_id)
            if raw:
                try:
                    img = Image.open(io.BytesIO(raw)).convert("RGBA")
                except Exception as ex:
                    log.warning(f"Failed to decode custom emoji {emoji_id}: {ex}")

        if img is None and emoji:
            img = render_emoji_to_pil(emoji)

        if img:
            GLib.idle_add(self.set_media, img, None, 0.85)
        else:
            GLib.idle_add(self.set_media, None)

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
