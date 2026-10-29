"""Start the edge HTTP service using HOST, PORT, and camera settings."""

import sys

import uvicorn
from loguru import logger

from edge_node.api import create_app
from edge_node.config import Settings


def main() -> None:
    logger.remove()
    logger.add(sys.stderr, serialize=True)
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
