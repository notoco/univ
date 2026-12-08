# -*- coding: utf-8 -*-
"""The play / pause keys of the remote: NotifyAll(script.notoco.helper,pause|playpause) from the keymap.

CEC: the TV repeats a held key every 0.40 s, so a press longer than that arrives twice and pauses + resumes
at once. The double tap filter of CEC is off (it ate fast presses of the arrows): here a repeat within
0.45 s is ignored, for these keys only. A service, not RunScript: no Python start at each press.
"""
import time

import xbmc

ADDON_ID = 'script.notoco.helper'
PLAYER_ACTIONS = {'pause': 'Pause', 'playpause': 'PlayPause'}
PLAYER_REPEAT_SECONDS = 0.45


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.last_press = 0.0

    def onNotification(self, sender, method, data):
        if sender != ADDON_ID:
            return
        action = method.split('.', 1)[-1]
        if action not in PLAYER_ACTIONS:
            return
        now = time.monotonic()
        repeat = now - self.last_press < PLAYER_REPEAT_SECONDS
        self.last_press = now  # a held key keeps being ignored
        if not repeat:
            xbmc.executebuiltin('Action(%s)' % PLAYER_ACTIONS[action])


if __name__ == '__main__':
    xbmc.log('%s: play / pause keys service started' % ADDON_ID, xbmc.LOGINFO)
    Monitor().waitForAbort()
