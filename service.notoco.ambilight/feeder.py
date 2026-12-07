"""Kodi picture feed for Hyperion on CoreELEC canary.

Replaces the feeder of service.hyperion.canary: video only (no subtitles/OSD) by default, the
capture rate follows the video, a fade-in from the first picture and after a pause, black while
paused and a fade-out at the stop.
Needs the canary Kodi (RenderCapture of the Amlogic video layer) and its hyperiond; on a CoreELEC
nightly the Amlogic grabber of Hyperion.NG takes the picture instead (see hyperion.py).
"""

from __future__ import annotations

import select
import socket
import sys
import time

import xbmc
import xbmcaddon
import xbmcgui

CANARY_ID = 'service.hyperion.canary'
# the flatbuffers runtime and the hyperionnet schema come with the canary add-on
sys.path.insert(0, '/usr/share/kodi/addons/%s/resources/lib' % CANARY_ID)

try:
    import flatbuffers
    from hyperionnet import Image, RawImage, Register, Request
    from hyperionnet.Command import Command
    from hyperionnet.ImageType import ImageType
    from hyperionnet.Reply import Reply
    IMPORT_ERROR = ''
except ImportError as error:
    # a canary update moved them: the canary feeder takes over again
    IMPORT_ERROR = str(error)

ADDON_ID = 'service.notoco.ambilight'
HYPERIOND_ADDRESS = ('127.0.0.1', 19400)
ORIGIN = 'notoco ambilight'
# above the canary feeder (199), below the helper's pause black (50); the helper's idle black is 250
PRIORITY = 190
CAPTURE_WIDTH = 128
CAPTURE_HEIGHT = 72
MAX_RATE = 30.0
DEFAULT_RATE = 24.0
FRAME_TIMEOUT_MS = 200
# hyperiond drops a client that sends nothing for a second, and would keep its last image until then
IMAGE_TIMEOUT = 1.0
RECONNECT_INTERVAL = 1.0
FADE_IN_SECONDS = 4.0
# the fade waits for the playback time to move, so a still first frame stays dark
FADE_WAIT_SECONDS = 10.0
RESUME_FADE_SECONDS = 1.0
FADE_OUT_SECONDS = 1.0
BLACK = bytes(CAPTURE_WIDTH * CAPTURE_HEIGHT * 3)


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log('%s: %s' % (ADDON_ID, message), level)


def scaled(rgb: bytes | bytearray, factor: float) -> bytes | bytearray:
    return rgb.translate(bytes(round(value * factor) for value in range(256)))


def capture_rate() -> float:
    try:
        rate = float(xbmc.getInfoLabel('Player.Process(videofps)'))
    except ValueError:
        return DEFAULT_RATE
    if rate <= 0:
        return DEFAULT_RATE
    while rate > MAX_RATE:
        rate /= 2
    return rate


class Player(xbmc.Player):
    def __init__(self) -> None:
        super().__init__()
        self.from_menu = True  # a start from the menu fades in, a change of the TV channel does not
        self.fade_pending = False
        self.resume_fade = False
        self.av_started = False
        self.paused = False
        self.rate = DEFAULT_RATE

    def onPlayBackStarted(self) -> None:
        self.paused = False
        self.av_started = False
        if self.from_menu:
            self.fade_pending = True

    def onAVStarted(self) -> None:
        self.from_menu = False
        self.av_started = True
        self.rate = capture_rate()

    def onPlayBackPaused(self) -> None:
        self.paused = True

    def onPlayBackResumed(self) -> None:
        if self.paused:
            self.resume_fade = True
        self.paused = False

    def onPlayBackStopped(self) -> None:
        self.paused = False
        self.from_menu = True
        self.fade_pending = False
        self.resume_fade = False

    onPlayBackEnded = onPlayBackError = onPlayBackStopped


class Fade:
    """A brightness ramp 0..1; with a player it starts once the playback time moves."""

    def __init__(self, seconds: float, exponent: float, player: Player | None = None) -> None:
        self.seconds = seconds
        self.exponent = exponent
        self.player = player
        self.waiting_since = time.monotonic()
        self.started: float | None = None if player is not None else self.waiting_since
        self.start_time = 0.0
        if player is not None:
            try:
                self.start_time = player.getTime()
            except RuntimeError:
                pass

    def factor(self) -> float | None:
        """Brightness factor 0..1, or None when the fade is over."""
        now = time.monotonic()
        if self.started is None:
            try:
                moved = self.player is None or self.player.getTime() - self.start_time >= 0.2
            except RuntimeError:
                moved = False
            if not moved and now - self.waiting_since < FADE_WAIT_SECONDS:
                return 0.0
            self.started = now
        progress = (now - self.started) / self.seconds
        if progress >= 1:
            return None
        # slow at first: the eye sees the low ones most
        return progress ** self.exponent


class Feeder(xbmc.Monitor):
    def __init__(self) -> None:
        super().__init__()
        self.player = Player()
        self.fade: Fade | None = None
        self.overlays = False
        self.capture: xbmc.RenderCapture | None = None
        self.builder = flatbuffers.Builder(CAPTURE_WIDTH * CAPTURE_HEIGHT * 4)
        self.sock: socket.socket | None = None
        self.received = bytearray()
        self.registered = False
        self.error: bytes | None = None
        self.fed_at = 0.0
        self.connect_at = 0.0
        self.last_rgb: bytes | bytearray | None = None
        self.fade_out_started: float | None = None
        self.onSettingsChanged()

    def onSettingsChanged(self) -> None:
        overlays = xbmcaddon.Addon().getSettingBool('overlays')
        if overlays != self.overlays:
            self.overlays = overlays
            self.capture = None

    def feeding(self) -> bool:
        return self.player.isPlayingVideo() and not xbmc.getCondVisibility('System.ScreenSaverActive')

    def grab(self) -> bytearray | None:
        capture = self.capture
        if capture is None:
            capture = self.capture = xbmc.RenderCapture()
        capture.capture(CAPTURE_WIDTH, CAPTURE_HEIGHT, composite=self.overlays)
        image = capture.getImage(FRAME_TIMEOUT_MS)
        if capture.getWidth() != CAPTURE_WIDTH or capture.getHeight() != CAPTURE_HEIGHT \
                or len(image) != CAPTURE_WIDTH * CAPTURE_HEIGHT * 4:
            return None
        rgb = bytearray(CAPTURE_WIDTH * CAPTURE_HEIGHT * 3)
        rgb[0::3] = image[2::4]
        rgb[1::3] = image[1::4]
        rgb[2::3] = image[0::4]
        return rgb

    def connect(self) -> bool:
        if self.sock is not None:
            return True
        if time.monotonic() < self.connect_at:
            return False
        try:
            self.sock = socket.create_connection(HYPERIOND_ADDRESS, timeout=1)
        except OSError:
            self.connect_at = time.monotonic() + RECONNECT_INTERVAL
            return False
        self.registered = False
        self.error = None
        self.fed_at = time.monotonic()
        return True

    def disconnect(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        self.received.clear()

    def lost(self) -> None:
        self.disconnect()
        self.connect_at = time.monotonic() + RECONNECT_INTERVAL

    def receive(self, sock: socket.socket) -> bool:
        # every request gets a reply, and hyperiond also sends one unasked when our priority left
        while select.select([sock], [], [], 0)[0]:
            data = sock.recv(4096)
            if not data:
                return False
            self.received += data
        while len(self.received) >= 4:
            size = int.from_bytes(self.received[:4], 'big')
            if len(self.received) < size + 4:
                break
            try:
                reply = Reply.GetRootAs(bytes(self.received[4:size + 4]))
                error = reply.Error()
                registered = reply.Registered()
            except Exception:
                log('invalid reply from hyperiond', xbmc.LOGWARNING)
                return False
            del self.received[:size + 4]
            if error is not None and error != self.error:
                log('hyperiond refused a request: %s' % error.decode(errors='replace'), xbmc.LOGWARNING)
                self.error = error
            if error is not None or registered == -1:
                self.registered = False
        return True

    def send(self, command_type: int, command: int) -> bool:
        sock = self.sock
        if sock is None:
            return False
        builder = self.builder
        Request.Start(builder)
        Request.AddCommandType(builder, command_type)
        Request.AddCommand(builder, command)
        builder.Finish(Request.End(builder))
        data = builder.Output()
        try:
            sock.sendall(len(data).to_bytes(4, 'big') + data)
            if self.receive(sock):
                return True
        except OSError:
            pass
        self.lost()
        return False

    def register(self) -> bool:
        builder = self.builder
        builder.Clear()
        origin = builder.CreateString(ORIGIN)
        Register.Start(builder)
        Register.AddOrigin(builder, origin)
        Register.AddPriority(builder, PRIORITY)
        self.registered = True
        return self.send(Command.Register, Register.End(builder))

    def image(self, rgb: bytes | bytearray) -> bool:
        builder = self.builder
        builder.Clear()
        data = builder.CreateByteVector(rgb)
        RawImage.Start(builder)
        RawImage.AddData(builder, data)
        RawImage.AddWidth(builder, CAPTURE_WIDTH)
        RawImage.AddHeight(builder, CAPTURE_HEIGHT)
        raw = RawImage.End(builder)
        Image.Start(builder)
        Image.AddDataType(builder, ImageType.RawImage)
        Image.AddData(builder, raw)
        # endless, hyperiond clears our priority when the connection closes
        Image.AddDuration(builder, -1)
        return self.send(Command.Image, Image.End(builder))

    def picture(self) -> bytes | bytearray | None:
        player = self.player
        if player.fade_pending:
            # dark until the picture is there, then the fade waits for the playback time to move
            if not player.av_started:
                return BLACK
            player.fade_pending = False
            self.fade = Fade(FADE_IN_SECONDS, 3, player)
        if player.paused:
            self.last_rgb = None
            return BLACK
        if player.resume_fade:
            player.resume_fade = False
            if self.fade is None:
                self.fade = Fade(RESUME_FADE_SECONDS, 2)
        rgb = self.grab()
        if rgb is not None and self.fade is not None:
            factor = self.fade.factor()
            if factor is None:
                self.fade = None
            else:
                rgb = scaled(rgb, factor)
        if rgb is not None:
            self.last_rgb = rgb
        return rgb

    def feed_once(self) -> None:
        rgb = self.picture()
        now = time.monotonic()
        if rgb is None:
            if now - self.fed_at >= IMAGE_TIMEOUT:
                self.lost()
            return
        if not self.registered:
            self.register()
        if self.image(rgb):
            self.fed_at = now

    def fading_out(self) -> bool:
        """After the playback: the last picture fades to black, then hyperiond drops our priority."""
        last_rgb = self.last_rgb
        if last_rgb is None or self.sock is None:
            return False
        now = time.monotonic()
        if self.fade_out_started is None:
            self.fade_out_started = now
        progress = (now - self.fade_out_started) / FADE_OUT_SECONDS
        if progress < 1 and self.image(scaled(last_rgb, (1 - progress) ** 2)):
            return True
        self.last_rgb = None
        return False

    def run(self) -> None:
        while not self.abortRequested():
            started = time.monotonic()
            if not self.feeding():
                self.capture = None
                self.fade = None
                if not self.fading_out():
                    self.fade_out_started = None
                    self.disconnect()
            elif self.connect():
                self.fade_out_started = None
                self.feed_once()
            else:
                self.capture = None
            interval = 1.0 / self.player.rate
            # a timeout of 0 waits forever
            if self.waitForAbort(max(0.001, interval - (time.monotonic() - started))):
                break
        self.disconnect()


def set_canary_feed(value: int) -> None:
    try:
        canary = xbmcaddon.Addon(CANARY_ID)
        if canary.getSettingInt('KODI_FEED') != value:
            canary.setSettingInt('KODI_FEED', value)
    except RuntimeError as error:
        log('cannot set the canary feed: %s' % error, xbmc.LOGWARNING)



def canary() -> bool:
    """CoreELEC canary: Kodi can capture the video, so this feeder (or, as a fallback, the canary one) runs."""
    return xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % CANARY_ID)


def run() -> None:
    if IMPORT_ERROR:
        log('the canary feed libraries are missing (%s), the canary feeder stays on' % IMPORT_ERROR,
            xbmc.LOGERROR)
        set_canary_feed(1)
        xbmcgui.Dialog().notification('notoco ambilight', 'Brak bibliotek canary - podświetlenie z feedera canary',
                                      xbmcgui.NOTIFICATION_WARNING)
        return
    # one feeder at a time: the canary one goes back to playback-only when this add-on is disabled
    set_canary_feed(0)
    try:
        Feeder().run()
    finally:
        if not xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % ADDON_ID):
            set_canary_feed(1)
