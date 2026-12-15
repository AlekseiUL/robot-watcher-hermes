"""In-memory protocol test. No sockets, device, pairing record or real images."""
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from multidict import CIMultiDict

from one_update import Once, web


class UpdateTest(unittest.IsolatedAsyncioTestCase):
    async def test_once(self):
        cfg = dict(host="192.0.2.8", port=8080, pair="p"*40,
                   device=hashlib.sha256(b"test").hexdigest())
        data = bytes(range(256))
        service = Once(cfg, data, "a"*64)
        report = dict(application=dict(name="xiaozhi", version="1.8.5", elf_sha256="a"*64),
                      ota=dict(label="ota_0"), flash_size=33554432,
                      partition_table=[dict(label="ota_"+str(i), type=0, size=0xc00000,
                                            address=0x200000 + i*0xc00000) for i in range(2)])
        req = SimpleNamespace(remote="192.0.2.9", headers=CIMultiDict({"Device-Id": "test"}),
                              method="POST", query_string="", read=AsyncMock())
        async def reply():
            req.read.return_value = json.dumps(report).encode()
            return json.loads((await service.ota(req)).body)
        req.headers["Origin"] = "test"
        with self.assertRaises(web.HTTPForbidden):
            await reply()
        del req.headers["Origin"]
        req.headers.add("device-id", "test")
        with self.assertRaises(web.HTTPForbidden):
            await reply()
        req.headers.clear()
        req.headers["Device-Id"] = "test"
        report["ota"]["label"] = "ota_1"
        self.assertNotIn("firmware", await reply())
        report["ota"]["label"] = "ota_0"
        first = await reply()
        self.assertEqual(first["firmware"], {"version":"1.8.6",
            "url": "http://192.0.2.8:8080"+service.path})
        self.assertEqual(first["websocket"], (await reply())["websocket"])
        self.assertNotIn("firmware", await reply())
        req.remote = "192.0.2.10"
        with self.assertRaises(web.HTTPForbidden):
            await service.image(req)
        req.remote = "192.0.2.9"
        with patch.object(web, "StreamResponse", return_value=AsyncMock()) as output:
            await service.image(req)
            output.return_value.write.assert_awaited_once_with(data)
        with self.assertRaises(web.HTTPForbidden):
            await service.image(req)
        report["application"].update(version="1.8.6", elf_sha256=service.current)
        report["ota"]["label"] = "ota_1"
        self.assertNotIn("firmware", await reply())
        self.assertTrue(service.done.is_set())


if __name__ == "__main__":
    unittest.main()
