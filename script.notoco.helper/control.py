# -*- coding: utf-8 -*-
import xbmcaddon
import xbmcgui
import xbmc
import json
import http.client
import threading
import time


headers = {
    'Content-Type': 'application/json',
}
HYPERION_HOST = '127.0.0.1'
HYPERION_PORT = 8090
HYPERION_TIMEOUT = 2
# Hyperion.NG of CoreELEC canary (Kodi feeds the picture) is its own add-on
HYPERION_ADDONS = ('service.hyperion.canary', 'service.hyperion.ng')

icon = xbmcaddon.Addon().getAddonInfo('icon')

_hyperion_conn = None
_hyperion_lock = threading.Lock()  # one connection at a time

def _hyperion_request(data, notify=True):
    with _hyperion_lock:
        return _hyperion_send(data, notify)

def _hyperion_send(data, notify):
    global _hyperion_conn
    body = json.dumps(data)
    response_body = None
    for attempt in (1, 2):
        try:
            if _hyperion_conn is None:
                _hyperion_conn = http.client.HTTPConnection(HYPERION_HOST, HYPERION_PORT, timeout=HYPERION_TIMEOUT)
            _hyperion_conn.request('POST', '/json-rpc', body=body, headers=headers)
            response_body = _hyperion_conn.getresponse().read()
            break
        except (OSError, http.client.HTTPException):
            try:
                _hyperion_conn.close()
            except Exception:
                pass
            _hyperion_conn = None
    if response_body is None:
        if notify:
            send_notification("Hyperion", "Brak połączenia z Hyperion")
        return None
    result = json.loads(response_body)
    if not result.get('success', True):
        send_notification("Hyperion", "Błąd Hyperion: " + str(result.get('error', '')))
        return None
    return result

def _get_bright():
    try:
        bright = int(get_setting('bright'))
    except ValueError:
        bright = 50
    return max(0, min(100, bright))

def ambilight_turn_off():
    data = {"command":"componentstate", "componentstate":{"component": "LEDDEVICE", "state": False }, "tan":1}
    if _hyperion_request(data) is not None:
        set_setting('state', 'false')

def ambilight_turn_on():
    data = {"command":"componentstate", "componentstate":{"component": "LEDDEVICE", "state": True }, "tan":1}
    if _hyperion_request(data) is not None:
        set_setting('state', 'true')

def ambilight_switch():
    if get_setting('state') == 'true':
        ambilight_turn_off()
        send_notification("Ambilight", "Wyłączono podświetlenie")
    else:
        ambilight_turn_on()
        send_notification("Ambilight", "Włączono podświetlenie")

def hyperion_ready():
    return _hyperion_request({"command":"sysinfo", "tan":1}, notify=False) is not None

def ambilight_restore():
    # Hyperion starts with the values of its database: the state and the brightness of the settings again
    if get_setting('state') == 'true':
        ambilight_turn_on()
    else:
        ambilight_turn_off()
    apply_bright(target_bright(), notify=True)
    ambilight_idle_black()

# CoreELEC canary feeds only the playback: without any input Hyperion lets the LEDs show the last scene / white
# for a moment at the next start - a permanent black below every input instead
IDLE_PRIORITY = 250

def ambilight_idle_black():
    data = {"command": "color", "color": [0, 0, 0], "priority": IDLE_PRIORITY, "origin": "notoco helper idle", "tan": 1}
    _hyperion_request(data, notify=False)

def _minutes(value, default):
    try:
        hours, minutes = value.split(':')
        return int(hours) * 60 + int(minutes)
    except ValueError:
        return default

def night_active():
    if get_setting('night') != 'true':
        return False
    start = _minutes(get_setting('night_start'), 23 * 60)
    end = _minutes(get_setting('night_end'), 7 * 60)
    now = time.localtime()
    minute = now.tm_hour * 60 + now.tm_min
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end

def _effective_bright(bright):
    # at night the brightness of the settings scaled down by the night percentage
    if not night_active():
        return bright
    try:
        night = int(get_setting('night_bright'))
    except ValueError:
        night = 50
    return round(bright * night / 100)

def target_bright():
    return _effective_bright(_get_bright())

def apply_bright(bright, notify=False):
    data = {"command":"adjustment", "adjustment":{"brightness": bright }, "tan":1}
    return _hyperion_request(data, notify) is not None

def _bright_text(bright):
    effective = _effective_bright(bright)
    return str(bright) + ("" if effective == bright else " (noc: %d)" % effective)

def _change_bright(bright, text):
    if apply_bright(_effective_bright(bright), notify=True):
        set_setting('bright', str(bright))
        send_notification("Ambilight", text + _bright_text(bright))

def ambilight_bright_up():
    _change_bright(min(_get_bright() + 10, 100), "Jasność: ")

def ambilight_bright_down():
    _change_bright(max(_get_bright() - 10, 0), "Jasność: ")

def ambilight_set_brightness(percentage):
    try:
        bright = int(percentage)
    except (ValueError, TypeError):
        send_notification("Ambilight", "Nieprawidłowy format wartości jasności.")
        return
    if not (0 <= bright <= 100):
        send_notification("Ambilight", "Nieprawidłowa wartość jasności. Zakres 0-100.")
        return
    _change_bright(bright, "Jasność ustawiona na: ")

def hyperion_addon():
    return next((addon for addon in HYPERION_ADDONS if xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % addon)),
                HYPERION_ADDONS[-1])

def cpu():
    send_notification("", "[B]CPU:[/B] $INFO[System.CPUUsage] [CR][B]Temperatura:[/B] $INFO[System.CPUTemperature]   [B]RAM:[/B] $INFO[System.memory(used.percent)] [B]Up:[/B] $INFO[System.Uptime]")

def send_notification(komponent, message):
    xbmcgui.Dialog().notification(komponent, message, icon=icon)

# a new Addon each time: an Addon object keeps the settings of its creation (the service lives as long as Kodi)
def get_setting(name):
    return xbmcaddon.Addon().getSetting(name)

def set_setting(name, value):
    xbmcaddon.Addon().setSetting(name, value)
