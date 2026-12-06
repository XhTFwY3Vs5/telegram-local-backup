# Telegram Local Backup

Incremental backup for one Telegram user account. Stores chat history in SQLite and attachments on disk. Browse it offline in a read-only, Telegram-style phone frame. No bot token, hosted services, or cloud deployment.

## Viewer preview

Screenshot of the local viewer with fictional messages.

![Telegram-style archive viewer showing a fictional group chat about a weekend hike](docs/viewer-preview.png)

## Setup (Linux, Python 3.11+)

Get your Telegram API ID and hash under **API development tools** at <https://my.telegram.org/>. Enter credentials, phone number, login code, and any two-step verification password at the local prompt, not in chat.

```bash
cd ~/git/telegram-local-backup
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python archive.py login
.venv/bin/python archive.py sync
.venv/bin/python archive.py serve
```

Open <http://127.0.0.1:8765/>. The viewer works during sync and only listens on loopback. Leave it running while browsing. Messages show in chronological order per page, with links to older messages. Photos preview inline; other saved files download. The first sync can take a while and use significant disk space. Interrupted syncs resume on the next run.

## Hourly sync

Run this after a successful login. If the repo lives somewhere else, update `ExecStart` in `telegram-backup.service` before copying it.

```bash
mkdir -p ~/.config/systemd/user
cp telegram-backup.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now telegram-backup.timer
systemctl --user list-timers telegram-backup.timer
```

Logs: `journalctl --user -u telegram-backup.service`. The timer runs when the user systemd manager is up; for unattended runs while logged out, enable lingering with `loginctl enable-linger "$USER"`. Missed runs catch up when the timer starts again.

## Scope and privacy

- Backs up cloud chat history visible to the account, including archived dialogs. This is a browsable archive, not a Telegram restore tool. Secret chats and messages already gone from Telegram are not available. Expiring photo/document attachments are skipped; unsupported message types may appear as placeholders.
- Sync appends new messages. It does not refresh old edits or remove messages deleted on Telegram after backup.
- `data/` is private and git-ignored, not encrypted. `account.session` can authorize access to your Telegram account. Never share or commit it. Keep the viewer on loopback; it has no login screen.
- For a second backup copy, stop the timer and wait for any active sync to finish. Copy `data/archive.sqlite3` and `data/media/` together to encrypted storage. Do not copy the Telegram session or `api.json` unless you explicitly need the credentials on another trusted machine. Restart the timer afterward.

Run `.venv/bin/python check.py` for the local fixture check. No Telegram connection needed.

## License

[GNU General Public License v3.0 only](LICENSE) (`GPL-3.0-only`).
