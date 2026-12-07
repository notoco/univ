# -*- coding: utf-8 -*-
import threading
import xbmc
import control


class AmbilightMonitor(xbmc.Monitor):
    restore = True  # Hyperion has the values of its database (Kodi started, Hyperion restarted)

    def onNotification(self, sender, method, data):
        if sender != 'script.notoco.helper':
            return
        action = method.split('.', 1)[-1]
        if action == 'amb_up':
            control.ambilight_bright_up()
        elif action == 'amb_down':
            control.ambilight_bright_down()
        elif action == 'amb_switch':
            control.ambilight_switch()
        elif action == 'amb_restore':
            self.restore = True


class AmbilightPlayer(xbmc.Player):
    hdr = None  # unknown: Hyperion keeps its adjustment over a restart of Kodi
    from_menu = True  # a start from the menu brightens the LEDs, a change of the TV channel does not

    def set_hdr(self, hdr):
        if hdr != self.hdr and control.ambilight_hdr(hdr):
            self.hdr = hdr

    def onPlayBackStarted(self):
        if self.from_menu and not control.own_feeder():
            control.ambilight_fade_start()

    def onAVStarted(self):
        if control.own_feeder():
            return
        self.set_hdr(bool(xbmc.getInfoLabel('VideoPlayer.HdrType')))
        control.ambilight_grabber(True)
        if self.from_menu:
            self.from_menu = False
            threading.Thread(target=control.ambilight_fade_in, args=(monitor, self), daemon=True).start()

    def onPlayBackPaused(self):
        if not control.own_feeder():
            control.ambilight_pause(True)

    def onPlayBackResumed(self):
        control.ambilight_pause(False)

    def onPlayBackStopped(self):
        self.from_menu = True
        control.ambilight_pause(False)
        if not control.own_feeder():
            control.ambilight_grabber(False)
            self.set_hdr(False)

    onPlayBackEnded = onPlayBackError = onPlayBackStopped


# a change between day and night: the LEDs go to the other brightness slowly, not in one step in a film
NIGHT_STEP = 2

monitor = AmbilightMonitor()
player = AmbilightPlayer()
applied = None
night = None
ramping = False
while not monitor.abortRequested():
    if monitor.restore and control.hyperion_ready():
        monitor.restore = False
        control.ambilight_restore()
        player.hdr = None
        if not control.own_feeder():
            playing = player.isPlayingVideo()
            control.ambilight_grabber(playing)
            if playing:
                player.set_hdr(bool(xbmc.getInfoLabel('VideoPlayer.HdrType')))
        applied = control.target_bright()
        night = control.night_active()
        ramping = False
    elif applied is not None:
        target = control.target_bright()
        now_night = control.night_active()
        if now_night != night:
            night = now_night
            ramping = True
        if not ramping:
            applied = target  # a change of the settings or the buttons, they set it themselves
        elif applied != target:
            step = max(-NIGHT_STEP, min(NIGHT_STEP, target - applied))
            if control.apply_bright(applied + step):
                applied += step
        else:
            ramping = False
    if monitor.waitForAbort(2):
        break
