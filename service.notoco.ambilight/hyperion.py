"""Hyperion.NG control over its JSON API: state, brightness (with the night one), HDR, grabber, blacks.

Every value the user may want to change is a setting (resources/settings.xml); the calibration of the
colours stays in Hyperion itself (its web page), it is only read here.
"""

from __future__ import annotations

import http.client
import json
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui

ADDON_ID = 'service.notoco.ambilight'
# the Hyperion server: the settings (Connection), this box by default
DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 8090  # JSON API over HTTP
LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')
HYPERION_TIMEOUT = 2
HYPERION_ADDON = 'service.hyperion.ng'
# the ce-canary build: its own Hyperion add-on, Kodi sends the picture (setting KODI_FEED, 1: only while a video plays)
CANARY_ADDON = 'service.hyperion.canary'
HYPERION_DB = '/storage/.kodi/userdata/addon_data/%s/db/hyperion.db'
# the values of the calibration the HDR correction replaces
ADJUSTMENT_KEYS = ('gammaRed', 'gammaGreen', 'gammaBlue', 'saturationGain', 'brightnessGain')
# the saved calibration, if it can not be read from the database of Hyperion
SDR_ADJUSTMENT = {'gammaRed': 1.75, 'gammaGreen': 1.75, 'gammaBlue': 1.75, 'saturationGain': 1.15, 'brightnessGain': 1.0}
# without any input Hyperion lets the LEDs show the last scene / white for a moment at the next start:
# a permanent black below every input instead
IDLE_PRIORITY = 250
# a paused video: black above the grabber (smoothing of Hyperion makes it a short fade)
PAUSE_PRIORITY = 50
# a step every 50 ms, the rate the smoothing of Hyperion sends to the LEDs (50 Hz): fewer steps show at low brightness
FADE_IN_STEPS_PER_SECOND = 20
FADE_IN_WAIT_SECONDS = 10.0
# Hyperion refuses an origin longer than 20 characters
IDLE_ORIGIN = 'notoco idle'
PAUSE_ORIGIN = 'notoco pause'
# the service reads the settings every 2 s: from memory, read again after a change (onSettingsChanged) or this long
SETTINGS_MAX_AGE = 60.0

_connection: http.client.HTTPConnection | None = None
_connection_server: tuple[str, int] | None = None
_lock = threading.Lock()  # one connection at a time (service, fade thread)
_settings: dict[str, str] = {}
_settings_time = 0.0


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log('%s: %s' % (ADDON_ID, message), level)


def text(string_id: int) -> str:
    # resources/language: English, Polish
    return xbmcaddon.Addon(ADDON_ID).getLocalizedString(string_id)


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
    addon = xbmcaddon.Addon(ADDON_ID)
    # an unchanged value is not written: every write calls onSettingsChanged, the service restores then (restore() sets
    # the state: written again each 2 s, the brightness of the settings sent in the middle of a fade)
    if addon.getSetting(name) != value:
        addon.setSetting(name, value)
    _settings[name] = value


def reload_settings() -> None:
    _settings.clear()


def enabled(name: str) -> bool:
    return get_setting(name) == 'true'


def number(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(get_setting(name))
    except ValueError:
        return default
    return max(low, min(high, value))


def _port(name: str, default: int) -> int:
    try:
        port = int(get_setting(name))
    except ValueError:
        return default
    return port if 0 < port < 65536 else default


def server() -> tuple[str, int]:
    return get_setting('host').strip() or DEFAULT_HOST, _port('port', DEFAULT_PORT)


def is_local() -> bool:
    return server()[0].lower() in LOCAL_HOSTS


def canary() -> bool:
    return xbmc.getCondVisibility('System.AddonIsEnabled(%s)' % CANARY_ADDON)


def hyperion_addon() -> str:
    return CANARY_ADDON if canary() else HYPERION_ADDON


def request(data: dict, show_error: bool = True) -> dict | None:
    with _lock:
        return _send(data, show_error)


def _send(data: dict, show_error: bool) -> dict | None:
    global _connection, _connection_server
    body = json.dumps(data)
    headers = {'Content-Type': 'application/json'}
    token = get_setting('token').strip()
    if token:  # an API token of Hyperion (Configuration -> Network Services -> Token Management)
        headers['Authorization'] = 'token ' + token
    current_server = server()
    if _connection is not None and _connection_server != current_server:
        _connection.close()  # the settings name another server
        _connection = None
    response_body = None
    for _attempt in (1, 2):
        try:
            if _connection is None:
                _connection = http.client.HTTPConnection(*current_server, timeout=HYPERION_TIMEOUT)
                _connection_server = current_server
            _connection.request('POST', '/json-rpc', body=body, headers=headers)
            response_body = _connection.getresponse().read()
            break
        except (OSError, http.client.HTTPException):
            if _connection is not None:
                _connection.close()
            _connection = None
    if response_body is None:
        if show_error:
            notify('Hyperion', text(32100))
        return None
    try:
        result = json.loads(response_body)
    except ValueError:
        result = {'success': False, 'error': 'invalid answer'}
    if not result.get('success', True):
        log('Hyperion error: %s %s' % (result.get('error', ''), result.get('errorData', '')), xbmc.LOGWARNING)
        if show_error:
            notify('Hyperion', text(32101) % result.get('error', ''))
        return None
    return result


def ready() -> bool:
    return request({'command': 'sysinfo', 'tan': 1}, show_error=False) is not None


def server_bright() -> int | None:
    """The brightness Hyperion has now, None: no answer."""
    result = request({'command': 'serverinfo', 'tan': 1}, show_error=False)
    try:
        return int(result['info']['adjustment'][0]['brightness'])  # type: ignore[index]
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def test_connection() -> None:
    host, port = server()
    result = request({'command': 'sysinfo', 'tan': 1}, show_error=False)
    if result is None:
        notify('Hyperion', text(32102) % (host, port))
        return
    version = result.get('info', {}).get('hyperion', {}).get('version', '?')
    notify('Hyperion', text(32103) % (host, port, version))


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
        notify('Ambilight', text(32104))
    else:
        turn_on()
        notify('Ambilight', text(32105))


def idle_black() -> None:
    if enabled('idle_black'):
        data = {'command': 'color', 'color': [0, 0, 0], 'priority': IDLE_PRIORITY, 'origin': IDLE_ORIGIN,
                'tan': 1}
    else:  # the menus show what Hyperion has below (its background effect / colour)
        data = {'command': 'clear', 'priority': IDLE_PRIORITY, 'tan': 1}
    request(data, show_error=False)


def restore() -> None:
    global _saved
    _saved = None  # read the calibration again (a restart of Hyperion may come after a change of it)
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


def _change_bright(bright: int, message_id: int) -> None:
    if apply_bright(_effective_bright(bright), show_error=True):
        set_setting('bright', str(bright))
        effective = _effective_bright(bright)
        notify('Ambilight', text(message_id) % bright + ('' if effective == bright else text(32108) % effective))


def _bright_step() -> int:
    return int(number('bright_step', 10, 1, 50))


def bright_up() -> None:
    _change_bright(min(_bright() + _bright_step(), 100), 32106)


def bright_down() -> None:
    _change_bright(max(_bright() - _bright_step(), 0), 32106)


def set_brightness(percentage: str) -> None:
    try:
        bright = int(percentage)
    except (ValueError, TypeError):
        notify('Ambilight', text(32109))
        return
    if not 0 <= bright <= 100:
        notify('Ambilight', text(32110))
        return
    _change_bright(bright, 32107)


# Amlogic grabber mode (CoreELEC nightly): fades, pause, menus and HDR done over the API

def fade_start() -> None:
    if enabled('state') and enabled('fade'):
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
    if not enabled('state') or not enabled('fade') or not _wait_for_picture(monitor, player):
        apply_bright(target_bright())
        return
    seconds = number('fade_seconds', 4, 1, 15)
    steps = int(seconds * FADE_IN_STEPS_PER_SECOND)
    sent = 0  # fade_start() set 0
    for step in range(1, steps + 1):
        # linear: the brightness of Hyperion is already perceptual (1 % lights about 4 % of the full glow), a slower start
        # only holds the lowest steps for long (camera test); whole numbers, a repeated one is not sent
        bright = round(target_bright() * step / steps)
        if bright != sent:
            apply_bright(bright)
            sent = bright
        if step < steps and monitor.waitForAbort(seconds / steps):
            return
    if sent != target_bright():
        apply_bright(target_bright())


def pause_black(paused: bool) -> None:
    if paused and enabled('pause_black'):
        data = {'command': 'color', 'color': [0, 0, 0], 'priority': PAUSE_PRIORITY, 'origin': PAUSE_ORIGIN,
                'tan': 1}
    else:
        data = {'command': 'clear', 'priority': PAUSE_PRIORITY, 'tan': 1}
    request(data, show_error=False)


def grabber(enabled: bool) -> None:
    # the Amlogic grabber also takes the menus: on only while a video plays, the idle black shows otherwise
    if canary() and is_local():
        return  # no Amlogic grabber: Kodi sends the picture only while a video plays (KODI_FEED 1)
    data = {'command': 'componentstate', 'componentstate': {'component': 'GRABBER', 'state': enabled}, 'tan': 1}
    request(data, show_error=False)


_saved: dict | None = None


def _saved_adjustment() -> dict:
    global _saved
    if not is_local():
        return _server_adjustment()
    if _saved is None:
        _saved = _database_adjustment()
    return _saved


def _database_adjustment() -> dict:
    import sqlite3
    try:
        database = sqlite3.connect('file:%s?mode=ro' % (HYPERION_DB % hyperion_addon()), uri=True, timeout=2)
        try:
            row = database.execute("SELECT config FROM settings WHERE type = 'color' AND hyperion_inst = 0").fetchone()
        finally:
            database.close()
        adjustment = json.loads(row[0])['channelAdjustment'][0]
        return {key: adjustment[key] for key in ADJUSTMENT_KEYS}
    except Exception as error:
        log('Hyperion adjustment not read: %s' % error, xbmc.LOGWARNING)
        return _server_adjustment()


# another server: no database to read; Hyperion starts with the saved calibration, so the values it has now
# are that one, unless it is the HDR correction of this add-on (a restart of Kodi during an HDR video)
_server_sdr: dict | None = None


def _server_adjustment() -> dict:
    global _server_sdr
    result = request({'command': 'serverinfo', 'tan': 1}, show_error=False) or {}
    try:
        adjustment = result['info']['adjustment'][0]
        values = {key: adjustment[key] for key in ADJUSTMENT_KEYS}
    except (TypeError, KeyError, IndexError):
        return _server_sdr or SDR_ADJUSTMENT
    if values != hdr_adjustment():
        _server_sdr = values
    return _server_sdr or SDR_ADJUSTMENT


def hdr_adjustment() -> dict:
    # the Amlogic grabber takes an HDR picture before the HDR -> SDR conversion of the box (pale and dark)
    gamma = round(number('hdr_gamma', 3.5, 1, 5), 2)
    return {'gammaRed': gamma, 'gammaGreen': gamma, 'gammaBlue': gamma,
            'saturationGain': round(number('hdr_saturation', 1.6, 0.5, 3), 2),
            'brightnessGain': round(number('hdr_brightness', 2.0, 0.5, 4), 2)}


def hdr(on: bool) -> bool:
    if on and not enabled('hdr'):
        on = False  # no correction: the calibration of the SDR videos for HDR too
    if on and not is_local():
        _server_adjustment()  # the calibration of the other server, before the HDR correction replaces it
    adjustment = hdr_adjustment() if on else _saved_adjustment()
    return request({'command': 'adjustment', 'adjustment': adjustment, 'tan': 1}) is not None


def restart() -> None:
    if not is_local():
        # another server: Hyperion restarts itself (the add-on of this box is not that one)
        request({'command': 'system', 'subcommand': 'restart', 'tan': 1})
        xbmc.sleep(5000)
        xbmc.executebuiltin('NotifyAll(%s,amb_restore)' % ADDON_ID)
        return
    for state in ('false', 'true'):
        xbmc.executeJSONRPC('{"jsonrpc":"2.0","method":"Addons.SetAddonEnabled","id":7,'
                            '"params":{"addonid":"%s","enabled":%s}}' % (hyperion_addon(), state))
        if state == 'false':
            xbmc.sleep(2000)
    # the service sets the state and the brightness again when Hyperion is up
    xbmc.executebuiltin('NotifyAll(%s,amb_restore)' % ADDON_ID)
