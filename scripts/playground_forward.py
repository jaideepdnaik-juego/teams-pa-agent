"""Dev only: inside the bot container, forward 127.0.0.1:<port> to the Agents Playground on the host.

The Playground tells the bot to reply to http://localhost:56150, which inside Docker is the container
itself. Run this next to the bot (see docs/SETUP.md, "Local demo without Teams").
"""
import asyncio
import sys

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 56150


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    finally:
        w.close()


async def handle(cr, cw):
    try:
        ur, uw = await asyncio.open_connection("host.docker.internal", PORT)
    except OSError:
        cw.close()
        return
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw), return_exceptions=True)


async def main():
    server = await asyncio.start_server(handle, "127.0.0.1", PORT)
    async with server:
        await server.serve_forever()


asyncio.run(main())
