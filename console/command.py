from . import console
import discord
import shlex
import time
import os
import asyncio

async def cmd_reload():
  """Hot reload bot code without restart (patches live functions/classes, keeps state)
  Usage: reload"""
  from . import hotreload
  try:
    summary, notes = hotreload.reload_all()
    console.log(f"[32m[RELOAD] {summary}[0m", "INFO")
    for n in notes:
      console.log(f"[33m[RELOAD] {n}[0m", "WARN")
  except Exception as e:
    console.log(f"[31m[RELOAD] critical error: {e}[0m", "ERROR")

async def cmd_debug_start(client=None):
  """Enable debug mode.
  Usage: debug start"""
  import main
  if getattr(main, 'debug_enabled', False):
    console.log("\033[35mDebug already enabled\033[0m", "INFO")
  else:
    main.save_debug_state(True)
    console.log("\033[35mDebug enabled\033[0m", "INFO")
    if client and client.is_ready():
      await client.change_presence(
        status=discord.Status.dnd,
        activity=discord.Game(name="Debug Mode Enabled")
      )

async def cmd_debug_stop(client=None):
  """Disable debug mode.
  Usage: debug stop"""
  import main
  if not getattr(main, 'debug_enabled', False):
    console.log("\033[36mDebug already disabled\033[0m", "INFO")
  else:
    main.save_debug_state(False)
    console.log("\033[36mDebug disabled\033[0m", "INFO")
    if client and client.is_ready():
      await client.change_presence(
        status=discord.Status.idle,
        activity=discord.Game(name="Blue Archive")
      )

async def cmd_debug_status():
  """Display debug status."""
  import main
  if getattr(main, 'debug_enabled', False):
    console.log(f"\033[35mDebug:\033[0m \033[32mON\033[0m", "INFO")
  else:
    console.log(f"\033[35mDebug:\033[0m \033[31mOFF\033[0m", "INFO")
async def cmd_rep_bot():
  """Toggle whether the bot should mention other bots.
  Usage: rep_bot"""
  import main
  main.mention_other_bot = not getattr(main, 'mention_other_bot', False)
  console.log(f"\033[35mMention other bots: {'ON' if main.mention_other_bot else 'OFF'}\033[0m", "INFO")

async def cmd_clearcache():
  """Clear the cache.
  Usage: clearcache"""
  import main
  n = len(getattr(main, '_image_search_cache', {}))
  main._image_search_cache.clear()
  console.log(f"\033[33mImage search cache cleared ({n} entries removed)\033[0m", "INFO")

async def cmd_cachestatus():
  """Show cache status.
  Usage: cachestatus"""
  import main
  cache = getattr(main, '_image_search_cache', {})
  if not cache:
    console.log("\033[33mCache is empty.\033[0m", "INFO")
  else:
    ages = [time.time() - v["time"] for v in cache.values()]
    console.log(f"\033[33mCache entries: {len(cache)}, avg age={int(sum(ages)/len(ages))}s\033[0m", "INFO")
    keys = list(cache.keys())[:3]
    console.log(f"\033[33mSample keys: {[k[:12] for k in keys]}\033[0m", "INFO")
    
async def cmd_sync():
  """Push local changes to the remote repository.
  Usage: sync"""
  await asyncio.to_thread(os.system, 'sync.bat')

# ── Log / crash report inspection (confined to logs/ and crashreports/) ──
import re
import stat
import sys
from datetime import datetime

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ALLOWED_ROOTS = [
  os.path.realpath(os.path.join(_PROJECT_ROOT, "logs")),
  os.path.realpath(os.path.join(_PROJECT_ROOT, "crashreports")),
]

def _out(text="", end="\n"):
  try:
    print(text, end=end)
  except UnicodeEncodeError:
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, errors="replace").decode(enc, errors="replace"), end=end)

def _allowed_real(path):
  rp = os.path.realpath(path)
  rpn = os.path.normcase(rp)
  for base in _ALLOWED_ROOTS:
    bn = os.path.normcase(base)
    try:
      if os.path.commonpath([rpn, bn]) == bn:
        return rp
    except ValueError:
      pass
  return None

def _resolve_allowed(user_path):
  if not user_path:
    raise ValueError("missing path")
  p = os.path.expanduser(user_path.strip().strip('"').strip("'"))
  if "\x00" in p:
    raise ValueError("invalid path")
  candidate = p if os.path.isabs(p) else os.path.join(_PROJECT_ROOT, p)
  rp = _allowed_real(candidate)
  if not rp:
    raise PermissionError("access denied: only paths inside logs/ and crashreports/ are allowed")
  return rp

def _rel(path):
  try:
    return os.path.relpath(path, _PROJECT_ROOT).replace("\\", "/")
  except Exception:
    return path

def _format_entry(path, name):
  st = os.lstat(path)
  perms = stat.filemode(st.st_mode)
  nlink = getattr(st, "st_nlink", 1)
  uid = getattr(st, "st_uid", 0)
  gid = getattr(st, "st_gid", 0)
  mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
  suffix = "/" if os.path.isdir(path) and not os.path.islink(path) else ""
  return f"{perms} {nlink:>3} {uid:<6} {gid:<6} {st.st_size:>10} {mtime} {name}{suffix}"

async def cmd_ls(arg: str = ""):
  """List files inside logs/ and crashreports/ only.
  Usage: ls [-l] [-a] [path ...]
    -l  long format (permissions, size, mtime)
    -a  include hidden files
  Paths are restricted to logs/ and crashreports/."""
  try:
    parts = shlex.split(arg)
  except ValueError as e:
    console.log(f"ls: {e}", "ERROR")
    return
  show_long = False
  show_hidden = False
  paths = []
  for p in parts:
    if p.startswith("-") and p != "-":
      for ch in p[1:]:
        if ch == "l":
          show_long = True
        elif ch == "a":
          show_hidden = True
        else:
          console.log(f"ls: invalid option -- '{ch}'", "ERROR")
          return
    else:
      paths.append(p)
  if not paths:
    targets = [d for d in _ALLOWED_ROOTS if os.path.isdir(d)]
  else:
    targets = []
    for p in paths:
      try:
        targets.append(_resolve_allowed(p))
      except Exception as e:
        console.log(f"ls: {p}: {e}", "ERROR")
    if not targets:
      return
  multi = len(targets) > 1
  for i, target in enumerate(targets):
    if not os.path.exists(target):
      console.log(f"ls: cannot access '{_rel(target)}': No such file or directory", "ERROR")
      continue
    if multi:
      if i:
        _out()
      _out(f"{_rel(target)}:")
    if not os.path.isdir(target):
      _out(_format_entry(target, os.path.basename(target)) if show_long else os.path.basename(target))
      continue
    try:
      entries = list(os.scandir(target))
    except Exception as e:
      console.log(f"ls: cannot open directory '{_rel(target)}': {e}", "ERROR")
      continue
    if not show_hidden:
      entries = [e for e in entries if not e.name.startswith(".")]
    entries.sort(key=lambda e: e.name.lower())
    if show_long:
      for e in entries:
        try:
          print(_format_entry(e.path, e.name))
        except Exception as ex:
          _out(f"??? {e.name} ({ex})")
    else:
      for e in entries:
        try:
          is_dir = e.is_dir(follow_symlinks=False)
        except Exception:
          is_dir = False
        _out(e.name + ("/" if is_dir else ""))

async def cmd_cat(arg: str = ""):
  """Print a file inside logs/ or crashreports/ only.
  Usage: cat <file>"""
  try:
    parts = shlex.split(arg)
  except ValueError as e:
    console.log(f"cat: {e}", "ERROR")
    return
  if len(parts) != 1:
    console.log("Usage: cat <file>", "ERROR")
    return
  try:
    path = _resolve_allowed(parts[0])
  except Exception as e:
    console.log(f"cat: {parts[0]}: {e}", "ERROR")
    return
  if not os.path.exists(path):
    console.log(f"cat: {parts[0]}: No such file or directory", "ERROR")
    return
  if os.path.isdir(path):
    console.log(f"cat: {parts[0]}: Is a directory", "ERROR")
    return
  try:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
      data = f.read()
  except Exception as e:
    console.log(f"cat: {parts[0]}: {e}", "ERROR")
    return
  if data:
    _out(data, end="" if data.endswith("\n") else "\n")

async def cmd_grep(arg: str = ""):
  """Search text inside logs/ and crashreports/ only.
  Usage: grep [-i] [-n] [-c] <pattern> [path ...]
    -i  ignore case
    -n  show line numbers
    -c  show match count per file
  No path = search all files in logs/ and crashreports/ recursively."""
  try:
    parts = shlex.split(arg)
  except ValueError as e:
    console.log(f"grep: {e}", "ERROR")
    return
  ignore_case = False
  show_lineno = False
  count_only = False
  pattern = None
  paths = []
  opts_done = False
  for p in parts:
    if not opts_done and p == "--":
      opts_done = True
      continue
    if not opts_done and p.startswith("-") and p != "-" and pattern is None:
      for ch in p[1:]:
        if ch == "i":
          ignore_case = True
        elif ch == "n":
          show_lineno = True
        elif ch == "c":
          count_only = True
        elif ch == "r":
          pass
        else:
          console.log(f"grep: invalid option -- '{ch}'", "ERROR")
          return
    elif pattern is None:
      pattern = p
    else:
      paths.append(p)
  if pattern is None:
    console.log("Usage: grep [-i] [-n] [-c] <pattern> [path ...]", "ERROR")
    return
  try:
    regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
  except re.error as e:
    console.log(f"grep: invalid pattern: {e}", "ERROR")
    return
  targets = []
  if not paths:
    targets = [d for d in _ALLOWED_ROOTS if os.path.isdir(d)]
  else:
    for p in paths:
      try:
        targets.append(_resolve_allowed(p))
      except Exception as e:
        console.log(f"grep: {p}: {e}", "ERROR")
  files = []
  for t in targets:
    if not os.path.exists(t):
      console.log(f"grep: {t}: No such file or directory", "ERROR")
      continue
    if os.path.isfile(t):
      files.append(t)
      continue
    for root, dirs, names in os.walk(t, followlinks=False):
      dirs.sort(key=lambda x: x.lower())
      for n in sorted(names, key=lambda x: x.lower()):
        fp = os.path.join(root, n)
        if _allowed_real(fp) and os.path.isfile(fp):
          files.append(fp)
  for fp in files:
    try:
      with open(fp, "rb") as f:
        raw = f.read()
    except Exception as e:
      console.log(f"grep: {_rel(fp)}: {e}", "ERROR")
      continue
    if b"\x00" in raw[:8192]:
      continue
    text = raw.decode("utf-8", errors="replace")
    count = 0
    for lineno, line in enumerate(text.splitlines(), 1):
      if regex.search(line):
        count += 1
        if not count_only:
          if show_lineno:
            _out(f"{_rel(fp)}:{lineno}:{line}")
          else:
            _out(f"{_rel(fp)}:{line}")
    if count_only:
      _out(f"{_rel(fp)}:{count}")