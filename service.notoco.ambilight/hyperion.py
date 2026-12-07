"""Hyperion.NG control over its JSON API: state, brightness (with the night one), HDR, grabber, blacks."""

from __future__ import annotations

import http.client
import json
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'service.notoco.ambilight'
HELPER_ID = 'script.notoco.helper'
HYPERION_HOST = '127.0.0.1'
HYPERION_PORT = 8090
HYPERION_TIMEOUT = 2
# Hyperion.NG of CoreELEC canary (Kodi feeds the picture) is its own add-on
HYPERION_ADDONS = ('service.hyperion.canary', 'service.hyperion.ng')
HYPERION_DB = '/storage/.kodi/userdata/addon_data/%s/db/hyperion.db'
# the Amlogic grabber (no Kodi feed) takes an HDR picture before the HDR -> SDR conversion of the box (pale and dark)
HDR_ADJUSTMENT = {'gammaRed': 3.5, 'gammaGreen': 3.5, 'gammaBlue': 3.5, 'saturationGain': 1.6, 'brightnessGain': 2.0}
# the saved calibration, if it can not be read from the database of Hyperion
SDR_ADJUSTMENT = {'gammaRed': 1.75, 'gammaGreen': 1.75, 'gammaBlue': 1.75, 'saturationGain': 1.15, 'brightnessGain': 1.0}
# without any input Hyperion lets the LEDs show the last scene / white for a moment at the next start:
# a permanent black below every input instead
IDLE_PRIORITY = 250
# a paused video: black above the grabber (smoothing of Hyperion makes it a short fade)
PAUSE_PRIORITY = 50
FADE_IN_SECONDS = 4.0
FADE_IN_STEPS = 40
FADE_IN_WAIT_SECONDS = 10.0
# the settings that lived in script.notoco.helper up to 3.9.0
MIGRATED_SETTINGS = ('state', 'bright', 'night', 'night_start', 'night_end', 'night_bright')
# Hyperion refuses an origin longer than 20 characters
IDLE_ORIGIN = 'notoco idle'
PAUSE_ORIGIN = 'notoco pause'
# the service reads the settings every 2 s: from memory, read again after a change (onSettingsChanged) or this long
SETTINGS_MAX_AGE = 60.0

_connection: http.client.HTTPConnection | None = None
_lock = threading.Lock()  # one connection at a time (service, fade thread)
_settings: dict[str, str] = {}
_settings_time = 0.0


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log('%s: %s' % (ADDON_ID, message), level)


def notify(title: str, message: str) -> None:
    xbmcgui.Dialog().notification(title, message, xbmcaddon.Addon(ADDON_ID).getAddonInfo('icon'))


# a new Addon at each reading: an Addon object keeps the settings of its creation (the service lives as long as Kodi)
def get_setting(name: str) -> str:
    global _settings_time
    now = time.monotonic()
    if now - _settings_time > SETTINGS_MAX_AGE:
        _settings.clear()
        _settings_time = now
    if name not in _settings:
        _settings[name] = xbmcaddon.Addon(ADDON_ID).getSetting(name)
    return _settings[name]


def set_setting(name: str, value: str) -> None:
    xbmcaddon.Addon(ADDON_ID).setSetting(name, value)
    _settings[name] = value


def reload_settings() -> None:
    _settings.clear()


def migrate_settings() -> None:
    if get_setting('migrated') == 'true':
        return
    # the file itself: the helper 4.0.0 has no definitions of these settings any more
    import xml.etree.ElementTree as ElementTree
    path = xbmcvfs.translatePath('special://profile/addon_data/%s/settings.xml' % HELPER_ID)
    try:
        values = {setting.get('id'): setting.text or '' for setting in ElementTree.parse(path).getroot()}
    except (OSError, ElementTree.ParseError):
        values = {}  # no helper: the defaults
    for name in MIGRATED_SETTINGS:
        if values.get(name):
            set_setting(name, values[name])
    if values:
        log('settings taken over from %s' % HELPER_ID)
    set_setting('migrated', 'true')


def request(data: dict, show_error: bool = True) -> dict | None:
    with _lock:
        return _send(data, show_error)


def _send(data: dict, show_error: bool) -> dict | None:
    global _connection
    body = json.dumps(data)
    response_body = None
    for _attempt in (1, 2):
        try:
            if _connection is None:
                _connection = http.client.HTTPConnection(HYPERION_HOST, HYPERION_PORT, timeout=HYPERION_TIMEOUT)
            _connection.request('POST', '/json-rpc', body=body, headers={'Content-Type': 'application/json'})
            response_body = _connection.getresponse().read()
            break
        except (OSError, http.client.HTTPException):
            if _connection is not None:
                _connection.close()
            _connection = None
    if response_body is None:
        if show_error:
            notify('Hyperion', 'Brak połączenia z Hyperion')
        return None
    try:
        result = json.loads(response_body)
    except ValueError:
        result = {'success': False, 'error': 'invalid answer'}
    if not result.get('success', True):
        log('Hyperion error: %s %s' % (result.get('error', ''), result.get('errorData', '')), xbmc.LOGWARNING)
        if show_error:
            notify('Hyperion', 'Błąd Hyperion: ' + str(result.get('error', '')))
        return None
    return result


def hyperion_addon() -> str:
    return next((addon for addon in HYPERION_ADDONS if xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % addon)),
                HYPERION_ADDONS[-1])


def ready() -> bool:
    return request({'command': 'sysinfo', 'tan': 1}, show_error=False) is not None


# state

def turn_off() -> None:
    data = {'command': 'componentstate', 'componentstate': {'component': 'LEDDEVICE', 'state': False}, 'tan': 1}
    if request(data) is not None:
        set_setting('state', 'false')


def turn_on() -> None:
    data = {'command': 'componentstate', 'componentstate': {'component': 'LEDDEVICE', 'state': True}, 'tan': 1}
    if request(data) is not None:
        set_setting('state', 'true')


def switch() -> None:
    if get_setting('state') == 'true':
        turn_off()
        notify('Ambilight', 'Wyłączono podświetlenie')
    else:
        turn_on()
        notify('Ambilight', 'Włączono podświetlenie')


def idle_black() -> None:
    data = {'command': 'color', 'color': [0, 0, 0], 'priority': IDLE_PRIORITY, 'origin': IDLE_ORIGIN,
            'tan': 1}
    request(data, show_error=False)


def restore() -> None:
    # Hyperion starts with the values of its database: the state and the brightness of the settings again
    if get_setting('state') == 'true':
        turn_on()
    else:
        turn_off()
    apply_bright(target_bright(), show_error=True)
    idle_black()


# brightness

def _bright() -> int:
    try:
        bright = int(get_setting('bright'))
    except ValueError:
        bright = 50
    return max(0, min(100, bright))


def _minutes(value: str, default: int) -> int:
    try:
        hours, minutes = value.split(':')
        return int(hours) * 60 + int(minutes)
    except ValueError:
        return default


def night_active() -> bool:
    if get_setting('night') != 'true':
        return False
    start = _minutes(get_setting('night_start'), 23 * 60)
    end = _minutes(get_setting('night_end'), 7 * 60)
    now = time.localtime()
    minute = now.tm_hour * 60 + now.tm_min
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end


def _effective_bright(bright: int) -> int:
    # at night the brightness of the settings scaled down by the night percentage
    if not night_active():
        return bright
    try:
        night = int(get_setting('night_bright'))
    except ValueError:
        night = 50
    return round(bright * night / 100)


def target_bright() -> int:
    return _effective_bright(_bright())


def apply_bright(bright: int, show_error: bool = False) -> bool:
    data = {'command': 'adjustment', 'adjustment': {'brightness': bright}, 'tan': 1}
    return request(data, show_error) is not None


def _change_bright(bright: int, text: str) -> None:
    if apply_bright(_effective_bright(bright), show_error=True):
        set_setting('bright', str(bright))
        effective = _effective_bright(bright)
        notify('Ambilight', text + str(bright) + ('' if effective == bright else ' (noc: %d)' % effective))


def bright_up() -> None:
    _change_bright(min(_bright() + 10, 100), 'Jasność: ')


def bright_down() -> None:
    _change_bright(max(_bright() - 10, 0), 'Jasność: ')


def set_brightness(percentage: str) -> None:
    try:
        bright = int(percentage)
    except (ValueError, TypeError):
        notify('Ambilight', 'Nieprawidłowy format wartości jasności.')
        return
    if not 0 <= bright <= 100:
        notify('Ambilight', 'Nieprawidłowa wartość jasności. Zakres 0-100.')
        return
    _change_bright(bright, 'Jasność ustawiona na: ')


# Amlogic grabber mode (CoreELEC nightly): fades, pause, menus and HDR done over the API

def fade_start() -> None:
    if get_setting('state') == 'true':
        apply_bright(0)


def _wait_for_picture(monitor: xbmc.Monitor, player: xbmc.Player) -> bool:
    # AV started comes about a second before the picture: wait for the time of the video to move
    try:
        start = player.getTime()
        for _ in range(int(FADE_IN_WAIT_SECONDS / 0.1)):
            if monitor.waitForAbort(0.1):
                return False
            if player.getTime() - start >= 0.2:
                return True
    except RuntimeError:  # not playing any more
        return False
    return True


def fade_in(monitor: xbmc.Monitor, player: xbmc.Player) -> None:
    if get_setting('state') != 'true' or not _wait_for_picture(monitor, player):
        apply_bright(target_bright())
        return
    for step in range(1, FADE_IN_STEPS + 1):
        # slow at first: the eye sees the low ones most
        apply_bright(round(target_bright() * (step / FADE_IN_STEPS) ** 3))
        if step < FADE_IN_STEPS and monitor.waitForAbort(FADE_IN_SECONDS / FADE_IN_STEPS):
            return


def pause_black(paused: bool) -> None:
    if paused:
        data = {'command': 'color', 'color': [0, 0, 0], 'priority': PAUSE_PRIORITY, 'origin': PAUSE_ORIGIN,
                'tan': 1}
    else:
        data = {'command': 'clear', 'priority': PAUSE_PRIORITY, 'tan': 1}
    request(data, show_error=False)


def grabber(enabled: bool) -> None:
    # the Amlogic grabber also takes the menus: on only while a video plays, the idle black shows otherwise
    data = {'command': 'componentstate', 'componentstate': {'component': 'GRABBER', 'state': enabled}, 'tan': 1}
    request(data, show_error=False)


def _saved_adjustment() -> dict:
    import sqlite3
    try:
        database = sqlite3.connect('file:%s?mode=ro' % (HYPERION_DB % hyperion_addon()), uri=True, timeout=2)
        try:
            row = database.execute("SELECT config FROM settings WHERE type = 'color' AND hyperion_inst = 0").fetchone()
        finally:
            database.close()
        adjustment = json.loads(row[0])['channelAdjustment'][0]
        return {key: adjustment[key] for key in HDR_ADJUSTMENT}
    except Exception as error:
        log('Hyperion adjustment not read: %s' % error, xbmc.LOGWARNING)
        return SDR_ADJUSTMENT


def hdr(enabled: bool) -> bool:
    adjustment = HDR_ADJUSTMENT if enabled else _saved_adjustment()
    return request({'command': 'adjustment', 'adjustment': adjustment, 'tan': 1}) is not None


def restart() -> None:
    addon = hyperion_addon()  # the one in use, the other one stays off (the same ports)
    for enabled in ('false', 'true'):
        xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Addons.SetAddonEnabled","id":7,'
                            '"params":{"addonid":"%s","enabled":%s}}' % (addon, enabled))
        if enabled == 'false':
            xbmc.sleep(2000)
    # the service sets the state and the brightness again when Hyperion is up
    xbmc.executebuiltin('NotifyAll(%s,amb_restore)' % ADDON_ID)
