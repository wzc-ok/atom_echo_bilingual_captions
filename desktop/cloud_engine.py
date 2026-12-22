"""Drive a duplex WebSocket from the session worker while capture runs independently."""

import asyncio

from websockets.asyncio.client import connect

from .audio import RATE
from .cloud_config import cloud_terms
from .cloud_protocols import Doubao, Qwen, Qwen35, SubtitlePairs
from .i18n import message
from .translation import DEFAULT_DIRECTION, normalize_direction


class CloudEngine:
    def __init__(self, backend, caption, notify, credentials, *, terms=None, direction=DEFAULT_DIRECTION):
        self.backend, self.caption, self.notify = backend, caption, notify
        self.credentials = credentials
        self.direction = normalize_direction(direction)
        self.terms = cloud_terms(self.direction) if terms is None else terms
        self.runner = asyncio.Runner()
        self.ws = None
        self.receiver = None

    def open(self):
        self.notify(message("backend_connecting", backend=self.backend))
        self.runner.run(self._connect())

    async def _connect(self):
        self.pairs = SubtitlePairs(self.caption, independent_drafts=True, direction=self.direction)
        protocol = {"doubao": Doubao, "qwen": Qwen, "qwen35": Qwen35}[self.backend]
        self.protocol = protocol(self.pairs, self.terms, self.credentials, direction=self.direction)
        self.samples = 0
        async with asyncio.timeout(12):
            self.ws = await connect(self.protocol.url, additional_headers=self.protocol.headers,
                                    open_timeout=8, close_timeout=2, compression=None)
            await self.protocol.start(self.ws)
        self.receiver = asyncio.create_task(self._receive())

    async def _receive(self):
        while True:
            if self.protocol.receive(await self.ws.recv()):
                self.pairs.finish()
                return

    def check(self):
        if self.receiver is None:
            return
        # Also service the socket when a backlog of captured frames is ready.
        self.runner.run(asyncio.sleep(0))
        if self.receiver.done():
            self.receiver.result()
            raise RuntimeError("云端提前结束了字幕会话")

    def wait_frame(self, frames, timeout):
        # Leave the WebSocket receiver running while waiting for the microphone.
        return self.runner.run(asyncio.to_thread(frames.get, timeout=timeout))

    def feed(self, pos, pcm):
        if self.ws is None:
            self.open()
        if self.samples == 0:
            self.pairs.origin = pos / RATE
        self.samples += len(pcm) // 2
        self.pairs.audio_ms = round(self.samples * 1000 / RATE)
        self.runner.run(asyncio.wait_for(self.ws.send(self.protocol.audio(pcm)), timeout=5))

    def boundary(self):
        if self.ws is not None:
            self.runner.run(self._finish())

    async def _finish(self):
        try:
            if self.samples:
                async with asyncio.timeout(12):
                    await self.ws.send(self.protocol.finish())
                    await self.receiver
        except TimeoutError as exc:
            raise RuntimeError("等待云端字幕定稿超时") from exc
        finally:
            await self._disconnect()

    async def _disconnect(self):
        if self.receiver is not None:
            self.receiver.cancel()
            await asyncio.gather(self.receiver, return_exceptions=True)
            self.receiver = None
        if self.ws is not None:
            await self.ws.close()
            self.ws = None

    def close(self):
        try:
            self.runner.run(self._disconnect())
        finally:
            self.runner.close()
