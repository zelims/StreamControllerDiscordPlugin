from gi.repository import Gtk, Adw
import gi

from loguru import logger as log

from src.backend.PluginManager import PluginBase

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

KEY_CLIENT_SECRET = "client_secret"
KEY_CLIENT_ID = "client_id"
KEY_EXTRA_SCOPES = "extra_scopes"
KEY_SCOPE_VOICE_READ = "rpc.voice.read"
KEY_SCOPE_VOICE_WRITE = "rpc.voice.write"


class PluginSettings:
    _status_label: Gtk.Label
    _client_id: Adw.EntryRow
    _client_secret: Adw.PasswordEntryRow
    _auth_button: Gtk.Button
    _rpc_voice_check: Gtk.CheckButton

    def __init__(self, plugin_base: PluginBase):
        self._plugin_base = plugin_base
        self._settings_cache = None

    def get_settings_area(self) -> Adw.PreferencesGroup:
        if not self._plugin_base.backend.is_authed():
            self._status_label = Gtk.Label(
                label=self._plugin_base.lm.get("actions.base.credentials.failed"),
                css_classes=["discord-controller-red"],
            )
        else:
            self._status_label = Gtk.Label(
                label=self._plugin_base.lm.get(
                    "actions.base.credentials.authenticated"
                ),
                css_classes=["discord-controller-green"],
            )
        self._client_id = Adw.EntryRow(
            title=self._plugin_base.lm.get("actions.base.client_id")
        )
        self._client_secret = Adw.PasswordEntryRow(
            title=self._plugin_base.lm.get("actions.base.client_secret")
        )
        self._rpc_voice_check = Gtk.CheckButton()
        self._auth_button = Gtk.Button(
            label=self._plugin_base.lm.get("actions.base.validate")
        )
        self._status_label.set_margin_top(15)
        self._auth_button.set_margin_top(5)
        self._auth_button.set_margin_bottom(10)
        self._client_id.connect("notify::text", self._on_change_client_id)
        self._client_secret.connect("notify::text", self._on_change_client_secret)
        self._rpc_voice_check.connect("toggled", self._on_rpc_voice_check_toggled)
        self._auth_button.connect("clicked", self._on_auth_clicked)

        gh_link_label = self._plugin_base.lm.get("actions.info.link.label")
        gh_link_text = self._plugin_base.lm.get("actions.info.link.text")
        gh_label = Gtk.Label(
            use_markup=True,
            label=f'{gh_link_label} <a href="https://github.com/ImDevinC/StreamControllerDiscordPlugin">{gh_link_text}</a>',
        )

        extra_scopes_row = Adw.ActionRow(
            title=self._plugin_base.lm.get("actions.base.extra_permissions.voice.title"),
            subtitle=self._plugin_base.lm.get("actions.base.extra_permissions.voice.subtitle")
        )
        extra_scopes_row.add_suffix(self._rpc_voice_check)

        self._load_settings()
        self._enable_auth()

        extra_settings_group = Adw.PreferencesGroup()
        extra_settings_group.set_title(self._plugin_base.lm.get("actions.base.extra_permissions.title"))
        extra_settings_group.add(extra_scopes_row)

        pref_group = Adw.PreferencesGroup()
        pref_group.set_title(self._plugin_base.lm.get("actions.base.credentials.title"))
        pref_group.add(self._client_id)
        pref_group.add(self._client_secret)
        pref_group.add(extra_settings_group)
        pref_group.add(self._status_label)
        pref_group.add(self._auth_button)
        pref_group.add(gh_label)
        return pref_group

    def _get_cached_settings(self):
        """Get settings from cache or load from storage."""
        if self._settings_cache is None:
            self._settings_cache = self._plugin_base.get_settings()
        return self._settings_cache

    def _invalidate_cache(self):
        """Invalidate settings cache after modifications."""
        self._settings_cache = None

    def _load_settings(self):
        settings = self._get_cached_settings()
        client_id = settings.get(KEY_CLIENT_ID, "")
        client_secret = settings.get(KEY_CLIENT_SECRET, "")
        extra_scopes = settings.get(KEY_EXTRA_SCOPES, [])
        for scope in extra_scopes:
            if scope in [KEY_SCOPE_VOICE_READ, KEY_SCOPE_VOICE_WRITE]:
                self._rpc_voice_check.set_active(True)
        self._client_id.set_text(client_id)
        self._client_secret.set_text(client_secret)

    def _update_status(self, message: str, is_error: bool):
        style = "discord-controller-red" if is_error else "discord-controller-green"
        self._status_label.set_text(message)
        self._status_label.set_css_classes([style])

    def _update_settings(self, key: str, value: str):
        settings = self._get_cached_settings()
        settings[key] = value
        self._plugin_base.set_settings(settings)
        self._invalidate_cache()

    def _update_scopes(self, key: str, value: str):
        settings = self._get_cached_settings()
        extra_scopes = settings.get(KEY_EXTRA_SCOPES, [])

        if value and key not in extra_scopes:
            extra_scopes.append(key)
        elif not value and key in extra_scopes:
            extra_scopes.remove(key)

        settings[KEY_EXTRA_SCOPES] = extra_scopes
        self._plugin_base.set_settings(settings)
        self._invalidate_cache()

    def _on_change_client_id(self, entry, _):
        val = entry.get_text().strip()
        self._update_settings(KEY_CLIENT_ID, val)
        self._enable_auth()

    def _on_change_client_secret(self, entry, _):
        val = entry.get_text().strip()
        self._update_settings(KEY_CLIENT_SECRET, val)
        self._enable_auth()

    def _on_rpc_voice_check_toggled(self, entry):
        val = entry.get_active()
        self._update_scopes(KEY_SCOPE_VOICE_READ, val)
        self._update_scopes(KEY_SCOPE_VOICE_WRITE, val)

    def _on_auth_clicked(self, _):
        if not self._plugin_base.backend:
            self._update_status("Failed to load backend", True)
            return
        settings = self._get_cached_settings()
        client_id = settings.get(KEY_CLIENT_ID)
        client_secret = settings.get(KEY_CLIENT_SECRET)
        extra_scopes = settings.get(KEY_EXTRA_SCOPES)
        self._plugin_base.auth_callback_fn = self._on_auth_completed
        self._plugin_base.backend.update_client_credentials(client_id, client_secret, extra_scopes)

    def _enable_auth(self):
        settings = self._get_cached_settings()
        client_secret = settings.get(KEY_CLIENT_SECRET, "")
        client_id = settings.get(KEY_CLIENT_ID, "")
        self._auth_button.set_sensitive(len(client_id) > 0 and len(client_secret) > 0)

    def _on_auth_completed(self, success: bool, message: str = ""):
        self._enable_auth()
        if not message:
            lm_key = "authenticated" if success else "failed"
            message = self._plugin_base.lm.get(f"actions.base.credentials.{lm_key}")
        self._update_status(message, not success)
