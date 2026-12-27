"""ORION 2.0 Remote Control Engine: ORION working on the owner's real Windows desktop.

  desktop.py   the mouse, keyboard, screens, windows and clipboard, through Windows itself
  banner.py    the always-on-top "ORION is in control" banner (invisible to screenshots)
  hotkey.py    the stop hotkey, Ctrl+Alt+End, registered with Windows while ORION is in control
  engine.py    a control session: started for a task the owner asked for, pausable, stoppable,
               paused by itself the moment the owner touches the mouse or keyboard
  devices.py   which phones and Discord accounts may watch or control the PC, for how long
"""
