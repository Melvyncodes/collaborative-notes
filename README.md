# Margin Notes

A real-time shared plain-text notebook with autosave, collaborator presence, and persistent documents. Anyone with a note's invite link can read and edit it.

## Run locally

Requires Python 3.11 or newer. No third-party packages or accounts are required.

```sh
python app.py
```

Open [localhost on port 8001](http://127.0.0.1:8001), create a note, and open the invite link in a second browser window. Set a display name in each window, type into one editor, and watch the other update after autosave. Closing a window lets its presence expire after about 30 seconds.

To try from two devices on a trusted network, run `python app.py --host 0.0.0.0` and have both devices open the server's LAN address on port 8001. Copy the invite link from that address. If a browser blocks clipboard access on LAN HTTP, copy the URL from its address bar. Use `--port` and `--db` to change the port and SQLite file.

## Synchronization

The browser saves after a short typing pause. Each update includes the last saved revision, and SQLite accepts the update only if the revision still matches. Long polling delivers saved edits and active collaborator names to the other browser windows. Presence is held in memory and resets when the server restarts. Saved notes persist in SQLite.

When two people edit the same revision, the later save receives the latest version and the editor keeps its own draft. The collaborator can review both versions and explicitly load the latest or save the draft. This is whole-document synchronization with manual conflict resolution. Drafts that have yet to save live in the current browser tab.

Invite URLs contain randomly generated 144-bit note IDs. Treat the URL as a credential. This single-process demo has no user accounts, invite revocation, or built-in TLS. Use trusted collaborators and avoid exposing the development server to the public internet.

## Tests

```sh
python -m unittest discover -s tests -v
```

The HTTP tests use temporary SQLite databases to verify conflict handling, idempotent saves, presence, live updates, and persistence after restart.
