#!/usr/bin/env python3
import argparse
import asyncio
from contextlib import closing
import fcntl
from getpass import getpass
import json
import os
from pathlib import Path
import sqlite3
import sys

DATA = Path(__file__).resolve().parent / 'data'
SCHEMA = '''
CREATE TABLE IF NOT EXISTS chats (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    chat_id INTEGER NOT NULL, id INTEGER NOT NULL, sent_at TEXT NOT NULL,
    sender TEXT NOT NULL, outgoing INTEGER NOT NULL, body TEXT NOT NULL,
    filename TEXT, mime TEXT, saved INTEGER NOT NULL,
    PRIMARY KEY (chat_id, id)
) WITHOUT ROWID;
'''


def open_archive(data, *, read_only=False):
    path = data / 'archive.sqlite3'
    if read_only:
        db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    else:
        db = sqlite3.connect(path)
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    return db


def media_path(data, chat_id, message_id):
    return data / 'media' / str(chat_id) / str(message_id)


async def save_chat(db, data, client, dialog):
    from telethon import utils
    from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto

    chat_id = dialog.id
    with db:
        db.execute('INSERT INTO chats VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET title=excluded.title',
                   (chat_id, dialog.name or str(chat_id)))
    last_id = db.execute('SELECT COALESCE(MAX(id), 0) FROM messages WHERE chat_id = ?',
                         (chat_id,)).fetchone()[0]
    # ponytail: append-only; reconcile old IDs if edit tracking becomes necessary.
    async for message in client.iter_messages(dialog.input_entity, min_id=last_id, reverse=True):
        body = message.message or (type(message.action).__name__ if message.action else '')
        sender = 'You' if message.out else utils.get_display_name(message.sender) or str(message.sender_id or '')
        filename = mime = None
        saved = False
        if isinstance(message.media, (MessageMediaPhoto, MessageMediaDocument)):
            if getattr(message.media, 'ttl_seconds', None):
                body = body or '[Expiring attachment not saved]'
            elif file := message.file:
                filename = file.name or ('attachment' + (file.ext or ''))
                mime = file.mime_type
                path = media_path(data, chat_id, message.id)
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix('.part')
                try:
                    with temporary.open('wb') as stream:
                        result = await client.download_media(message, file=stream)
                        if result is not None:
                            stream.flush()
                            os.fsync(stream.fileno())
                    if result is not None:
                        temporary.replace(path)
                        saved = True
                finally:
                    temporary.unlink(missing_ok=True)
        if message.media and not body and not filename:
            body = '[' + type(message.media).__name__.removeprefix('MessageMedia') + ']'
        # Advance checkpoint only after attachment succeeds or Telegram reports no file.
        with db:
            db.execute('INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (chat_id, message.id, message.date.isoformat(), sender, bool(message.out),
                        body, filename, mime, saved))


async def run(mode):
    from telethon import TelegramClient, errors

    config = DATA / 'api.json'
    if config.exists():
        api = json.loads(config.read_text())
    elif mode == 'login':
        api = {'api_id': int(input('Telegram API ID: ')), 'api_hash': getpass('Telegram API hash: ').strip()}
        if api['api_id'] <= 0 or not api['api_hash']:
            raise ValueError('API ID and hash required')
    else:
        raise ValueError('Run login first.')

    client = TelegramClient(str(DATA / 'account'), api['api_id'], api['api_hash'], receive_updates=False)
    try:
        if mode == 'login':
            await client.start(phone=lambda: getpass('Telegram phone number (with country code): '))
        else:
            await client.connect()
        account = await client.get_me()
        if account is None or account.bot:
            raise ValueError('Run login with a Telegram user account.')
        if config.exists() and api['user_id'] != account.id:
            raise ValueError('This archive belongs to a different Telegram account.')
        if mode == 'login':
            if not config.exists():
                api['user_id'] = account.id
                temporary = config.with_suffix('.tmp')
                temporary.write_text(json.dumps(api))
                temporary.replace(config)
            print('Login saved. Run sync to start backing up.')
            return 0
        failures = 0
        with closing(open_archive(DATA)) as db:
            async for dialog in client.iter_dialogs():
                try:
                    await save_chat(db, DATA, client, dialog)
                except errors.FloodWaitError:
                    raise  # Let next scheduled run resume rather than sending more requests.
                except errors.RPCError as exc:
                    failures += 1
                    print(f'Chat {dialog.id} failed: {exc}', file=sys.stderr)
        print(f'Sync finished: {failures} chats failed.')
        return int(failures > 0)
    finally:
        await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description='Back up a Telegram account locally.')
    parser.add_argument('command', choices=['login', 'sync', 'serve'])
    parser.add_argument('--port', type=int, default=8765, help='Local viewer port (serve only)')
    args = parser.parse_args()
    os.umask(0o077)
    DATA.mkdir(mode=0o700, exist_ok=True)
    DATA.chmod(0o700)
    if args.command == 'serve':
        from viewer import serve
        serve(DATA, args.port)
        return 0
    with (DATA / 'sync.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Login or sync already running.', file=sys.stderr)
            return 1
        return asyncio.run(run(args.command))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        sys.exit(f'{type(exc).__name__}: {exc}')
