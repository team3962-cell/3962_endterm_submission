"""python -m access_layer.bridge : start the bridge and print the wallet page URL (with token)."""
import asyncio
import logging

from .server import BridgeServer


async def _main() -> None:
    logging.basicConfig(level=logging.INFO)
    srv = BridgeServer()
    await srv.start()
    print(f"Bridge listening on ws://{srv.host}:{srv.port}")
    print(f"Open the wallet page: {srv.page_url()}")
    try:
        await asyncio.Future()
    finally:
        await srv.stop()


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        pass
