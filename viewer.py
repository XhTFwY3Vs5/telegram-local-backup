from contextlib import closing
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from shutil import copyfileobj
from urllib.parse import parse_qs, quote, urlsplit

from archive import media_path, open_archive

PAGE_SIZE = 100
INLINE_IMAGES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/avif'}
STYLE = '''
:root { color-scheme: dark; font: 16px system-ui, sans-serif; background: #10161d; color: #edf5ff; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100dvh; display: grid; place-items: center; }
a { color: #a8d8ff; }
a:focus-visible { outline: 2px solid #fff; outline-offset: 2px; }
.phone { width: min(100%, 460px); height: min(860px, 96dvh); border: 9px solid #2d3744;
         border-radius: 36px; overflow: hidden; display: flex; flex-direction: column;
         background: #172330; box-shadow: 0 20px 65px #0008; }
header { padding: 10px 18px; background: #223247; overflow-wrap: anywhere; }
.status { display: flex; align-items: center; justify-content: space-between; font-size: .8rem; }
.status::before { content: ''; width: 54px; height: 5px; border-radius: 10px; background: #10161d; }
h1 { font-size: 1.15rem; margin: 12px 0 4px; }
main { overflow: auto; flex: 1; padding: 12px; }
.chat, nav a { display: flex; gap: 12px; align-items: center; text-decoration: none; padding: 12px;
              overflow-wrap: anywhere; }
.chat { border-bottom: 1px solid #ffffff21; }
.chat:hover, nav a:hover { background: #223247; }
.avatar { flex: 0 0 42px; height: 42px; display: grid; place-items: center; border-radius: 50%;
          background: #245678; color: white; }
.bubble { max-width: 86%; width: fit-content; background: #25374a; border-radius: 14px 14px 14px 4px;
          padding: 8px 11px; margin: 7px 0; overflow-wrap: anywhere; }
.out { margin-left: auto; background: #204e71; border-radius: 14px 14px 4px 14px; }
.sender { display: block; color: #a8d8ff; font-size: .8rem; }
.body { white-space: pre-wrap; margin: 4px 0; }
img { display: block; max-width: 100%; max-height: 280px; border-radius: 6px; }
time { display: block; color: #bdcfe2; text-align: right; font-size: .73rem; }
nav { display: flex; justify-content: space-between; gap: 8px; }
footer { background: #223247; height: 19px; display: grid; place-items: center; }
footer::after { content: ''; width: 86px; height: 4px; background: #b9cddd; border-radius: 6px; }
@media (max-width: 480px) { .phone { height: 100dvh; border: 0; border-radius: 0; } }
'''


def page(title, body, *, chat=False):
    back = '<a href="/">Back to chats</a>' if chat else ''
    return f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Telegram archive</title><style>{STYLE}</style>
<div class="phone"><header><div class="status">Telegram · Offline archive</div>
<h1>{escape(title)}</h1>{back}</header><main>{body}</main><footer></footer></div></html>'''


def chat_list(db):
    chats = db.execute('''SELECT id, title FROM chats ORDER BY (
        SELECT sent_at FROM messages WHERE chat_id = chats.id ORDER BY id DESC LIMIT 1
    ) DESC, title COLLATE NOCASE''')
    return ''.join(
        f'<a class="chat" href="/chat/{c["id"]}"><span class="avatar" aria-hidden="true">'
        f'{escape(c["title"][:1].upper())}</span>{escape(c["title"])}</a>' for c in chats
    ) or '<p>No chats backed up yet.</p>'


def bubble(row):
    attachment = ''
    if row['filename']:
        filename = escape(row['filename'])
        url = f'/media/{row["chat_id"]}/{row["id"]}'
        if row['saved']:
            if row['mime'] in INLINE_IMAGES:
                attachment = f'<img src="{url}?inline=1" alt="{filename}" loading="lazy">'
            attachment += f'<a href="{url}">{filename}</a>'
        else:
            attachment = f'<span>Unavailable: {filename}</span>'
    sent = datetime.fromisoformat(row['sent_at']).astimezone()
    text = f'<p class="body">{escape(row["body"])}</p>' if row['body'] else ''
    direction = ' out' if row['outgoing'] else ''
    return (f'<article class="bubble{direction}"><strong class="sender">{escape(row["sender"])}</strong>'
            f'{text}{attachment}<time datetime="{sent.isoformat()}">{sent:%Y-%m-%d %H:%M}</time></article>')


def chat_page(db, chat_id, raw_before):
    chat = db.execute('SELECT title FROM chats WHERE id = ?', (chat_id,)).fetchone()
    if chat is None:
        return None
    before = int(raw_before) if re.fullmatch(r'[0-9]{1,10}', raw_before) else 2**63 - 1
    rows = db.execute('SELECT * FROM messages WHERE chat_id = ? AND id < ? ORDER BY id DESC LIMIT ?',
                      (chat_id, before, PAGE_SIZE + 1)).fetchall()
    url = f'/chat/{chat_id}'
    links = []
    if len(rows) > PAGE_SIZE:
        rows.pop()
        links.append(f'<a href="{url}?before={rows[-1]["id"]}">Older messages</a>')
    if before < 2**63 - 1:
        links.append(f'<a href="{url}">Latest messages</a>')
    nav = '<nav aria-label="Message pages">' + ''.join(links) + '</nav>' if links else ''
    body = ''.join(map(bubble, reversed(rows))) or '<p>No messages on this page.</p>'
    return page(chat['title'], nav + body, chat=True)


def serve(data, port):
    class Handler(BaseHTTPRequestHandler):
        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            super().end_headers()

        def do_GET(self):
            # Reject DNS rebinding and requests from webpages on other origins.
            if (self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}'
                    or self.headers.get('Sec-Fetch-Site') == 'cross-site'):
                return self.send_error(403)
            try:
                url = urlsplit(self.path)
            except ValueError:
                return self.send_error(400)
            params = parse_qs(url.query)
            if not (data / 'archive.sqlite3').is_file():
                if url.path != '/':
                    return self.send_error(404)
                return self.html(page('Chats', '<p>Run <code>archive.py sync</code> to build the archive.</p>'))
            with closing(open_archive(data, read_only=True)) as db:
                if url.path == '/':
                    return self.html(page('Chats', chat_list(db)))
                if m := re.fullmatch(r'/chat/(-?[0-9]{1,18})', url.path):
                    result = chat_page(db, int(m[1]), params.get('before', [''])[0])
                    return self.html(result) if result is not None else self.send_error(404)
                if m := re.fullmatch(r'/media/(-?[0-9]{1,18})/([0-9]{1,10})', url.path):
                    return self.attachment(db, int(m[1]), int(m[2]), params.get('inline') == ['1'])
            return self.send_error(404)

        def html(self, content):
            body = content.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def attachment(self, db, chat_id, message_id, inline):
            row = db.execute('SELECT filename, mime FROM messages WHERE chat_id = ? AND id = ? AND saved = 1',
                             (chat_id, message_id)).fetchone()
            if row is None:
                return self.send_error(404)
            path = media_path(data, chat_id, message_id)
            try:
                stream = path.open('rb')
            except FileNotFoundError:
                return self.send_error(404)
            with stream:
                self.send_response(200)
                self.send_header('Content-Length', str(path.stat().st_size))
                if inline and row['mime'] in INLINE_IMAGES:
                    self.send_header('Content-Type', row['mime'])
                else:
                    self.send_header('Content-Type', 'application/octet-stream')
                    filename = row['filename'].replace('\\', '/').rsplit('/', 1)[-1] or 'attachment'
                    self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote(filename, safe=''))
                self.end_headers()
                copyfileobj(stream, self.wfile)

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        print(f'Open http://127.0.0.1:{server.server_port}/', flush=True)
        server.serve_forever()
