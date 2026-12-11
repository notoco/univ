"""notoco ambilight: everything about the Hyperion LEDs of the box.

The Amlogic grabber of Hyperion.NG (CoreELEC nightly), switched on only for a video, with the HDR
correction, a brightness fade-in and a black pause done over the JSON API (hyperion.py).
Always: the idle black in the menus, the state and the brightness (night one too) after a restart of
Hyperion or a change of the settings, the buttons (NotifyAll amb_up / amb_down / amb_switch).
"""

from __future__ import annotations

import math
import threading
import time

import xbmc

import hyperion

LOOP_SECONDS = 2
# a restart of Hyperion from elsewhere (its web page, an update, a crash) is not told: seen by its brightness, the one
# of its database again; not checked during a fade-in (its own brightness on the way)
CHECK_SECONDS = 10


class Monitor(xbmc.Monitor):
    def __init__(self) -> None:
        super().__init__()
        self.restore = True  # Hyperion has the values of its database (Kodi started, Hyperion restarted)
        self.settings_changed = False

    def onSettingsChanged(self) -> None:
        hyperion.reload_settings()
        self.settings_changed = True

    def onNotification(self, sender: str, method: str, data: str) -> None:
        if sender != hyperion.ADDON_ID:
            return
        action = method.split('.', 1)[-1]
        if action == 'amb_up':
            hyperion.bright_up()
        elif action == 'amb_down':
            hyperion.bright_down()
        elif action == 'amb_switch':
            hyperion.switch()
        elif action == 'amb_restore':
            self.restore = True


class GrabberPlayer(xbmc.Player):
    """The Amlogic grabber only while a video plays."""

    def __init__(self, monitor: Monitor) -> None:
        super().__init__()
        self.monitor = monitor
        self.hdr: bool | None = None  # unknown: Hyperion keeps its adjustment over a restart of Kodi
        self.from_menu = True  # a start from the menu brightens the LEDs, a change of the TV channel does not
        self.fade: threading.Thread | None = None
        self.fade_waits = False  # the LEDs at 0 from the start of a play to its picture (the fade thread not yet)

    def fading(self) -> bool:
        return self.fade_waits or (self.fade is not None and self.fade.is_alive())

    def set_hdr(self, enabled: bool) -> None:
        if enabled != self.hdr and hyperion.hdr(enabled):
            self.hdr = enabled

    def playing_started(self) -> None:
        self.set_hdr(bool(xbmc.getInfoLabel('VideoPlayer.HdrType')))
        hyperion.grabber(True)

    def onPlayBackStarted(self) -> None:
        if self.from_menu:
            self.fade_waits = True
            hyperion.fade_start()

    def onAVStarted(self) -> None:
        self.playing_started()
        if self.from_menu:
            self.from_menu = False
            self.fade = threading.Thread(target=hyperion.fade_in, args=(self.monitor, self), daemon=True)
            self.fade.start()
            self.fade_waits = False

    def onPlayBackPaused(self) -> None:
        hyperion.pause_black(True)

    def onPlayBackResumed(self) -> None:
        hyperion.pause_black(False)

    def onPlayBackStopped(self) -> None:
        self.from_menu = True
        self.fade_waits = False
        hyperion.pause_black(False)
        hyperion.grabber(False)
        self.set_hdr(False)

    onPlayBackEnded = onPlayBackError = onPlayBackStopped


def night_step(applied: int, target: int) -> int:
    # a change between day and night: the LEDs go to the other brightness slowly, not in one step in a film
    seconds = hyperion.number('night_seconds', 60, 0, 600)
    if not seconds:
        return abs(target - applied) or 1
    return max(1, math.ceil(abs(target - applied) * LOOP_SECONDS / seconds))


def main() -> None:
    hyperion.log('started, Hyperion at %s:%d' % hyperion.server())
    monitor = Monitor()
    player = GrabberPlayer(monitor)
    applied: int | None = None
    night: bool | None = None
    ramping = False
    step = 1
    next_check = time.monotonic() + CHECK_SECONDS
    while not monitor.abortRequested():
        if monitor.settings_changed and not monitor.restore:
            monitor.settings_changed = False
            hyperion.restore()  # the state, the brightness and the idle black of the new settings
            applied = hyperion.target_bright()
            night = hyperion.night_active()
            ramping = False
            if player.hdr:
                player.hdr = None
                player.set_hdr(True)  # the new HDR values, or the calibration when the correction is off
        if monitor.restore and hyperion.ready():
            monitor.restore = False
            hyperion.restore()
            player.hdr = None
            if player.isPlayingVideo():
                player.playing_started()
            else:
                hyperion.grabber(False)
            applied = hyperion.target_bright()
            night = hyperion.night_active()
            ramping = False
        elif applied is not None:
            target = hyperion.target_bright()
            now_night = hyperion.night_active()
            if now_night != night:
                night = now_night
                ramping = True
                step = night_step(applied, target)
            if not ramping:
                applied = target  # a change of the settings or the buttons, they set it themselves
            elif applied != target:
                change = max(-step, min(step, target - applied))
                if hyperion.apply_bright(applied + change):
                    applied += change
            else:
                ramping = False
            if time.monotonic() >= next_check and not player.fading():
                next_check = time.monotonic() + CHECK_SECONDS
                server_bright = hyperion.server_bright()
                if server_bright != applied:  # None: no answer, the state set again when it answers
                    hyperion.log('Hyperion restarted or not reachable (brightness %s, set %d): state set again'
                                 % (server_bright, applied))
                    monitor.restore = True
        if monitor.waitForAbort(LOOP_SECONDS):
            break


if __name__ == '__main__':
    main()
