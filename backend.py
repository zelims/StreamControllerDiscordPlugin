import json

import requests
from streamcontroller_plugin_tools import BackendBase

from loguru import logger as log

from discordrpc import AsyncDiscord, commands


class Backend(BackendBase):
    def __init__(self):
        super().__init__()
        self.client_id: str = None
        self.client_secret: str = None
        self.extra_scopes: list[str] = []
        self.access_token: str = None
        self.refresh_token: str = None
        self.discord_client: AsyncDiscord = None
        self._is_authed: bool = False
        self._current_voice_channel: str = None
        self._is_reconnecting: bool = False
        self._voice_channel_users: dict = {}  # {user_id: {username, nick, volume, muted}}
        self._current_user_id: str = None  # Current user's ID (for filtering)
        self._soundboard_sounds: dict[str, dict] = {}
        self._guild_names: dict[str, str] = {}   # {guild_id: guild_name}
        self._guild_icons: dict[str, bytes] = {}  # {guild_id: raw png/jpg bytes}
        self._soundboard_emoji_bytes: dict[str, bytes] = {}  # {emoji_id: raw png bytes}

    def discord_callback(self, code, event):
        if code == 0:
            return
        try:
            event = json.loads(event)
        except Exception as ex:
            log.error(f"failed to parse discord event: {ex}")
            return
        log.debug(f"event data: {event}")
        resp_code = (
            event.get("data").get("code", 0) if isinstance(event.get("data"), dict) else 0
        )
        if resp_code in [4006, 4009]:
            if not self.refresh_token:
                self.setup_client()
                return
            try:
                token_resp = self.discord_client.refresh(self.refresh_token)
            except Exception as ex:
                log.error(f"failed to refresh token {ex}")
                self._update_tokens("", "")
                self.setup_client()
                return
            access_token = token_resp.get("access_token")
            refresh_token = token_resp.get("refresh_token")
            self._update_tokens(access_token, refresh_token)
            self.discord_client.authenticate(self.access_token)
            return
        match event.get("cmd"):
            case commands.AUTHORIZE:
                auth_code = event.get("data").get("code")
                token_resp = self.discord_client.get_access_token(auth_code)
                self.access_token = token_resp.get("access_token")
                self.refresh_token = token_resp.get("refresh_token")
                self.discord_client.authenticate(self.access_token)
                self.frontend.save_access_token(self.access_token)
                self.frontend.save_refresh_token(self.refresh_token)
            case commands.AUTHENTICATE:
                self.frontend.on_auth_callback(True)
                self._is_authed = True
                # Capture current user ID for filtering in UserVolume
                data = event.get("data", {})
                user = data.get("user", {})
                self._register_callbacks()
                self._current_user_id = user.get("id")
                self._get_current_voice_channel()
                self._soundboard_sounds.clear()
                self.get_soundboard_sounds()
            case commands.DISPATCH:
                evt = event.get("evt")
                self.frontend.trigger_event(evt, event.get("data"))
            case commands.GET_SELECTED_VOICE_CHANNEL:
                self._current_voice_channel = (
                    event.get("data").get("channel_id") if event.get("data") else None
                )
                self.frontend.trigger_event(commands.VOICE_CHANNEL_SELECT, event.get("data"))
            case commands.GET_CHANNEL:
                self.frontend.trigger_event(commands.GET_CHANNEL, event.get("data"))
            case commands.GET_SOUNDBOARD_SOUNDS:
                data = event.get("data")
                if isinstance(data, list):
                    sounds_raw = data
                else:
                    sounds_raw = data.get("sounds", []) if isinstance(data, dict) else []

                for s in sounds_raw:
                    emoji_id = s.get("emoji_id")
                    self.add_soundboard_sound({
                        "sound_id": str(s.get("sound_id", "0")),
                        "guild_id": str(s.get("guild_id", "0")),
                        "name":     s.get("name", "Unknown"),
                        "emoji":    s.get("emoji_name") or "",
                        "emoji_id": str(emoji_id) if emoji_id else "",
                    })
                self.frontend.trigger_event(commands.GET_SOUNDBOARD_SOUNDS, self._soundboard_sounds)
            case commands.GET_GUILD:
                data = event.get("data", {}) or {}
                guild_id = str(data.get("id", ""))
                guild_name = data.get("name", guild_id)
                icon_url = data.get("icon_url", None)
                if guild_id:
                    self._guild_names[guild_id] = guild_name
                    # Fetch and cache icon bytes in the backend so they survive
                    # across frontend action instances
                    if icon_url and guild_id not in self._guild_icons:
                        icon_bytes = self.fetch_icon_bytes(icon_url)
                        if icon_bytes:
                            self._guild_icons[guild_id] = icon_bytes
                    guild = {
                        "guild_id":   guild_id,
                        "guild_name": guild_name,
                        "icon_bytes": self._guild_icons.get(guild_id),
                    }
                    self.frontend.trigger_event(commands.GET_GUILD, guild)

    def _update_tokens(self, access_token: str = "", refresh_token: str = ""):
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.frontend.save_access_token(access_token)
        self.frontend.save_refresh_token(refresh_token)

    def setup_client(self):
        if self._is_reconnecting:
            log.debug("Already reconnecting, skipping duplicate attempt")
            return
        try:
            self._is_reconnecting = True
            self.discord_client = AsyncDiscord(self.client_id, self.client_secret, self.extra_scopes)
            self.discord_client.connect(self.discord_callback)
            if not self.access_token:
                self.discord_client.authorize()
            else:
                self.discord_client.authenticate(self.access_token)
        except Exception as ex:
            self.frontend.on_auth_callback(False, str(ex))
            log.error("failed to setup discord client: {0}", ex)
            if self.discord_client:
                self.discord_client.disconnect()
            self.discord_client = None
        finally:
            self._is_reconnecting = False

    def update_client_credentials(
        self,
        client_id: str,
        client_secret: str,
        extra_scopes: list[str],
        access_token: str = "",
        refresh_token: str = "",
    ):
        if None in (client_id, client_secret) or "" in (client_id, client_secret):
            self.frontend.on_auth_callback(
                False, "actions.base.credentials.missing_client_info"
            )
            return
        self.client_id = client_id
        self.client_secret = client_secret
        self.extra_scopes = extra_scopes
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.setup_client()

    def is_authed(self) -> bool:
        return self._is_authed

    def _register_callbacks(self):
        self.discord_client.subscribe(commands.VOICE_SETTINGS_UPDATE)
        self.discord_client.subscribe(commands.VOICE_CHANNEL_SELECT)
        self.discord_client.subscribe(commands.GET_CHANNEL)

    def _ensure_connected(self) -> bool:
        """Ensure client is connected, trigger reconnection if needed."""
        if self.discord_client is None or not self.discord_client.is_connected():
            if not self._is_reconnecting:
                self.setup_client()
            return False
        return True

    def set_mute(self, muted: bool):
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot set mute")
            return
        self.discord_client.set_voice_settings({"mute": muted})

    def set_deafen(self, muted: bool):
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot set deafen")
            return
        self.discord_client.set_voice_settings({"deaf": muted})

    def change_voice_channel(self, channel_id: str = None) -> bool:
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot change voice channel")
            return False
        self.discord_client.select_voice_channel(channel_id, True)
        return True

    def change_text_channel(self, channel_id: str) -> bool:
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot change text channel")
            return False
        self.discord_client.select_text_channel(channel_id)
        return True

    def set_push_to_talk(self, ptt: str) -> bool:
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot set push to talk")
            return False
        self.discord_client.set_voice_settings({"mode": {"type": ptt}})
        return True

    @property
    def current_voice_channel(self):
        return self._current_voice_channel

    @property
    def current_user_id(self):
        return self._current_user_id

    def _get_current_voice_channel(self):
        if not self._ensure_connected():
            log.warning(
                "Discord client not connected, cannot get current voice channel"
            )
            return
        self.discord_client.get_selected_voice_channel()

    def request_current_voice_channel(self):
        """Public method to request current voice channel state (dispatches to callbacks)."""
        self._get_current_voice_channel()

    # User volume control methods

    def set_user_volume(self, user_id: str, volume: int) -> bool:
        """Set volume for a specific user (0-200, 100 = normal)."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot set user volume")
            return False
        self.discord_client.set_user_voice_settings(user_id, volume=volume)
        if user_id in self._voice_channel_users:
            self._voice_channel_users[user_id]["volume"] = volume
        return True

    def set_user_mute(self, user_id: str, muted: bool) -> bool:
        """Mute/unmute a specific user locally."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot set user mute")
            return False
        self.discord_client.set_user_voice_settings(user_id, mute=muted)
        if user_id in self._voice_channel_users:
            self._voice_channel_users[user_id]["muted"] = muted
        return True

    def update_voice_channel_user(self, user_id: str, username: str, nick: str = None,
                                   volume: int = 100, muted: bool = False):
        """Track a user in the current voice channel."""
        self._voice_channel_users[user_id] = {
            "username": username,
            "nick": nick,
            "volume": volume,
            "muted": muted
        }

    def remove_voice_channel_user(self, user_id: str):
        """Remove a user from tracking when they leave."""
        self._voice_channel_users.pop(user_id, None)

    def clear_voice_channel_users(self):
        """Clear all tracked users (when leaving voice channel)."""
        self._voice_channel_users.clear()

    def get_voice_channel_users(self) -> dict:
        """Get a copy of the current voice channel users."""
        return self._voice_channel_users.copy()

    def get_channel(self, channel_id: str) -> bool:
        """Fetch channel information including voice states."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot get channel")
            return False
        self.discord_client.get_channel(channel_id)
        return True

    def subscribe_voice_states(self, channel_id: str) -> bool:
        """Subscribe to voice state events for a specific channel."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot subscribe to voice states")
            return False
        args = {"channel_id": channel_id}
        self.discord_client.subscribe(commands.VOICE_STATE_CREATE, args)
        self.discord_client.subscribe(commands.VOICE_STATE_DELETE, args)
        self.discord_client.subscribe(commands.VOICE_STATE_UPDATE, args)
        return True

    def unsubscribe_voice_states(self, channel_id: str) -> bool:
        """Unsubscribe from voice state events for a specific channel."""
        if not self._ensure_connected():
            return False
        args = {"channel_id": channel_id}
        self.discord_client.unsubscribe(commands.VOICE_STATE_CREATE, args)
        self.discord_client.unsubscribe(commands.VOICE_STATE_DELETE, args)
        self.discord_client.unsubscribe(commands.VOICE_STATE_UPDATE, args)
        return True

    def clear_soundboard_sounds(self):
        self._soundboard_sounds.clear()

    def add_soundboard_sound(self, sound: dict) -> bool:
        """Add sounds to backend cache."""
        if not self._ensure_connected():
            return

        if not sound:
            return

        sound_id = sound["sound_id"]

        self._soundboard_sounds[sound_id] = {
            "sound_id": sound_id,
            "guild_id": sound["guild_id"],
            "name":     sound["name"],
            "emoji":    sound["emoji"],
            "emoji_id": sound.get("emoji_id", ""),
        }

    def get_soundboard_sounds(self) -> bool:
        """Request the list of soundboard sounds over IPC."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot get soundboard sounds")
            return False
        self.discord_client.get_soundboard_sounds()
        return True

    def play_soundboard_sound(self, sound_id: str = "1", guild_id: str = "0") -> bool:
        """Play a soundboard sound in the user's current voice channel."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot play soundboard sound")
            return False
        self.discord_client.play_soundboard_sound(sound_id, guild_id)
        return True

    def fetch_icon_bytes(self, url: str) -> bytes | None:
        """Download an image URL to raw bytes."""
        try:
            resp = requests.get(url, timeout=5)
            resp.raise_for_status()
            return resp.content
        except Exception as ex:
            log.warning(f"Failed to fetch icon {url}: {ex}")
            return None

    def get_soundboard_emoji_bytes(self, emoji_id: str) -> bytes | None:
        """Return cached bytes for a custom emoji, fetching from CDN if needed."""
        if not emoji_id:
            return None
        if emoji_id not in self._soundboard_emoji_bytes:
            url = f"https://cdn.discordapp.com/emojis/{emoji_id}.png?size=64"
            data = self.fetch_icon_bytes(url)
            if data:
                self._soundboard_emoji_bytes[emoji_id] = data
        return self._soundboard_emoji_bytes.get(emoji_id)

    def get_guild(self, guild_id: str) -> bool:
        """Request guild info (including name) for a given guild_id."""
        if not self._ensure_connected():
            log.warning("Discord client not connected, cannot get guild")
            return False
        self.discord_client.get_guild(guild_id)
        return True

    def close(self):
        if self.discord_client:
            try:
                self.discord_client.disconnect()
            except Exception as ex:
                log.error(f"Error disconnecting Discord client: {ex}")
            self.discord_client = None
        self._is_authed = False


backend = Backend()
