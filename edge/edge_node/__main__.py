"""Start the edge HTTP service using HOST, PORT, and camera settings."""

import sys

import uvicorn
from loguru import logger

from edge_node.api import create_app
from edge_node.config import Settings


def main() -> None:
    logger.remove()
    logger.add(sys.stderr, serialize=True, diagnose=False, backtrace=False)
    settings = Settings()
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        workers=1,
        timeout_keep_alive=5,
        timeout_graceful_shutdown=int(settings.camera_timeout_s) + 5,
    )


if __name__ == "__main__":
    main()
