"""TeamTalk-5-Client für Android über das offizielle Java-SDK (dk.bearware).

Zugriff auf Java per Chaquopy (``from java import jclass``). Der Client ist
ereignisgesteuert und blockiert nie: ``pump()`` wird regelmäßig aus dem
UI-Thread aufgerufen, holt alle anstehenden SDK-Nachrichten ab und meldet sie
über ``on_event(name, **daten)`` weiter. Kanäle, Benutzer und Dateien werden aus
den Server-Events mitgeführt (so macht es auch der offizielle TeamTalk-Android-Client).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from java import jclass

TeamTalk5 = jclass("dk.bearware.TeamTalk5")
TTMessage = jclass("dk.bearware.TTMessage")
TextMessage = jclass("dk.bearware.TextMessage")
Channel = jclass("dk.bearware.Channel")
ServerProperties = jclass("dk.bearware.ServerProperties")
UserAccount = jclass("dk.bearware.UserAccount")
ClientEvent = jclass("dk.bearware.ClientEvent")
TextMsgType = jclass("dk.bearware.TextMsgType")
SoundLevel = jclass("dk.bearware.SoundLevel")
SoundDeviceConstants = jclass("dk.bearware.SoundDeviceConstants")
UserState = jclass("dk.bearware.UserState")
UserType = jclass("dk.bearware.UserType")
UserRight = jclass("dk.bearware.UserRight")
StreamType = jclass("dk.bearware.StreamType")
ChannelType = jclass("dk.bearware.ChannelType")
BanType = jclass("dk.bearware.BanType")
FileTransferStatus = jclass("dk.bearware.FileTransferStatus")
Subscription = jclass("dk.bearware.Subscription")
SoundDeviceEffects = jclass("dk.bearware.SoundDeviceEffects")
BannedUser = jclass("dk.bearware.BannedUser")
ServerStatistics = jclass("dk.bearware.ServerStatistics")
ClientStatistics = jclass("dk.bearware.ClientStatistics")
AudioFileFormat = jclass("dk.bearware.AudioFileFormat")
VideoCodec = jclass("dk.bearware.VideoCodec")
MediaFileStatus = jclass("dk.bearware.MediaFileStatus")
MediaFilePlayback = jclass("dk.bearware.MediaFilePlayback")

SOUND_DEVICE = SoundDeviceConstants.TT_SOUNDDEVICE_ID_OPENSLES_DEFAULT
# Lange Textnachrichten teilt das SDK in Stücke dieser Länge.
_MAX_TEXT = 480
# Statusmodi wie im offiziellen TeamTalk-Client.
STATUS_ONLINE = 0
STATUS_AWAY = 1
STATUS_QUESTION = 2


@dataclass
class ChannelInfo:
    id: int
    parent_id: int
    name: str
    topic: str
    password: bool
    max_users: int
    channel_type: int = 0

    @property
    def permanent(self) -> bool:
        return bool(self.channel_type & ChannelType.CHANNEL_PERMANENT)

    @property
    def hidden(self) -> bool:
        return bool(self.channel_type & ChannelType.CHANNEL_HIDDEN)

    @property
    def classroom(self) -> bool:
        return bool(self.channel_type & ChannelType.CHANNEL_CLASSROOM)


@dataclass
class UserInfo:
    id: int
    nickname: str
    username: str
    channel_id: int
    state: int
    status_mode: int
    status_msg: str
    client_name: str
    ip_address: str
    user_type: int
    subscriptions: int = 0

    @property
    def display_name(self) -> str:
        return self.nickname or self.username or f"Benutzer {self.id}"

    @property
    def talking(self) -> bool:
        return bool(self.state & UserState.USERSTATE_VOICE)

    @property
    def away(self) -> bool:
        return (self.status_mode & 0xFF) == STATUS_AWAY

    @property
    def is_admin(self) -> bool:
        return self.user_type == UserType.USERTYPE_ADMIN


@dataclass
class AccountInfo:
    username: str
    password: str
    user_type: int
    rights: int
    note: str
    init_channel: str
    last_login: str

    @property
    def is_admin(self) -> bool:
        return self.user_type == UserType.USERTYPE_ADMIN


@dataclass
class BanInfo:
    ip: str
    username: str
    nickname: str
    channel_path: str
    owner: str
    time: str
    types: int
    raw: object = None


@dataclass
class FileInfo:
    id: int
    channel_id: int
    name: str
    size: int
    uploader: str


@dataclass
class TransferInfo:
    id: int
    channel_id: int
    name: str
    local_path: str
    size: int
    transferred: int
    inbound: bool
    status: int


ClientFlagClass = jclass("dk.bearware.ClientFlag")


def DEFAULT_ACCOUNT_RIGHTS(R) -> int:
    """Übliche Rechte eines normalen Kontos (wie im offiziellen Client)."""
    return int(R.USERRIGHT_MULTI_LOGIN | R.USERRIGHT_VIEW_ALL_USERS
               | R.USERRIGHT_CREATE_TEMPORARY_CHANNEL | R.USERRIGHT_UPLOAD_FILES
               | R.USERRIGHT_DOWNLOAD_FILES | R.USERRIGHT_TRANSMIT_VOICE
               | R.USERRIGHT_TEXTMESSAGE_USER | R.USERRIGHT_TEXTMESSAGE_CHANNEL
               | R.USERRIGHT_TRANSMIT_MEDIAFILE)


def _str(value) -> str:
    return str(value) if value is not None else ""


def format_size(size: int) -> str:
    for unit in ("Bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "Bytes" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size} Bytes"


class TeamTalkClient:
    """Dünne, ereignisgesteuerte Schicht über dk.bearware.TeamTalk5."""

    def __init__(self, on_event: Callable[..., None]) -> None:
        self._tt = TeamTalk5()
        self._msg = TTMessage()
        self._on_event = on_event
        self._login: Optional[tuple] = None
        self._login_cmd = 0
        self._join_cmd = 0
        self._pending: Dict[int, str] = {}  # Befehls-ID → Beschreibung
        self.logged_in = False
        self.synced = False  # True, sobald der Server alle Anfangsdaten geschickt hat
        self.my_user_id = 0
        self.my_user_type = UserType.USERTYPE_NONE
        self.my_user_rights = 0
        self.server_name = ""
        self.motd = ""
        self.server_version = ""
        self.channels: Dict[int, ChannelInfo] = {}
        self.users: Dict[int, UserInfo] = {}
        self.files: Dict[int, FileInfo] = {}
        self.transfers: Dict[int, TransferInfo] = {}
        self._text_parts: Dict[tuple, str] = {}
        self.sound_input_ok = False
        self.sound_output_ok = False
        self.accounts: List[AccountInfo] = []
        self.bans: List[BanInfo] = []
        self.recording = False
        self.streaming = False
        self.stream_elapsed = 0
        self.stream_duration = 0
        self.stream_paused = False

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
        self.enable_voice_activation(False)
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
        self._pending.clear()
        self.logged_in = False
        self.synced = False
        self.my_user_id = 0
        self.my_user_type = UserType.USERTYPE_NONE
        self.my_user_rights = 0
        self.server_name = self.motd = self.server_version = ""
        self.channels.clear()
        self.users.clear()
        self.files.clear()
        self.transfers.clear()
        self._text_parts.clear()
        self.accounts = []
        self.bans = []
        self.recording = False
        self.streaming = False

    @property
    def is_admin(self) -> bool:
        return self.my_user_type == UserType.USERTYPE_ADMIN

    def has_right(self, right: int) -> bool:
        return self.is_admin or bool(self.my_user_rights & right)

    def _command(self, cmd_id: int, description: str) -> bool:
        """Befehl merken, damit Erfolg/Fehler mit Beschreibung gemeldet werden."""
        cmd_id = int(cmd_id)
        if cmd_id < 0:
            self._on_event("command_error", message=f"{description}: nicht möglich")
            return False
        self._pending[cmd_id] = description
        return True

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
        self._tt.setSoundOutputVolume(self._volume(percent))

    def set_input_gain_percent(self, percent: float) -> None:
        """0–100 %, 50 % = SDK-Standardverstärkung."""
        gain = int(SoundLevel.SOUND_GAIN_DEFAULT * percent / 50.0)
        self._tt.setSoundInputGainLevel(max(SoundLevel.SOUND_GAIN_MIN,
                                            min(gain, SoundLevel.SOUND_GAIN_MAX)))

    def set_output_mute(self, mute: bool) -> None:
        self._tt.setSoundOutputMute(bool(mute))

    @staticmethod
    def _volume(percent: float) -> int:
        vol = int(SoundLevel.SOUND_VOLUME_DEFAULT * percent / 50.0)
        return max(SoundLevel.SOUND_VOLUME_MIN, min(vol, SoundLevel.SOUND_VOLUME_MAX))

    def set_user_volume_percent(self, user_id: int, percent: float) -> None:
        self._tt.setUserVolume(int(user_id), StreamType.STREAMTYPE_VOICE, self._volume(percent))

    def set_user_mute(self, user_id: int, mute: bool) -> None:
        self._tt.setUserMute(int(user_id), StreamType.STREAMTYPE_VOICE, bool(mute))

    # ------------------------------------------------------------------
    # Kanäle
    # ------------------------------------------------------------------

    @property
    def my_channel_id(self) -> int:
        return int(self._tt.getMyChannelID()) if self.logged_in else 0

    @property
    def root_channel_id(self) -> int:
        return int(self._tt.getRootChannelID()) if self.logged_in else 0

    def channel_path(self, channel_id: int) -> str:
        return _str(self._tt.getChannelPath(int(channel_id))) or "/"

    def channel_id_for_path(self, path: str) -> int:
        """Kanal-ID zu einem Pfad wie /Musik/Rock; 0 wenn es ihn nicht gibt."""
        path = (path or "").strip()
        if not path or path == "/":
            return self.root_channel_id
        if not path.startswith("/"):
            path = "/" + path
        if not path.endswith("/"):
            path += "/"
        return max(0, int(self._tt.getChannelIDFromPath(path)))

    def join_channel(self, channel_id: int, password: str = "") -> None:
        self._join_cmd = int(self._tt.doJoinChannelByID(int(channel_id), password or ""))

    def leave_channel(self) -> None:
        self._command(self._tt.doLeaveChannel(), "Kanal verlassen")

    def users_in_channel(self, channel_id: int) -> List[UserInfo]:
        users = [u for u in self.users.values() if u.channel_id == channel_id]
        return sorted(users, key=lambda u: u.display_name.lower())

    def create_channel(self, name: str, parent_id: int, topic: str = "",
                       password: str = "", permanent: bool = False) -> bool:
        """Kanal anlegen. Ohne Admin-Recht als temporärer Kanal, den man sofort betritt."""
        parent = Channel()
        self._tt.getChannel(int(parent_id), parent)
        ch = Channel()
        ch.nParentID = int(parent_id)
        ch.szName = name
        ch.szTopic = topic
        ch.szPassword = password
        ch.bPassword = bool(password)
        # Audio-Codec und Benutzerlimit vom übergeordneten Kanal übernehmen –
        # ohne Codec gibt es im Kanal keine Sprache, ohne Limit passt niemand hinein.
        ch.audiocodec = parent.audiocodec
        ch.audiocfg = parent.audiocfg
        ch.nMaxUsers = parent.nMaxUsers if parent.nMaxUsers > 0 else 1000
        if permanent and self.has_right(UserRight.USERRIGHT_MODIFY_CHANNELS):
            ch.uChannelType = ChannelType.CHANNEL_PERMANENT
            return self._command(self._tt.doMakeChannel(ch), f"Kanal {name} anlegen")
        ch.uChannelType = ChannelType.CHANNEL_DEFAULT
        return self._command(self._tt.doJoinChannel(ch), f"Kanal {name} anlegen")

    def remove_channel(self, channel_id: int) -> bool:
        name = self.channels.get(channel_id)
        return self._command(self._tt.doRemoveChannel(int(channel_id)),
                             f"Kanal {name.name if name else channel_id} löschen")

    def update_channel_topic(self, channel_id: int, topic: str) -> bool:
        ch = Channel()
        if not self._tt.getChannel(int(channel_id), ch):
            return False
        ch.szTopic = topic
        return self._command(self._tt.doUpdateChannel(ch), "Kanalthema ändern")

    # ------------------------------------------------------------------
    # Benutzer
    # ------------------------------------------------------------------

    def change_nickname(self, nickname: str) -> bool:
        return self._command(self._tt.doChangeNickname(nickname), "Nickname ändern")

    def change_status(self, mode: int, message: str) -> bool:
        return self._command(self._tt.doChangeStatus(int(mode), message or ""), "Status ändern")

    def kick_from_channel(self, user_id: int) -> bool:
        user = self.users.get(user_id)
        channel_id = user.channel_id if user else self.my_channel_id
        return self._command(self._tt.doKickUser(int(user_id), int(channel_id)),
                             "Aus dem Kanal werfen")

    def kick_from_server(self, user_id: int) -> bool:
        return self._command(self._tt.doKickUser(int(user_id), 0), "Vom Server werfen")

    def ban_user(self, user_id: int) -> bool:
        """Nach IP-Adresse vom Server bannen und hinauswerfen."""
        ok = self._command(self._tt.doBanUserEx(int(user_id), BanType.BANTYPE_IPADDR),
                           "Benutzer bannen")
        if ok:
            self.kick_from_server(user_id)
        return ok

    def move_user(self, user_id: int, channel_id: int) -> bool:
        return self._command(self._tt.doMoveUser(int(user_id), int(channel_id)),
                             "Benutzer verschieben")

    # ------------------------------------------------------------------
    # Nachrichten
    # ------------------------------------------------------------------

    def _send_text(self, msg_type: int, text: str, channel_id: int = 0, to_user: int = 0) -> bool:
        if not text:
            return False
        for i in range(0, len(text), _MAX_TEXT):
            msg = TextMessage()
            msg.nMsgType = msg_type
            msg.nChannelID = int(channel_id)
            msg.nToUserID = int(to_user)
            msg.szMessage = text[i:i + _MAX_TEXT]
            msg.bMore = i + _MAX_TEXT < len(text)
            if self._tt.doTextMessage(msg) < 0:
                return False
        return True

    def send_channel_message(self, text: str) -> bool:
        channel_id = self.my_channel_id
        if channel_id <= 0:
            return False
        return self._send_text(TextMsgType.MSGTYPE_CHANNEL, text, channel_id=channel_id)

    def send_private_message(self, user_id: int, text: str) -> bool:
        return self._send_text(TextMsgType.MSGTYPE_USER, text, to_user=user_id)

    def send_broadcast(self, text: str) -> bool:
        return self._send_text(TextMsgType.MSGTYPE_BROADCAST, text)

    # ------------------------------------------------------------------
    # Kanäle: Eigenschaften, Operator
    # ------------------------------------------------------------------

    def update_channel(self, channel_id: int, name: Optional[str] = None,
                       topic: Optional[str] = None, password: Optional[str] = None,
                       max_users: Optional[int] = None, hidden: Optional[bool] = None,
                       classroom: Optional[bool] = None, permanent: Optional[bool] = None) -> bool:
        ch = Channel()
        if not self._tt.getChannel(int(channel_id), ch):
            return False
        if name is not None:
            ch.szName = name
        if topic is not None:
            ch.szTopic = topic
        if password is not None:
            ch.szPassword = password
            ch.bPassword = bool(password)
        if max_users is not None:
            ch.nMaxUsers = int(max_users)
        flags = int(ch.uChannelType)
        for on, bit in ((hidden, ChannelType.CHANNEL_HIDDEN), (classroom, ChannelType.CHANNEL_CLASSROOM),
                        (permanent, ChannelType.CHANNEL_PERMANENT)):
            if on is True:
                flags |= bit
            elif on is False:
                flags &= ~bit
        ch.uChannelType = flags
        return self._command(self._tt.doUpdateChannel(ch), "Kanal ändern")

    def channel_details(self, channel_id: int):
        ch = Channel()
        return ch if self._tt.getChannel(int(channel_id), ch) else None

    def is_channel_operator(self, user_id: int, channel_id: int) -> bool:
        return bool(self._tt.isChannelOperator(int(user_id), int(channel_id)))

    def set_channel_operator(self, user_id: int, channel_id: int, op: bool,
                             op_password: str = "") -> bool:
        cmd = self._tt.doChannelOpEx(int(user_id), int(channel_id), op_password, bool(op))
        return self._command(cmd, "Kanaloperator " + ("setzen" if op else "entziehen"))

    # ------------------------------------------------------------------
    # Server-Verwaltung
    # ------------------------------------------------------------------

    def update_server(self, name: str, motd: str, max_users: int) -> bool:
        props = ServerProperties()
        if not self._tt.getServerProperties(props):
            return False
        props.szServerName = name
        props.szMOTDRaw = motd
        props.nMaxUsers = int(max_users)
        return self._command(self._tt.doUpdateServer(props), "Server ändern")

    def server_max_users(self) -> int:
        props = ServerProperties()
        return int(props.nMaxUsers) if self._tt.getServerProperties(props) else 0

    def query_server_stats(self) -> bool:
        return self._command(self._tt.doQueryServerStats(), "Serverstatistik")

    def save_server_config(self) -> bool:
        return self._command(self._tt.doSaveConfig(), "Serverkonfiguration speichern")

    def list_accounts(self) -> bool:
        self.accounts = []
        return self._command(self._tt.doListUserAccounts(0, 1000), "Benutzerkonten laden")

    def create_account(self, username: str, password: str, admin: bool = False,
                       note: str = "", init_channel: str = "", rights: Optional[int] = None) -> bool:
        acc = UserAccount()
        acc.szUsername = username
        acc.szPassword = password
        acc.szNote = note
        acc.szInitChannel = init_channel
        acc.uUserType = UserType.USERTYPE_ADMIN if admin else UserType.USERTYPE_DEFAULT
        if rights is None:
            rights = DEFAULT_ACCOUNT_RIGHTS(UserRight)
        acc.uUserRights = int(rights)
        return self._command(self._tt.doNewUserAccount(acc), f"Konto {username} anlegen")

    def delete_account(self, username: str) -> bool:
        return self._command(self._tt.doDeleteUserAccount(username), f"Konto {username} löschen")

    def list_bans(self) -> bool:
        self.bans = []
        return self._command(self._tt.doListBans(0, 1000), "Sperrliste laden")

    def unban(self, ban: BanInfo) -> bool:
        return self._command(self._tt.doUnBanUserEx(ban.raw), "Sperre aufheben")

    def ban_ip(self, ip: str) -> bool:
        return self._command(self._tt.doBanIPAddress(ip, 0), f"{ip} sperren")

    # ------------------------------------------------------------------
    # Audioverarbeitung, räumliches Hören, Abonnements
    # ------------------------------------------------------------------

    def set_effects(self, agc: bool, denoise: bool, echo_cancel: bool) -> bool:
        """Automatische Verstärkung, Rauschunterdrückung, Echounterdrückung (Android)."""
        eff = SoundDeviceEffects()
        eff.bEnableAGC = bool(agc)
        eff.bEnableDenoise = bool(denoise)
        eff.bEnableEchoCancellation = bool(echo_cancel)
        try:
            return bool(self._tt.setSoundDeviceEffects(eff))
        except Exception:
            return False

    def set_user_stereo(self, user_id: int, mode: str) -> None:
        """mode: 'both', 'left' oder 'right'."""
        left, right = mode in ("both", "left"), mode in ("both", "right")
        self._tt.setUserStereo(int(user_id), StreamType.STREAMTYPE_VOICE, left, right)
        self._tt.setUserStereo(int(user_id), StreamType.STREAMTYPE_MEDIAFILE_AUDIO, left, right)

    def enable_3d(self, enable: bool) -> bool:
        return bool(self._tt.enable3DSoundPositioning(bool(enable)))

    def set_user_position(self, user_id: int, x: float, y: float, z: float) -> None:
        self._tt.setUserPosition(int(user_id), StreamType.STREAMTYPE_VOICE, float(x), float(y), float(z))

    def set_subscription(self, user_id: int, mask: int, on: bool) -> bool:
        cmd = self._tt.doSubscribe(int(user_id), int(mask)) if on else \
            self._tt.doUnsubscribe(int(user_id), int(mask))
        return self._command(cmd, "Abonnement ändern")

    def user_subscriptions(self, user_id: int) -> int:
        user = self.users.get(int(user_id))
        return user.subscriptions if user else 0

    def tx_flags(self) -> int:
        return int(self._tt.getFlags())

    @property
    def transmitting(self) -> bool:
        return bool(self.tx_flags() & ClientFlagClass.CLIENT_TX_VOICE)

    def input_level(self) -> int:
        return int(self._tt.getSoundInputLevel())

    def client_stats(self) -> dict:
        st = ClientStatistics()
        if not self._tt.getClientStatistics(st):
            return {}
        return {"udp_ping": int(st.nUdpPingTimeMs), "tcp_ping": int(st.nTcpPingTimeMs),
                "voice_rx": int(st.nVoiceBytesRecv), "voice_tx": int(st.nVoiceBytesSent),
                "udp_rx": int(st.nUdpBytesRecv), "udp_tx": int(st.nUdpBytesSent)}

    def ping(self) -> None:
        self._tt.doPing()

    # ------------------------------------------------------------------
    # Aufnahme und Medien-Streaming
    # ------------------------------------------------------------------

    def start_recording(self, path: str) -> bool:
        ch = self.channel_details(self.my_channel_id)
        if ch is None:
            return False
        ok = bool(self._tt.startRecordingMuxedAudioFile(ch.audiocodec, path,
                                                        AudioFileFormat.AFF_WAVE_FORMAT))
        self.recording = ok
        return ok

    def stop_recording(self) -> None:
        self._tt.stopRecordingMuxedAudioFile()
        self.recording = False

    def stream_file(self, path: str) -> bool:
        codec = VideoCodec()
        ok = bool(self._tt.startStreamingMediaFileToChannel(path, codec))
        self.streaming = ok
        return ok

    def update_stream(self, paused: bool, offset_ms: int) -> bool:
        """Pause setzen oder zu einer Position springen (nur bei Dateien, nicht bei Radio)."""
        pb = MediaFilePlayback()
        pb.bPaused = bool(paused)
        pb.uOffsetMSec = max(0, int(offset_ms))
        try:
            ok = bool(self._tt.updateStreamingMediaFileToChannel(pb, VideoCodec()))
        except Exception:
            return False
        if ok:
            self.stream_paused = bool(paused)
        return ok

    def stop_stream(self) -> None:
        self._tt.stopStreamingMediaFileToChannel()
        self.streaming = False
        self.stream_paused = False

    # ------------------------------------------------------------------
    # Dateien
    # ------------------------------------------------------------------

    def files_in_channel(self, channel_id: int) -> List[FileInfo]:
        files = [f for f in self.files.values() if f.channel_id == channel_id]
        return sorted(files, key=lambda f: f.name.lower())

    def upload_file(self, local_path: str) -> bool:
        channel_id = self.my_channel_id
        if channel_id <= 0:
            return False
        tid = int(self._tt.doSendFile(channel_id, local_path))
        return tid > 0

    def download_file(self, file_id: int, local_path: str) -> int:
        f = self.files.get(file_id)
        if f is None:
            return -1
        return int(self._tt.doRecvFile(f.channel_id, f.id, local_path))

    def delete_file(self, file_id: int) -> bool:
        f = self.files.get(file_id)
        if f is None:
            return False
        return self._command(self._tt.doDeleteFile(f.channel_id, f.id), f"Datei {f.name} löschen")

    def cancel_transfer(self, transfer_id: int) -> None:
        self._tt.cancelFileTransfer(int(transfer_id))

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
                self._on_event("login_failed", message=text)
            elif m.nSource == self._join_cmd:
                self._on_event("join_failed", message=text)
            else:
                what = self._pending.pop(int(m.nSource), "Befehl")
                self._on_event("command_error", message=f"{what}: {text}")
        elif ev == CE.CLIENTEVENT_CMD_SUCCESS:
            if m.nSource == self._login_cmd and self.logged_in and not self.synced:
                # Antwort auf den Login kommt erst nach allen Kanälen und Benutzern.
                self.synced = True
                self._on_event("synced")
                return
            what = self._pending.pop(int(m.nSource), None)
            if what:
                self._on_event("command_ok", message=what)
        elif ev == CE.CLIENTEVENT_CMD_MYSELF_LOGGEDIN:
            self.logged_in = True
            self.my_user_id = int(m.nSource)
            account = m.useraccount
            if account is not None:
                self.my_user_type = int(account.uUserType)
                self.my_user_rights = int(account.uUserRights)
            self._read_server_properties()
            self.init_sound()
            self._on_event("logged_in")
        elif ev == CE.CLIENTEVENT_CMD_MYSELF_KICKED:
            # nSource = 0: vom Server geworfen, sonst nur aus dem Kanal.
            if int(m.nSource) == 0 or not self.logged_in:
                self.disconnect(notify=False)
                self._on_event("kicked")
            else:
                self._on_event("kicked_from_channel")
        elif ev == CE.CLIENTEVENT_CMD_SERVER_UPDATE:
            self._read_server_properties()
        elif ev in (CE.CLIENTEVENT_CMD_CHANNEL_NEW, CE.CLIENTEVENT_CMD_CHANNEL_UPDATE):
            c = m.channel
            self.channels[c.nChannelID] = ChannelInfo(
                c.nChannelID, c.nParentID, _str(c.szName), _str(c.szTopic),
                bool(c.bPassword), int(c.nMaxUsers), int(c.uChannelType))
            self._on_event("channels_changed")
        elif ev == CE.CLIENTEVENT_CMD_CHANNEL_REMOVE:
            self.channels.pop(m.channel.nChannelID, None)
            for fid in [f.id for f in self.files.values() if f.channel_id == m.channel.nChannelID]:
                self.files.pop(fid, None)
            self._on_event("channels_changed")
        elif ev in (CE.CLIENTEVENT_CMD_USER_LOGGEDIN, CE.CLIENTEVENT_CMD_USER_UPDATE,
                    CE.CLIENTEVENT_CMD_USER_JOINED, CE.CLIENTEVENT_CMD_USER_LEFT,
                    CE.CLIENTEVENT_USER_STATECHANGE):
            self._handle_user(ev, m.user)
        elif ev == CE.CLIENTEVENT_CMD_USER_LOGGEDOUT:
            user = self.users.pop(m.user.nUserID, None)
            if user and self.synced:
                self._on_event("user_logged_out", user=user)
            self._on_event("users_changed")
        elif ev == CE.CLIENTEVENT_CMD_USER_TEXTMSG:
            self._handle_text(m.textmessage)
        elif ev == CE.CLIENTEVENT_CMD_FILE_NEW:
            r = m.remotefile
            self.files[r.nFileID] = FileInfo(int(r.nFileID), int(r.nChannelID), _str(r.szFileName),
                                             int(r.nFileSize), _str(r.szUsername))
            self._on_event("files_changed")
        elif ev == CE.CLIENTEVENT_CMD_FILE_REMOVE:
            self.files.pop(m.remotefile.nFileID, None)
            self._on_event("files_changed")
        elif ev == CE.CLIENTEVENT_FILETRANSFER:
            self._handle_transfer(m.filetransfer)
        elif ev == CE.CLIENTEVENT_CMD_USERACCOUNT:
            a = m.useraccount
            self.accounts.append(AccountInfo(
                _str(a.szUsername), _str(a.szPassword), int(a.uUserType), int(a.uUserRights),
                _str(a.szNote), _str(a.szInitChannel), _str(a.szLastLoginTime)))
            self._on_event("accounts_changed")
        elif ev in (CE.CLIENTEVENT_CMD_USERACCOUNT_NEW, CE.CLIENTEVENT_CMD_USERACCOUNT_REMOVE):
            self._on_event("accounts_stale")
        elif ev == CE.CLIENTEVENT_CMD_BANNEDUSER:
            b = m.banneduser
            self.bans.append(BanInfo(_str(b.szIPAddress), _str(b.szUsername), _str(b.szNickname),
                                     _str(b.szChannelPath), _str(b.szOwner), _str(b.szBanTime),
                                     int(b.uBanTypes), b))
            self._on_event("bans_changed")
        elif ev == CE.CLIENTEVENT_CMD_SERVERSTATISTICS:
            st = m.serverstatistics
            self._on_event("server_stats", uptime=int(st.nUptimeMSec) // 1000,
                           total_rx=int(st.nTotalBytesRX), total_tx=int(st.nTotalBytesTX),
                           voice_rx=int(st.nVoiceBytesRX), voice_tx=int(st.nVoiceBytesTX),
                           files_rx=int(st.nMediaFileBytesRX), files_tx=int(st.nMediaFileBytesTX))
        elif ev == CE.CLIENTEVENT_STREAM_MEDIAFILE:
            status = int(m.mediafileinfo.nStatus)
            name = _str(m.mediafileinfo.szFileName)
            self.stream_elapsed = int(m.mediafileinfo.uElapsedMSec)
            self.stream_duration = int(m.mediafileinfo.uDurationMSec)
            if status == MediaFileStatus.MFS_PAUSED:
                self.stream_paused = True
            elif status in (MediaFileStatus.MFS_STARTED, MediaFileStatus.MFS_PLAYING):
                self.stream_paused = False
            if status in (MediaFileStatus.MFS_FINISHED, MediaFileStatus.MFS_ABORTED,
                          MediaFileStatus.MFS_ERROR, MediaFileStatus.MFS_CLOSED):
                self.streaming = False
                self.stream_paused = False
            self._on_event("stream_status", status=status, name=name,
                           duration=int(m.mediafileinfo.uDurationMSec),
                           elapsed=int(m.mediafileinfo.uElapsedMSec))

    def _read_server_properties(self) -> None:
        props = ServerProperties()
        if self._tt.getServerProperties(props):
            self.server_name = _str(props.szServerName)
            self.motd = _str(props.szMOTD)
            self.server_version = _str(props.szServerVersion)

    def _handle_user(self, ev, u) -> None:
        CE = ClientEvent
        old = self.users.get(u.nUserID)
        info = UserInfo(u.nUserID, _str(u.szNickname), _str(u.szUsername),
                        int(u.nChannelID), int(u.uUserState), int(u.nStatusMode),
                        _str(u.szStatusMsg), _str(u.szClientName), _str(u.szIPAddress),
                        int(u.uUserType), int(u.uLocalSubscriptions))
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
        if (ev == CE.CLIENTEVENT_CMD_USER_LOGGEDIN and self.synced and old is None
                and u.nUserID != self.my_user_id):
            self._on_event("user_logged_in", user=info)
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
        if kind == "other":
            return  # Custom-Nachrichten anderer Clients (z. B. Tipp-Hinweise) ignorieren
        self._on_event("text_message", kind=kind, sender=name, sender_id=int(t.nFromUserID),
                       text=text, own=int(t.nFromUserID) == self.my_user_id)

    def _handle_transfer(self, ft) -> None:
        info = TransferInfo(int(ft.nTransferID), int(ft.nChannelID), _str(ft.szRemoteFileName),
                            _str(ft.szLocalFilePath), int(ft.nFileSize), int(ft.nTransferred),
                            bool(ft.bInbound), int(ft.nStatus))
        if info.status == FileTransferStatus.FILETRANSFER_ACTIVE:
            self.transfers[info.id] = info
            self._on_event("transfer_progress", transfer=info)
        else:
            self.transfers.pop(info.id, None)
            if info.status == FileTransferStatus.FILETRANSFER_FINISHED:
                self._on_event("transfer_finished", transfer=info)
            elif info.status == FileTransferStatus.FILETRANSFER_ERROR:
                self._on_event("transfer_failed", transfer=info)
