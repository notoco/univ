"""notoco ambilight: everything about the Hyperion LEDs of the box.

CoreELEC canary: feeder.py sends the picture of Kodi itself (fades, pause in the picture).
CoreELEC nightly: the Amlogic grabber of Hyperion.NG, switched on only for a video, with the HDR
correction, a brightness fade-in and a black pause done over the JSON API (hyperion.py).
Always: the idle black in the menus, the state and the brightness (night one too) after a restart of
Hyperion, the buttons (NotifyAll amb_up / amb_down / amb_switch).
"""

from __future__ import annotations

import threading

import xbmc

import feeder
import hyperion

# a change between day and night: the LEDs go to the other brightness slowly, not in one step in a film
NIGHT_STEP = 2


class Monitor(xbmc.Monitor):
    def __init__(self) -> None:
        super().__init__()
        self.restore = True  # Hyperion has the values of its database (Kodi started, Hyperion restarted)

    def onSettingsChanged(self) -> None:
        hyperion.reload_settings()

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
    """Without the own feeder: the Amlogic grabber only while a video plays."""

    def __init__(self, monitor: Monitor, grabber_mode: bool) -> None:
        super().__init__()
        self.monitor = monitor
        self.grabber_mode = grabber_mode
        self.hdr: bool | None = None  # unknown: Hyperion keeps its adjustment over a restart of Kodi
        self.from_menu = True  # a start from the menu brightens the LEDs, a change of the TV channel does not

    def set_hdr(self, enabled: bool) -> None:
        if enabled != self.hdr and hyperion.hdr(enabled):
            self.hdr = enabled

    def playing_started(self) -> None:
        self.set_hdr(bool(xbmc.getInfoLabel('VideoPlayer.HdrType')))
        hyperion.grabber(True)

    def onPlayBackStarted(self) -> None:
        if self.grabber_mode and self.from_menu:
            hyperion.fade_start()

    def onAVStarted(self) -> None:
        if not self.grabber_mode:
            return
        self.playing_started()
        if self.from_menu:
            self.from_menu = False
            threading.Thread(target=hyperion.fade_in, args=(self.monitor, self), daemon=True).start()

    def onPlayBackPaused(self) -> None:
        if self.grabber_mode:
            hyperion.pause_black(True)

    def onPlayBackResumed(self) -> None:
        if self.grabber_mode:
            hyperion.pause_black(False)

    def onPlayBackStopped(self) -> None:
        self.from_menu = True
        if self.grabber_mode:
            hyperion.pause_black(False)
            hyperion.grabber(False)
            self.set_hdr(False)

    onPlayBackEnded = onPlayBackError = onPlayBackStopped


def main() -> None:
    hyperion.migrate_settings()
    grabber_mode = not feeder.canary()
    if not grabber_mode:
        threading.Thread(target=feeder.run, daemon=True).start()
    hyperion.log('mode: %s' % ('Amlogic grabber' if grabber_mode else 'Kodi feed (canary)'))
    monitor = Monitor()
    player = GrabberPlayer(monitor, grabber_mode)
    applied: int | None = None
    night: bool | None = None
    ramping = False
    while not monitor.abortRequested():
        if monitor.restore and hyperion.ready():
            monitor.restore = False
            hyperion.restore()
            if grabber_mode:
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
            if not ramping:
                applied = target  # a change of the settings or the buttons, they set it themselves
            elif applied != target:
                step = max(-NIGHT_STEP, min(NIGHT_STEP, target - applied))
                if hyperion.apply_bright(applied + step):
                    applied += step
            else:
                ramping = False
        if monitor.waitForAbort(2):
            break


if __name__ == '__main__':
    main()
