# -*- coding: utf-8 -*-
import sys
import xbmc
import control

# the ambilight (Hyperion) moved to service.notoco.ambilight in 4.0.0: the old actions go there
AMBILIGHT_ACTIONS = ('amb_on', 'amb_off', 'amb_set_brightness', 'amb_switch', 'amb_up', 'amb_down', 'hypereset')


if __name__ == '__main__':
    arguments = [argument.lower() for argument in sys.argv[1:]]
    action = arguments[0] if arguments else None
    if action == "cpu":
        control.cpu()
    elif action in AMBILIGHT_ACTIONS:
        xbmc.executebuiltin('RunScript(service.notoco.ambilight,%s)' % ','.join(arguments))
