import asyncio

from . import envfile

envfile.load()

from .server import _main  # noqa: E402  (settings must be loaded first)

asyncio.run(_main())
