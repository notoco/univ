# -*- coding: utf-8 -*-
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


# a change between day and night: the LEDs go to the other brightness slowly, not in one step in a film
NIGHT_STEP = 2

monitor = AmbilightMonitor()
applied = None
night = None
ramping = False
while not monitor.abortRequested():
    if monitor.restore and control.hyperion_ready():
        monitor.restore = False
        control.ambilight_restore()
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
