# Organ browser extension

Save and close all your tabs into your local Organ graph, see what you left pending, and get reminders.

**Works in** Chrome, Edge, Brave, Arc and other Chromium browsers on Windows, macOS and Linux (Manifest V3).

## Install

1. Start the local bridge from the repo root and leave it running:
   ```bash
   python cli.py serve --sync-every 3m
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

`tabs` (read URLs and titles of your tabs, close them), `alarms`, `notifications`, `storage`, `tabGroups`, `scripting`, and network access to
`http://127.0.0.1:47811` only. No other host, no analytics, no remote code.

Optional, asked only when used: access to the AI-thread sites (see below), and *history*, the first time you confirm
an agent's request to delete pages from Chrome's history (`clear_chrome_history`). Nothing is deleted without that click.

## Saving the text of AI threads (opt-in)

Off by default. The popup's checkbox "Also save the text of AI threads" asks Chrome for *optional* access to
Google AI Mode (`google.com/search*`), ChatGPT, Claude, Gemini and Perplexity. With it on, pressing **Save** or
**Save & close all** copies the visible text of those threads (the `<main>` element only, never in the background),
the bridge removes secrets / emails / home paths, keeps at most 8 KB, and stores it as a note about the page, so
`recall`, `trace_research_session` and `get_page_snapshot` can answer even after the link expired. A thread whose
text could not be saved stays open when you close everything. Turn the checkbox off to revoke the access.

Status: verified in Chrome on Gemini. The other sites use the same code but have not been tried yet. Tabs on a blocked domain (banks, password managers) are never saved or closed.
