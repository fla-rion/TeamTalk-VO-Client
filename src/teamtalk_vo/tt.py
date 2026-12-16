"""TeamTalk-5-Client für Android über das offizielle Java-SDK (dk.bearware).

Zugriff auf Java per Chaquopy (``from java import jclass``). Der Client ist
ereignisgesteuert und blockiert nie: ``pump()`` wird regelmäßig aus dem
UI-Thread aufgerufen, holt alle anstehenden SDK-Nachrichten ab und meldet sie
über ``on_event(name, **daten)`` weiter. Kanäle und Benutzer werden aus den
Server-Events mitgeführt (so macht es auch der offizielle TeamTalk-Android-Client).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from java import jclass

TeamTalk5 = jclass("dk.bearware.TeamTalk5")
TTMessage = jclass("dk.bearware.TTMessage")
TextMessage = jclass("dk.bearware.TextMessage")
ClientEvent = jclass("dk.bearware.ClientEvent")
TextMsgType = jclass("dk.bearware.TextMsgType")
SoundLevel = jclass("dk.bearware.SoundLevel")
SoundDeviceConstants = jclass("dk.bearware.SoundDeviceConstants")
UserState = jclass("dk.bearware.UserState")

SOUND_DEVICE = SoundDeviceConstants.TT_SOUNDDEVICE_ID_OPENSLES_DEFAULT
# Lange Textnachrichten teilt das SDK in Stücke dieser Länge.
_MAX_TEXT = 480


@dataclass
class ChannelInfo:
    id: int
    parent_id: int
    name: str
    topic: str
    password: bool


@dataclass
class UserInfo:
    id: int
    nickname: str
    username: str
    channel_id: int
    state: int
    status_msg: str

    @property
    def display_name(self) -> str:
        return self.nickname or self.username or f"Benutzer {self.id}"

    @property
    def talking(self) -> bool:
        return bool(self.state & UserState.USERSTATE_VOICE)


def _str(value) -> str:
    return str(value) if value is not None else ""


class TeamTalkClient:
    """Dünne, ereignisgesteuerte Schicht über dk.bearware.TeamTalk5."""

    def __init__(self, on_event: Callable[..., None]) -> None:
        self._tt = TeamTalk5()
        self._msg = TTMessage()
        self._on_event = on_event
        self._login: Optional[tuple] = None
        self._login_cmd = 0
        self._join_cmd = 0
        self.logged_in = False
        self.my_user_id = 0
        self.channels: Dict[int, ChannelInfo] = {}
        self.users: Dict[int, UserInfo] = {}
        self._text_parts: Dict[tuple, str] = {}
        self.sound_input_ok = False
        self.sound_output_ok = False

    # ------------------------------------------------------------------
    # Verbindung
    # ------------------------------------------------------------------

    def connect(self, host: str, tcp_port: int, udp_port: int, nickname: str,
                username: str, password: str, client_name: str,
                encrypted: bool = False) -> bool:
        self.disconnect(notify=False)
        self._login = (nickname, username, password, client_name)
        return bool(self._tt.connect(host, int(tcp_port), int(udp_port), 0, 0, bool(encrypted)))

    def disconnect(self, notify: bool = True) -> None:
        was_active = notify and (self.logged_in or self._login is not None)
        self.enable_voice_transmission(False)
        try:
            self._tt.disconnect()
        except Exception:
            pass
        self._close_sound()
        self._reset_state()
        if was_active:
            self._on_event("disconnected")

    def _reset_state(self) -> None:
        self._login = None
        self._login_cmd = 0
        self._join_cmd = 0
        self.logged_in = False
        self.my_user_id = 0
        self.channels.clear()
        self.users.clear()
        self._text_parts.clear()

    # ------------------------------------------------------------------
    # Audio
    # ------------------------------------------------------------------

    def init_sound(self) -> None:
        """Lautsprecher und (falls erlaubt) Mikrofon öffnen."""
        if not self.sound_output_ok:
            self.sound_output_ok = bool(self._tt.initSoundOutputDevice(SOUND_DEVICE))
        if not self.sound_input_ok:
            self.sound_input_ok = bool(self._tt.initSoundInputDevice(SOUND_DEVICE))

    def _close_sound(self) -> None:
        if self.sound_input_ok:
            self._tt.closeSoundInputDevice()
        if self.sound_output_ok:
            self._tt.closeSoundOutputDevice()
        self.sound_input_ok = self.sound_output_ok = False

    def enable_voice_transmission(self, enable: bool) -> bool:
        return bool(self._tt.enableVoiceTransmission(bool(enable)))

    def enable_voice_activation(self, enable: bool) -> bool:
        return bool(self._tt.enableVoiceActivation(bool(enable)))

    def set_voice_activation_level(self, level: int) -> None:
        self._tt.setVoiceActivationLevel(int(level))

    def set_output_volume_percent(self, percent: float) -> None:
        """0–100 %, 50 % = SDK-Standardlautstärke."""
        vol = int(SoundLevel.SOUND_VOLUME_DEFAULT * percent / 50.0)
        self._tt.setSoundOutputVolume(max(SoundLevel.SOUND_VOLUME_MIN,
                                          min(vol, SoundLevel.SOUND_VOLUME_MAX)))

    def set_input_gain_percent(self, percent: float) -> None:
        """0–100 %, 50 % = SDK-Standardverstärkung."""
        gain = int(SoundLevel.SOUND_GAIN_DEFAULT * percent / 50.0)
        self._tt.setSoundInputGainLevel(max(SoundLevel.SOUND_GAIN_MIN,
                                            min(gain, SoundLevel.SOUND_GAIN_MAX)))

    def set_output_mute(self, mute: bool) -> None:
        self._tt.setSoundOutputMute(bool(mute))

    # ------------------------------------------------------------------
    # Kanäle und Nachrichten
    # ------------------------------------------------------------------

    @property
    def my_channel_id(self) -> int:
        return int(self._tt.getMyChannelID()) if self.logged_in else 0

    def channel_path(self, channel_id: int) -> str:
        return _str(self._tt.getChannelPath(int(channel_id))) or "/"

    def join_channel(self, channel_id: int, password: str = "") -> None:
        self._join_cmd = int(self._tt.doJoinChannelByID(int(channel_id), password or ""))

    def leave_channel(self) -> None:
        self._tt.doLeaveChannel()

    def users_in_channel(self, channel_id: int) -> List[UserInfo]:
        users = [u for u in self.users.values() if u.channel_id == channel_id]
        return sorted(users, key=lambda u: u.display_name.lower())

    def send_channel_message(self, text: str) -> bool:
        channel_id = self.my_channel_id
        if channel_id <= 0 or not text:
            return False
        for i in range(0, len(text), _MAX_TEXT):
            msg = TextMessage()
            msg.nMsgType = TextMsgType.MSGTYPE_CHANNEL
            msg.nChannelID = channel_id
            msg.szMessage = text[i:i + _MAX_TEXT]
            msg.bMore = i + _MAX_TEXT < len(text)
            if self._tt.doTextMessage(msg) < 0:
                return False
        return True

    def error_message(self, code: int) -> str:
        return _str(TeamTalk5.getErrorMessage(int(code)))

    # ------------------------------------------------------------------
    # Ereignisse
    # ------------------------------------------------------------------

    def pump(self, max_messages: int = 200) -> None:
        """Alle anstehenden SDK-Nachrichten verarbeiten (nicht blockierend)."""
        for _ in range(max_messages):
            if not self._tt.getMessage(self._msg, 0):
                return
            try:
                self._handle(self._msg)
            except Exception as exc:  # ein kaputtes Event darf die App nicht beenden
                self._on_event("log", text=f"Fehler bei Event {self._msg.nClientEvent}: {exc}")

    def _handle(self, m) -> None:
        ev = m.nClientEvent
        CE = ClientEvent
        if ev == CE.CLIENTEVENT_NONE:
            return
        if ev == CE.CLIENTEVENT_CON_SUCCESS:
            if self._login:
                self._login_cmd = int(self._tt.doLoginEx(*self._login))
            self._on_event("connected")
        elif ev in (CE.CLIENTEVENT_CON_FAILED, CE.CLIENTEVENT_CON_CRYPT_ERROR):
            reason = ("Verschlüsselung fehlgeschlagen" if ev == CE.CLIENTEVENT_CON_CRYPT_ERROR
                      else "Server nicht erreichbar")
            self.disconnect(notify=False)
            self._on_event("connect_failed", message=reason)
        elif ev == CE.CLIENTEVENT_CON_LOST:
            self.disconnect(notify=False)
            self._on_event("connection_lost")
        elif ev == CE.CLIENTEVENT_CMD_ERROR:
            text = _str(m.clienterrormsg.szErrorMsg) if m.clienterrormsg else ""
            if m.nSource == self._login_cmd:
                self.disconnect(notify=False)
                self._on_event("connect_failed", message=f"Anmeldung abgelehnt: {text}")
            elif m.nSource == self._join_cmd:
                self._on_event("join_failed", message=text)
            else:
                self._on_event("command_error", message=text)
        elif ev == CE.CLIENTEVENT_CMD_MYSELF_LOGGEDIN:
            self.logged_in = True
            self.my_user_id = int(m.nSource)
            self.init_sound()
            self._on_event("logged_in")
        elif ev == CE.CLIENTEVENT_CMD_MYSELF_KICKED:
            self.disconnect(notify=False)
            self._on_event("kicked")
        elif ev in (CE.CLIENTEVENT_CMD_CHANNEL_NEW, CE.CLIENTEVENT_CMD_CHANNEL_UPDATE):
            c = m.channel
            self.channels[c.nChannelID] = ChannelInfo(
                c.nChannelID, c.nParentID, _str(c.szName), _str(c.szTopic), bool(c.bPassword))
            self._on_event("channels_changed")
        elif ev == CE.CLIENTEVENT_CMD_CHANNEL_REMOVE:
            self.channels.pop(m.channel.nChannelID, None)
            self._on_event("channels_changed")
        elif ev in (CE.CLIENTEVENT_CMD_USER_LOGGEDIN, CE.CLIENTEVENT_CMD_USER_UPDATE,
                    CE.CLIENTEVENT_CMD_USER_JOINED, CE.CLIENTEVENT_CMD_USER_LEFT,
                    CE.CLIENTEVENT_USER_STATECHANGE):
            self._handle_user(ev, m.user)
        elif ev == CE.CLIENTEVENT_CMD_USER_LOGGEDOUT:
            self.users.pop(m.user.nUserID, None)
            self._on_event("users_changed")
        elif ev == CE.CLIENTEVENT_CMD_USER_TEXTMSG:
            self._handle_text(m.textmessage)

    def _handle_user(self, ev, u) -> None:
        CE = ClientEvent
        old = self.users.get(u.nUserID)
        info = UserInfo(u.nUserID, _str(u.szNickname), _str(u.szUsername),
                        int(u.nChannelID), int(u.uUserState), _str(u.szStatusMsg))
        if ev == CE.CLIENTEVENT_CMD_USER_LEFT:
            # Beim Verlassen meldet das SDK den verlassenen Kanal in nSource.
            left_channel = old.channel_id if old else int(self._msg.nSource)
            info.channel_id = 0
            self.users[info.id] = info
            if u.nUserID != self.my_user_id and left_channel == self.my_channel_id:
                self._on_event("user_left_my_channel", user=info)
            self._on_event("users_changed")
            return
        self.users[info.id] = info
        if ev == CE.CLIENTEVENT_CMD_USER_JOINED:
            if u.nUserID == self.my_user_id:
                self._on_event("joined_channel", channel_id=info.channel_id)
            elif info.channel_id == self.my_channel_id:
                self._on_event("user_joined_my_channel", user=info)
        if ev == CE.CLIENTEVENT_USER_STATECHANGE:
            self._on_event("user_state", user=info)
        else:
            self._on_event("users_changed")

    def _handle_text(self, t) -> None:
        key = (int(t.nMsgType), int(t.nFromUserID), int(t.nChannelID))
        text = self._text_parts.pop(key, "") + _str(t.szMessage)
        if t.bMore:
            self._text_parts[key] = text
            return
        sender = self.users.get(int(t.nFromUserID))
        name = sender.display_name if sender else _str(t.szFromUsername)
        kind = {TextMsgType.MSGTYPE_CHANNEL: "channel",
                TextMsgType.MSGTYPE_USER: "private",
                TextMsgType.MSGTYPE_BROADCAST: "broadcast"}.get(int(t.nMsgType), "other")
        self._on_event("text_message", kind=kind, sender=name, text=text,
                       own=int(t.nFromUserID) == self.my_user_id)
