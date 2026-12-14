"""Offer one verified 1.8.6 application to the paired 1.8.5 board."""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import secrets
import sys

from aiohttp import web
import verify

BRIDGE = Path(__file__).resolve().parents[1] / "bridge"
sys.path[:0] = [str(BRIDGE), str(BRIDGE / "watcher_voice")]
from watcher_voice.direct_voice import Service
from watcher_voice.pairing import read_config


class Once(Service):
    def __init__(self, cfg, app, previous):
        super().__init__(cfg, None)
        self.data = app
        self.previous = previous
        self.current = app[176:208].hex()
        self.peer = None
        self.used = False
        self.done = asyncio.Event()
        self.path = "/v1/update/" + secrets.token_urlsafe(30)
        self.app.router.add_get(self.path, self.image, allow_head=False)

    async def voice(self, request):
        raise web.HTTPServiceUnavailable()

    def matches(self, report, old):
        app = report["application"]
        slots = [(p["label"], p["address"], p["size"])
                 for p in report["partition_table"] if p["type"] == 0]
        return (report["flash_size"] == 32 * 1024 * 1024 and app["name"] == "xiaozhi"
                and app["version"] == ("1.8.5" if old else "1.8.6")
                and app["elf_sha256"] == (self.previous if old else self.current)
                and slots == [("ota_0", 0x200000, verify.APP_SPAN),
                              ("ota_1", 0xe00000, verify.APP_SPAN)]
                and report["ota"]["label"] == ("ota_0" if old else "ota_1"))

    async def ota(self, request):
        response = await super().ota(request)
        if request.method != "POST" or request.query_string:
            return response
        try:
            report = json.loads(await request.read())
            if self.used and self.matches(report, False):
                self.done.set()
            elif not self.peer and self.matches(report, True) and not self.active:
                self.peer = request.remote
                info = json.loads(response.body)
                url = "http://{host}:{port}".format(**self.cfg) + self.path
                info["firmware"] = dict(version="1.8.6", url=url)
                print("Offered once to the paired 1.8.5 application.", flush=True)
                return web.json_response(info, headers={"Cache-Control": "no-store"})
        except (ValueError, TypeError, KeyError, RecursionError):
            pass
        return response

    async def image(self, request):
        if (not self.peer or self.used or self.peer != request.remote
                or request.headers.get("Origin") or request.query_string):
            raise web.HTTPForbidden()
        self.used = True
        reply = web.StreamResponse(headers={"Cache-Control": "no-store",
            "Content-Type": "application/octet-stream", "Content-Length": str(len(self.data))})
        await reply.prepare(request)
        for i in range(0, len(self.data), 16384):
            await reply.write(self.data[i:i+16384])
            await asyncio.sleep(.006)
        await reply.write_eof()
        print("Image served. Waiting for the new boot report.", flush=True)
        return reply


async def serve():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", required=True, type=Path)
    args = parser.parse_args()
    backup = args.backup.absolute()
    verify.check(sys.stdin.isatty() and sys.stdout.isatty(), "use a private terminal")
    os.chdir(Path(os.environ.get("WATCHER_BUILD_DIR", verify.ROOT / ".build")) / "xiaozhi")
    verify.sources()
    data = verify.build()
    previous = verify.backup(backup)
    verify.check(previous != data[176:208].hex(), "same ELF")
    service = Once(read_config(), data, previous)
    if input("Type UPDATE to offer 1.8.6 to the paired device once: ") != "UPDATE":
        raise SystemExit("Cancelled before opening the listener.")
    runner = web.AppRunner(service.app, access_log=None, shutdown_timeout=4)
    try:
        await runner.setup()
        await web.TCPSite(runner, service.cfg["host"], service.cfg["port"]).start()
        print("Ready for one restart. Keep power stable during installation.", flush=True)
        try:
            await asyncio.wait_for(service.done.wait(), 200)
        except asyncio.TimeoutError:
            raise SystemExit("No verified new boot. Inspect the device before another attempt.")
        print("Matched 1.8.6 in ota_1. Verify OTA state validated separately.", flush=True)
        await asyncio.sleep(1)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    asyncio.run(serve())
