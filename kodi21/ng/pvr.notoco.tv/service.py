"""The |<< and >>| keys of Notoco TV in live TV, and resuming programmes from the archive.

Kodi reads keymaps only from its own folders, so the service writes one there and handles the keys:
live TV: |<< plays the running programme from its start (from the archive), >>| goes back to the
broadcast after a pause or a rewind; a programme from the archive: the previous / next programme.
Kodi's own |<< (the OSD button, a touch screen) is caught as its seek before the time-shift buffer.

Resuming (the resumeArchive setting): the add-on writes the archive programme it opens to
opened.txt; the service keeps the watched position of each programme in resume.json and, when one
watched in part is opened again, asks whether to play on from there, or plays on at once (resumeAsk
off) (Kodi has no resume point for a programme from the guide).

The buttons of the Tools category send NotifyAll(pvr.notoco.tv,<action>) after the settings are
saved and closed. "clear_resume" is done here; the others belong to the add-on, which hears only
its settings: the service writes "<action> <time>" to the hidden "command" setting and Kodi passes
it to the add-on with the next settings transfer.

Guide days (the guideArchiveDays setting): Kodi's guide past days are set to the longest archive of
the list, which the add-on writes to the hidden "archiveDays" setting.
"""

from __future__ import annotations

import json
import time
from typing import Any

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'pvr.notoco.tv'
KEYMAP_PATH = 'special://profile/keymaps/pvr.notoco.tv.xml'
KEYMAP = '''<keymap>
  <fullscreenlivetv>
    <keyboard>
      <key id="221">NotifyAll(pvr.notoco.tv,from_start)</key>
      <key id="223">NotifyAll(pvr.notoco.tv,skip_next)</key>
      <prev_track>NotifyAll(pvr.notoco.tv,from_start)</prev_track>
      <next_track>NotifyAll(pvr.notoco.tv,skip_next)</next_track>
    </keyboard>
    <remote>
      <skipminus>NotifyAll(pvr.notoco.tv,from_start)</skipminus>
      <skipplus>NotifyAll(pvr.notoco.tv,skip_next)</skipplus>
    </remote>
  </fullscreenlivetv>
</keymap>
'''
LIVE_EDGE_SECONDS = 15  # a live position further behind than this is time shifted
OPENED_PATH = 'special://profile/addon_data/pvr.notoco.tv/opened.txt'
RESUME_PATH = 'special://profile/addon_data/pvr.notoco.tv/resume.json'
OPENED_FRESH_SECONDS = 60  # opened.txt older than this belongs to an earlier playback
WATCHED_END_SECONDS = 120  # a programme watched up to this close to its end is finished
TRACK_SECONDS = 5  # how often the playing position is read
ADDON_COMMANDS = ('refresh_playlist', 'refresh_guide', 'test_connection', 'status', 'choose_groups')
SETTINGS_CLOSE_SECONDS = 3  # the settings dialog closing before a command is written


def jsonrpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """The result of a Kodi JSON-RPC call, empty on an error."""
    request: dict[str, Any] = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params is not None:
        request['params'] = params
    return json.loads(xbmc.executeJSONRPC(json.dumps(request))).get('result') or {}


def playing_live_channel() -> int:
    """The id of the channel playing live (not a programme from the archive), 0 otherwise."""
    item = jsonrpc('Player.GetItem', {'playerid': 1}).get('item') or {}
    if item.get('type') != 'channel' or xbmc.getCondVisibility('PVR.IsPlayingEpgTag'):
        return 0
    return item.get('id') or 0


def play_running_programme() -> bool:
    """Live TV: the running programme from its start (from the archive); False when not possible."""
    channel = playing_live_channel()
    if not channel:
        return False
    details = jsonrpc('PVR.GetChannelDetails', {'channelid': channel, 'properties': ['broadcastnow']})
    broadcast = (details.get('channeldetails') or {}).get('broadcastnow') or {}
    if not broadcast.get('broadcastid'):
        return False
    jsonrpc('Player.Open', {'item': {'broadcastid': broadcast['broadcastid']}})
    return True


def from_start() -> None:
    """Live TV: the running programme from its start; otherwise Kodi's own skip back."""
    if not play_running_programme():
        xbmc.executebuiltin('PlayerControl(Previous)')


def skip_next() -> None:
    """Live TV: back to the broadcast (Kodi's own skip forward stops a live stream that can seek);
    otherwise Kodi's own skip forward (the next programme of an archive)."""
    if playing_live_channel():
        player = xbmc.Player()
        total = player.getTotalTime()
        if total - player.getTime() > LIVE_EDGE_SECONDS:
            player.seekTime(total - 5)
        return
    xbmc.executebuiltin('PlayerControl(Next)')


def read_text(path: str) -> str:
    """The content of a file, empty when it does not exist."""
    if not xbmcvfs.exists(path):
        return ''
    with xbmcvfs.File(path) as source:
        return source.read()


def write_text(path: str, text: str) -> None:
    """Writes the file, its folder created first."""
    xbmcvfs.mkdirs('special://profile/addon_data/pvr.notoco.tv/')
    with xbmcvfs.File(path, 'w') as target:
        target.write(text)


def clock_text(seconds: float) -> str:
    """h:mm:ss"""
    whole = int(seconds)
    return f'{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}'


class ResumePlayer(xbmc.Player):
    """Keeps the position of programmes from the archive and offers to resume them."""

    def __init__(self) -> None:
        super().__init__()
        self.programme = ''  # "<channel uid>:<programme start>" of the playing archive programme
        self.duration = 0
        self.position = 0.0

    def onAVStarted(self) -> None:
        self.save_position()
        addon = xbmcaddon.Addon(ADDON_ID)
        # an archive programme plays as its channel (PVR.IsPlayingEpgTag is false): opened.txt,
        # fresh and removed by the add-on for live TV, is what tells it apart
        if not addon.getSettingBool('resumeArchive'):
            return
        # "<channel uid>:<programme start> <duration> <written at>" from the add-on
        fields = read_text(OPENED_PATH).split()
        if len(fields) != 3 or time.time() - int(fields[2]) > OPENED_FRESH_SECONDS:
            return
        xbmcvfs.delete(OPENED_PATH)
        self.programme, self.duration, self.position = fields[0], int(fields[1]), 0.0
        position = (self.load().get(self.programme) or {}).get('position', 0)
        if position < resume_from_seconds(addon):
            return
        if not addon.getSettingBool('resumeAsk'):
            self.seekTime(position)
            xbmcgui.Dialog().notification(addon.getAddonInfo('name'),
                                          addon.getLocalizedString(30132) % clock_text(position),
                                          addon.getAddonInfo('icon'), 3000, False)
            return
        self.pause()
        # "Resume from h:mm:ss?" OK / Cancel (Kodi's strings 186, 222)
        if xbmcgui.Dialog().yesno(addon.getAddonInfo('name'), addon.getLocalizedString(30045) % clock_text(position),
                                  nolabel=xbmc.getLocalizedString(222), yeslabel=xbmc.getLocalizedString(186),
                                  defaultbutton=xbmcgui.DLG_YESNO_YES_BTN):
            self.seekTime(position)
        self.pause()

    def onPlayBackSeek(self, time: int, seekOffset: int) -> None:
        # Kodi's own skip back in live TV (the |<< button of the OSD or of a touch screen, which
        # the keymap does not reach) seeks to the programme start, before the time-shift buffer:
        # a negative time, which the seek bar never gives; the programme is opened from its start
        if time < 0 and xbmcaddon.Addon(ADDON_ID).getSettingBool('hotkeys'):
            play_running_programme()

    def onPlayBackStopped(self) -> None:
        self.save_position()

    def onPlayBackEnded(self) -> None:
        self.save_position()

    def track(self) -> None:
        """The position of the playing archive programme, read every TRACK_SECONDS."""
        if self.programme and self.isPlayingVideo():
            self.position = self.getTime()

    def save_position(self) -> None:
        """The watched position of the programme that stopped (finished ones are forgotten)."""
        if not self.programme:
            return
        addon = xbmcaddon.Addon(ADDON_ID)
        store = self.load()
        finished = self.duration and self.position > self.duration - WATCHED_END_SECONDS
        if self.position < resume_from_seconds(addon) or finished:
            store.pop(self.programme, None)
        else:
            store[self.programme] = {'position': self.position, 'saved': time.time()}
        oldest = time.time() - max(1, addon.getSettingInt('resumeKeepDays')) * 86400
        store = {key: value for key, value in store.items() if value.get('saved', 0) > oldest}
        write_text(RESUME_PATH, json.dumps(store))
        self.programme = ''

    @staticmethod
    def load() -> dict[str, Any]:
        """resume.json: "<channel uid>:<programme start>" -> {"position": seconds, "saved": time}"""
        try:
            return json.loads(read_text(RESUME_PATH) or '{}')
        except ValueError:
            return {}


def resume_from_seconds(addon: xbmcaddon.Addon) -> int:
    """A programme watched less than this starts from its beginning."""
    return max(1, addon.getSettingInt('resumeMinMinutes')) * 60


def apply_archive_days() -> None:
    """Kodi's guide past days set to the longest archive of the list (written by the add-on to the
    hidden archiveDays setting) when guideArchiveDays is on; Kodi then gives the add-on the new days."""
    addon = xbmcaddon.Addon(ADDON_ID)
    days = addon.getSettingInt('archiveDays')
    if not addon.getSettingBool('guideArchiveDays') or days <= 0:
        return
    current = jsonrpc('Settings.GetSettingValue', {'setting': 'epg.pastdaystodisplay'}).get('value')
    if current != days:
        jsonrpc('Settings.SetSettingValue', {'setting': 'epg.pastdaystodisplay', 'value': days})
        xbmc.log(f'{ADDON_ID}: guide past days {current} -> {days} (the archive)', xbmc.LOGINFO)


def apply_keymap() -> None:
    """The keymap written when the keys are on (and it differs), removed when they are off; Kodi
    reloads its keymaps after a change."""
    wanted = xbmcaddon.Addon(ADDON_ID).getSettingBool('hotkeys')
    if wanted:
        with xbmcvfs.File(KEYMAP_PATH) as current:
            if current.read() == KEYMAP:
                return
        xbmcvfs.mkdirs('special://profile/keymaps/')
        with xbmcvfs.File(KEYMAP_PATH, 'w') as keymap:
            keymap.write(KEYMAP)
    elif xbmcvfs.exists(KEYMAP_PATH):
        xbmcvfs.delete(KEYMAP_PATH)
    else:
        return
    xbmc.executebuiltin('Action(reloadkeymaps)')


def clear_resume() -> None:
    """Forgets every resume position, after a question."""
    addon = xbmcaddon.Addon(ADDON_ID)
    if not xbmcgui.Dialog().yesno(addon.getAddonInfo('name'), addon.getLocalizedString(30130)):
        return
    xbmcvfs.delete(RESUME_PATH)
    xbmcgui.Dialog().notification(addon.getAddonInfo('name'), addon.getLocalizedString(30131),
                                  addon.getAddonInfo('icon'), 3000, False)


def send_command(monitor: xbmc.Monitor, action: str) -> None:
    """An action for the add-on: written to its hidden "command" setting once the settings dialog
    has closed (a write while it is open would only change the dialog)."""
    waited = 0.0
    while xbmc.getCondVisibility('Window.IsActive(addonsettings)') and waited < SETTINGS_CLOSE_SECONDS:
        if monitor.waitForAbort(0.1):
            return
        waited += 0.1
    xbmcaddon.Addon(ADDON_ID).setSetting('command', f'{action} {time.time():.3f}')


class Monitor(xbmc.Monitor):
    """Receives the keys sent by the keymap and the buttons of the settings (NotifyAll)."""

    def onNotification(self, sender: str, method: str, data: str) -> None:
        if sender != ADDON_ID:
            return
        action = method.split('.', 1)[-1]
        if action == 'from_start':
            from_start()
        elif action == 'skip_next':
            skip_next()
        elif action == 'clear_resume':
            clear_resume()
        elif action in ADDON_COMMANDS:
            send_command(self, action)

    def onSettingsChanged(self) -> None:
        apply_keymap()
        apply_archive_days()


if __name__ == '__main__':
    apply_keymap()
    apply_archive_days()
    monitor = Monitor()
    player = ResumePlayer()
    while not monitor.waitForAbort(TRACK_SECONDS):
        player.track()
