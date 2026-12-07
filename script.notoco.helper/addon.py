# -*- coding: utf-8 -*-
import sys
import time
import xbmc
import xbmcgui
import control

# the ambilight (Hyperion) moved to service.notoco.ambilight in 4.0.0: the old actions go there
AMBILIGHT_ACTIONS = ('amb_on', 'amb_off', 'amb_set_brightness', 'amb_switch', 'amb_up', 'amb_down', 'hypereset')
# the play / pause keys of the remote (CEC): the TV repeats a held key every 0.40 s, so a press longer than that
# arrives twice and pauses + resumes at once; the double tap filter of CEC is off (it ate fast presses of the arrows)
PLAYER_ACTIONS = {'pause': 'Pause', 'playpause': 'PlayPause'}
PLAYER_REPEAT_SECONDS = 0.45
PLAYER_TIME_PROPERTY = 'notoco.helper.player_key_time'


def player_key(action):
    window = xbmcgui.Window(10000)
    now = time.monotonic()
    try:
        last = float(window.getProperty(PLAYER_TIME_PROPERTY))
    except ValueError:
        last = 0.0
    window.setProperty(PLAYER_TIME_PROPERTY, str(now))  # a held key keeps being ignored
    if not 0 <= now - last < PLAYER_REPEAT_SECONDS:
        xbmc.executebuiltin('Action(%s)' % PLAYER_ACTIONS[action])


if __name__ == '__main__':
    arguments = [argument.lower() for argument in sys.argv[1:]]
    action = arguments[0] if arguments else None
    if action == "cpu":
        control.cpu()
    elif action in PLAYER_ACTIONS:
        player_key(action)
    elif action in AMBILIGHT_ACTIONS:
        xbmc.executebuiltin('RunScript(service.notoco.ambilight,%s)' % ','.join(arguments))
