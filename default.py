import sys
import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon
import sqlite3
import os
import random
import base64
import urllib.parse

addon = xbmcaddon.Addon()
addon_handle = int(sys.argv[1])

def main():
  db_path = addon.getSetting('db_path')
  global_path = addon.getSetting('global_path')
  if not db_path or not global_path:
    xbmcgui.Dialog().ok('Configuration Required', 'Please set the database file and global path in the addon settings.')
    addon.openSettings()
    return
  db = sqlite3.connect(db_path)
  params = urllib.parse.parse_qs(sys.argv[2][1:]) if len(sys.argv) > 2 else {}
  action = params.get('action', ['list'])[0]
  if action == 'list':
    list_groups(db)
  elif action == 'play':
    group_id = int(params['group_id'][0])
    play_random(db, group_id, global_path)
  db.close()

def ensure_group_history(cursor, media_id, group_id):
  cursor.execute(
    'insert or ignore into group_media_history (media_id, group_id, watched, previous_progress, current_progress) values (?, ?, 0, 0, 0)',
    (media_id, group_id)
  )

def select_next_group_media(cursor, group_id):
  cursor.execute('select keep_track from "group" where id = ?', (group_id,))
  result = cursor.fetchone()
  if not result:
    return None

  keep_track = result[0]
  cursor.execute('select content_id from content_group where group_id = ?', (group_id,))
  content_ids = [row[0] for row in cursor]
  if not content_ids:
    return None

  random_content_id = random.choice(content_ids)
  if keep_track:
    cursor.execute('''
      select m.id, m.path, m.filename, h.watched, h.previous_progress, h.current_progress
      from media m
      join group_media_history h on m.id = h.media_id
      where m.content_id = ? and h.group_id = ? and h.watched = 0
      order by m.id
      limit 1
    ''', (random_content_id, group_id))
    row = cursor.fetchone()
    if row:
      return {
        'media_id': row[0],
        'path': row[1],
        'filename': row[2],
        'watched': row[3],
        'previous_progress': row[4],
        'current_progress': row[5],
        'keep_track': keep_track
      }

  cursor.execute('select id, path, filename from media where content_id = ? order by random() limit 1', (random_content_id,))
  row = cursor.fetchone()
  if not row:
    return None

  media_id, path, filename = row
  if keep_track:
    ensure_group_history(cursor, media_id, group_id)
    cursor.execute('select watched, previous_progress, current_progress from group_media_history where media_id = ? and group_id = ?', (media_id, group_id))
    history = cursor.fetchone() or (0, 0, 0)
    return {
      'media_id': media_id,
      'path': path,
      'filename': filename,
      'watched': history[0],
      'previous_progress': history[1],
      'current_progress': history[2],
      'keep_track': keep_track
    }

  return {
    'media_id': media_id,
    'path': path,
    'filename': filename,
    'watched': 0,
    'previous_progress': 0,
    'current_progress': 0,
    'keep_track': keep_track
  }


def list_groups(db):
  cursor = db.cursor()
  cursor.execute('select id, name, icon from "group"')
  for row in cursor:
    group_id, name, icon = row
    listitem = xbmcgui.ListItem(name)
    if icon:
      listitem.setArt({'icon': 'data:image/png;base64,' + base64.b64encode(icon).decode('utf-8')})
    else:
      listitem.setArt({'icon': addon.getAddonInfo('icon')})
    url = sys.argv[0] + '?action=play&group_id=' + str(group_id)
    xbmcplugin.addDirectoryItem(addon_handle, url, listitem, isFolder=False)
  xbmcplugin.setContent(addon_handle, 'videos')
  xbmcplugin.endOfDirectory(addon_handle)

class MyPlayer(xbmc.Player):
  def __init__(self, db, group_id, global_path):
    xbmc.Player.__init__(self)
    self.db = db
    self.group_id = group_id
    self.global_path = global_path
    self.media_id = None
    self.previous_progress = 0
    self.current_progress = 0
    self.url = None
    self.finished = False

  def _set_bookmark(self, progress):
    if hasattr(xbmc, 'setVideoBookmark'):
      try:
        xbmc.setVideoBookmark(progress, self.url)
      except Exception:
        pass

  def _prepare_playback(self, media_id, path, filename, previous_progress, current_progress):
    self.media_id = media_id
    self.previous_progress = previous_progress
    self.current_progress = current_progress
    self.url = os.path.join(self.global_path, path, filename)
    listitem = xbmcgui.ListItem(filename)
    start_time = previous_progress if current_progress > 0 else 0
    listitem.setProperty('startoffset', str(start_time))
    return listitem

  def onPlayBackStopped(self):
    progress = self.getTime()
    if self.media_id is None:
      return
    cursor = self.db.cursor()
    cursor.execute(
      'update group_media_history set current_progress = ? where media_id = ? and group_id = ?',
      (progress, self.media_id, self.group_id)
    )
    self._set_bookmark(progress)
    self.db.commit()

  def onPlayBackEnded(self):
    if self.media_id is None:
      return
    cursor = self.db.cursor()
    cursor.execute(
      'update group_media_history set watched = 1, current_progress = 0 where media_id = ? and group_id = ?',
      (self.media_id, self.group_id)
    )
    self.db.commit()
    self.play_next()

  def play_next(self):
    cursor = self.db.cursor()
    media = select_next_group_media(cursor, self.group_id)
    if not media:
      self.finished = True
      return

    self.finished = False
    self.db.commit()
    listitem = self._prepare_playback(
      media['media_id'], media['path'], media['filename'], media['previous_progress'], media['current_progress']
    )
    self.play(self.url, listitem)

  def play_initial(self, media):
    self.finished = False
    listitem = self._prepare_playback(
      media['media_id'], media['path'], media['filename'], media['previous_progress'], media['current_progress']
    )
    self.play(self.url, listitem)


def play_random(db, group_id, global_path):
  cursor = db.cursor()
  media = select_next_group_media(cursor, group_id)
  if not media:
    xbmcgui.Dialog().ok('Error', 'No content in this group')
    return

  url = os.path.join(global_path, media['path'], media['filename'])
  if media['current_progress'] == 0:
    bookmark = 0
    if hasattr(xbmc, 'getVideoBookmark'):
      try:
        bookmark = xbmc.getVideoBookmark(url)
      except Exception:
        bookmark = 0
    if bookmark > 0:
      media['previous_progress'] = bookmark
      cursor.execute('update group_media_history set previous_progress = ? where media_id = ? and group_id = ?', (bookmark, media['media_id'], group_id))
      db.commit()

  player = MyPlayer(db, group_id, global_path)
  player.play_initial(media)
  while not player.finished:
    xbmc.sleep(500)

if __name__ == '__main__':
  main()