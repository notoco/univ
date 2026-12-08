# -*- coding: utf-8 -*-
import sys
import control


if __name__ == '__main__':
    arguments = [argument.lower() for argument in sys.argv[1:]]
    action = arguments[0] if arguments else None
    if action == "cpu":
        control.cpu()
