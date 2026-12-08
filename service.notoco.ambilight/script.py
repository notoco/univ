"""RunScript(service.notoco.ambilight,<action>[,<brightness>]) for buttons and skin shortcuts."""

from __future__ import annotations

import sys

import hyperion


def main(arguments: list[str]) -> None:
    action = arguments[1].lower() if len(arguments) > 1 else ''
    if action == 'amb_on':
        hyperion.turn_on()
    elif action == 'amb_off':
        hyperion.turn_off()
    elif action == 'amb_switch':
        hyperion.switch()
    elif action == 'amb_up':
        hyperion.bright_up()
    elif action == 'amb_down':
        hyperion.bright_down()
    elif action == 'amb_set_brightness':
        if len(arguments) > 2:
            hyperion.set_brightness(arguments[2])
        else:
            hyperion.notify('Ambilight', hyperion.text(32111))
    elif action == 'hypereset':
        hyperion.restart()
    elif action == 'test':
        hyperion.test_connection()
    else:
        hyperion.log('unknown action %r' % action)


if __name__ == '__main__':
    main(sys.argv)
