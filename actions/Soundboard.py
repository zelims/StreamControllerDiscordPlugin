import io
import html
from gi.repository import Adw, Gtk, GLib
from PIL import Image

from loguru import logger as log

from .DiscordCore import DiscordCore
from src.backend.PluginManager.EventAssigner import EventAssigner
from src.backend.PluginManager.InputBases import Input

from ..discordrpc.commands import GET_SOUNDBOARD_SOUNDS, GET_GUILD

from ..utils.emoji import render_emoji_to_pil
from ..utils.gui import AVATAR_SIZE

SETTING_SOUND_ID = "sound_id"
SETTING_GUILD_ID = "guild_id"
SETTING_SOUND_NAME = "sound_name"


class Soundboard(DiscordCore):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_configuration = True

        # define UI
        self._sounds_list: Gtk.ListBox | None = None
        self._refresh_btn: Gtk.Button | None = None
        self._spinner: Gtk.Spinner | None = None
        self._rebuild_source_id: int = 0

        self._sounds = {}
        self._guilds = {}

        # register callbacks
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
        if self.backend and self.backend.is_authed():
            self._sounds = self.backend.get_soundboard_sounds()
            self._guilds = self.backend.get_cached_guilds()
        self._refresh_key_display()

    def _on_sounds_received(self, *args, **kwargs):
        """Called when the full soundboard list arrives."""
        self._sounds = args[1]
        self._refresh_key_display()
        self._schedule_rebuild()

    def _on_guild_name_received(self, *args, **kwargs):
        """Called for each GET_GUILD response."""
        self._guilds = args[1]
        self._schedule_rebuild()

    def create_event_assigners(self):
        self.event_manager.add_event_assigner(
            EventAssigner(
                id="play-sound",
                ui_label="play-sound",
                default_event=Input.Key.Events.DOWN,
                callback=self._on_press,
            ))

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
        self._refresh_btn = Gtk.Button(label=self.plugin_base.lm.get("actions.soundboard.refresh"))
        self._refresh_btn.set_valign(Gtk.Align.CENTER)
        self._refresh_btn.connect("clicked", self._on_refresh_clicked)

        self._spinner = Gtk.Spinner()
        self._spinner.set_valign(Gtk.Align.CENTER)
        self._spinner.set_visible(False)

        refresh_row = Adw.ActionRow(title=self.plugin_base.lm.get("actions.soundboard.refresh_description"))
        refresh_row.add_suffix(self._spinner)
        refresh_row.add_suffix(self._refresh_btn)

        self._sounds_list = Gtk.ListBox()
        self._sounds_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._sounds_list.add_css_class("boxed-list")
        self._sounds_list.set_margin_top(8)

        if self._sounds:
            self._rebuild_sounds_list()
        else:
            self._set_loading(True)

        return [self._sounds_list, refresh_row]

    def _on_refresh_clicked(self, _btn):
        self._set_loading(True)
        if not self.backend:
            log.warning("Cannot refresh sounds: no backend")
            GLib.idle_add(self._set_loading, False)
            return
        if not self.backend.is_authed():
            log.warning("Cannot refresh sounds: not authenticated")
            GLib.idle_add(self._set_loading, False)
            return
        self.backend.refresh_soundboard()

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
            placeholder = Adw.ActionRow(title=self.plugin_base.lm.get("actions.soundboard.no_sounds_found"))
            placeholder.set_sensitive(False)
            self._sounds_list.append(placeholder)
            GLib.idle_add(self._set_loading, False)
            return GLib.SOURCE_REMOVE

        saved_id = self.get_settings().get(SETTING_SOUND_ID, "")

        # Group sounds by guild_id, then sort groups alphabetically by guild name
        groups: dict[str, list[str]] = {}
        for sound_id, sound in self._sounds.items():
            groups.setdefault(sound["guild_id"], []).append(sound_id)

        sorted_groups = sorted(groups.items(),
                               key=lambda item: self._guilds.get(item[0], {}).get("name", item[0]).casefold())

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
                sound = self._sounds[sound_id]
                emoji = sound.get("emoji", "")
                emoji_id = sound.get("emoji_id", "")

                # use image prefix for custom; embed in title for unicode
                if emoji_id:
                    label = sound["name"]
                    texture = self._get_emoji_texture(emoji_id)
                else:
                    label = f"{emoji} {sound['name']}".strip()
                    texture = None

                row = Adw.ActionRow(title=html.escape(label))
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
        emoji = sound.get("emoji", "")
        emoji_id = sound.get("emoji_id", "")
        settings = self.get_settings()
        settings[SETTING_SOUND_ID] = sound_id
        settings[SETTING_GUILD_ID] = sound["guild_id"]
        settings[SETTING_SOUND_NAME] = sound["name"]
        settings["sound_emoji"] = emoji
        settings["sound_emoji_id"] = emoji_id
        self.set_settings(settings)
        self.set_bottom_label(sound["name"])

        self._update_key_image(emoji, emoji_id)
        self._schedule_rebuild()

    def _refresh_key_display(self):
        """Re-apply the configured sound's label/image now that fresh data has arrived."""
        settings = self.get_settings()
        sound_id = settings.get(SETTING_SOUND_ID, "")
        if not sound_id:
            log.warning("Sound ID not set")
            return

        sound = self._sounds.get(sound_id)
        if sound:
            name = sound.get("name", "")
            emoji = sound.get("emoji", "")
            emoji_id = sound.get("emoji_id", "")
        else:
            name = settings.get(SETTING_SOUND_NAME, "")
            emoji = settings.get("sound_emoji", "")
            emoji_id = settings.get("sound_emoji_id", "")

        GLib.idle_add(
            self.set_bottom_label,
            name or self.plugin_base.lm.get("actions.soundboard.no_sound_set"),
        )
        self._update_key_image(emoji, emoji_id)

    def _update_key_image(self, emoji: str, emoji_id: str = ""):
        """Render the emoji and push it to the key."""
        img = None

        if emoji_id:
            raw = self.backend.get_emoji_bytes(emoji_id)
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
