"""Run with .venv/bin/python check.py; no Telegram login or network needed."""
import asyncio
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

from telethon.tl.types import Document, DocumentAttributeFilename, Message, MessageMediaDocument, PeerUser

from archive import media_path, open_archive, save_chat


class TelegramFixture:
    fail = True
    starts = []

    async def iter_messages(self, entity, *, min_id, reverse):
        assert reverse
        self.starts.append(min_id)
        now = datetime.now(UTC)
        for i in range(min_id + 1, 103):
            message = Message(i, PeerUser(1), date=now, message=f'<script>{i}</script>', out=True)
            if i == 2:
                document = Document(2, 0, b'', now, 'text/html', 3, 1,
                                    [DocumentAttributeFilename('../unsafe.html')])
                message.media = MessageMediaDocument(document=document)
            yield message

    async def download_media(self, message, *, file):
        file.write(b'abc')
        if self.fail:
            raise OSError('interrupted')
        return file


with TemporaryDirectory() as root:
    data = Path(root)
    chat = SimpleNamespace(id=-10, name='<group>', input_entity=None)
    client = TelegramFixture()
    with closing(open_archive(data)) as db:
        try:
            asyncio.run(save_chat(db, data, client, chat))
        except OSError:
            assert db.execute('SELECT MAX(id) FROM messages').fetchone()[0] == 1
            assert not list(data.rglob('*.part')) and not media_path(data, -10, 2).exists()
        else:
            raise AssertionError('failed download should stop sync')
        client.fail = False
        asyncio.run(save_chat(db, data, client, chat))
        asyncio.run(save_chat(db, data, client, chat))
        assert client.starts == [0, 1, 102]
        assert db.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 102

    with subprocess.Popen([sys.executable, '-c',
                           'from pathlib import Path; from viewer import serve; '
                           'import sys; serve(Path(sys.argv[1]), 0)', root],
                          cwd=Path(__file__).resolve().parent, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as server:
        try:
            base = server.stdout.readline().strip().removeprefix('Open ')
            with urlopen(base, timeout=5) as response:
                assert b'&lt;group&gt;' in response.read()
            with urlopen(base + 'chat/-10', timeout=5) as response:
                html = response.read()
                assert b'?before=3' in html and b'<script>' not in html
                assert html.index(b'&lt;script&gt;3&lt;') < html.index(b'&lt;script&gt;102&lt;')
            with urlopen(base + 'chat/-10?before=3', timeout=5) as response:
                assert b'&lt;script&gt;1&lt;' in response.read()
            with urlopen(base + 'media/-10/2?inline=1', timeout=5) as response:
                assert response.headers['Content-Type'] == 'application/octet-stream'
                assert response.headers['Content-Disposition'] == "attachment; filename*=UTF-8''unsafe.html"
                assert response.read() == b'abc'
            try:
                urlopen(base + 'api.json', timeout=5)
            except HTTPError as exc:
                assert exc.code == 404
            else:
                raise AssertionError('private files must not be served')
        finally:
            server.terminate()
print('Archive resume, pagination, HTML escaping, and safe downloads passed.')
