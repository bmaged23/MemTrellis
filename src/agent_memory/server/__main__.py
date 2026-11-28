"""``python -m agent_memory.server`` - starts one worker."""

import logging
import os
import sys

from agent_memory.server.config import ConfigError, Settings


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = Settings.from_env(os.environ)
        import uvicorn

        from agent_memory.server.app import create_app

        app = create_app(settings)
    except (ConfigError, OSError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    uvicorn.run(app, host=os.environ.get("MEMTRELLIS_HOST", "127.0.0.1"),
                port=int(os.environ.get("MEMTRELLIS_PORT", "8000")), workers=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
