"""The |<< and >>| keys of Notoco TV in live TV, and resuming programmes from the archive.

Kodi reads keymaps only from its own folders, so the service writes one there and handles the keys:
live TV: |<< plays the running programme from its start (from the archive), >>| goes back to the
broadcast after a pause or a rewind; a programme from the archive: the previous / next programme.

Resuming (the resumeArchive setting): the add-on writes the archive programme it opens to
opened.txt; the service keeps the watched position of each programme in resume.json and, when one
watched in part is opened again, asks whether to play on from there (Kodi has no resume point for a
programme from the guide).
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
RESUME_FROM_SECONDS = 60  # a programme watched less than this starts from its beginning
WATCHED_END_SECONDS = 120  # a programme watched up to this close to its end is finished
RESUME_KEEP_DAYS = 10  # the longest archive
TRACK_SECONDS = 5  # how often the playing position is read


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


def from_start() -> None:
    """Live TV: the running programme from its start; otherwise Kodi's own skip back."""
    channel = playing_live_channel()
    if channel:
        details = jsonrpc('PVR.GetChannelDetails', {'channelid': channel, 'properties': ['broadcastnow']})
        broadcast = (details.get('channeldetails') or {}).get('broadcastnow') or {}
        if broadcast.get('broadcastid'):
            jsonrpc('Player.Open', {'item': {'broadcastid': broadcast['broadcastid']}})
            return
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
        if position < RESUME_FROM_SECONDS:
            return
        self.pause()
        # "Resume from h:mm:ss?" OK / Cancel (Kodi's strings 186, 222)
        if xbmcgui.Dialog().yesno(addon.getAddonInfo('name'), addon.getLocalizedString(30045) % clock_text(position),
                                  nolabel=xbmc.getLocalizedString(222), yeslabel=xbmc.getLocalizedString(186),
                                  defaultbutton=xbmcgui.DLG_YESNO_YES_BTN):
            self.seekTime(position)
        self.pause()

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
        store = self.load()
        finished = self.duration and self.position > self.duration - WATCHED_END_SECONDS
        if self.position < RESUME_FROM_SECONDS or finished:
            store.pop(self.programme, None)
        else:
            store[self.programme] = {'position': self.position, 'saved': time.time()}
        oldest = time.time() - RESUME_KEEP_DAYS * 86400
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


def install_keymap() -> None:
    """Writes the keymap when it differs, then Kodi reloads its keymaps."""
    with xbmcvfs.File(KEYMAP_PATH) as current:
        if current.read() == KEYMAP:
            return
    xbmcvfs.mkdirs('special://profile/keymaps/')
    with xbmcvfs.File(KEYMAP_PATH, 'w') as keymap:
        keymap.write(KEYMAP)
    xbmc.executebuiltin('Action(reloadkeymaps)')


class Monitor(xbmc.Monitor):
    """Receives the keys sent by the keymap (NotifyAll)."""

    def onNotification(self, sender: str, method: str, data: str) -> None:
        if sender != ADDON_ID:
            return
        action = method.split('.', 1)[-1]
        if action == 'from_start':
            from_start()
        elif action == 'skip_next':
            skip_next()


if __name__ == '__main__':
    install_keymap()
    monitor = Monitor()
    player = ResumePlayer()
    while not monitor.waitForAbort(TRACK_SECONDS):
        player.track()
