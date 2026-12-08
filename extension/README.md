# Organ browser extension

Save and close all your tabs into your local Organ graph, see what you left pending, and get reminders.

**Works in** Chrome, Edge, Brave, Arc and other Chromium browsers on Windows, macOS and Linux (Manifest V3).

## Install

1. Start the local bridge from the repo root and leave it running:
   ```bash
   python cli.py serve --sync-every 15m
   ```
2. Open `chrome://extensions` (or `edge://extensions`, `brave://extensions`), turn on **Developer mode**, click
   **Load unpacked** and choose this `extension/` folder.
3. Click the Organ icon. A green dot means it found the bridge.

## What it does

| | |
|---|---|
| **Guardar** | Sends every open tab (URL, title, when you last looked at it) to the graph. Nothing is closed. |
| **Guardar y cerrar todo** | Same, then closes the tabs the bridge confirmed it saved. Pinned tabs and tabs playing audio stay open. Opens a page listing what's pending. |
| Every 10 min | Quiet snapshot, so the graph knows which tabs are still open (a tab you closed yourself stops being "pending"). |
| Every 30 min | Asks the bridge for nudges: due reminders (set by your agent with `remind_me`) and important tabs you haven't looked at in a while. Shows a notification with **Abrir** / **Hecho ✓**. |
| Badge | Number of pending things that are due. `off` = the bridge isn't running. |

## Permissions

`tabs` (read URLs and titles of your tabs, close them), `alarms`, `notifications`, `storage`, and network access to
`http://127.0.0.1:47811` only. No other host, no analytics, no remote code.
