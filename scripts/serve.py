import uvicorn

from stream_filter.config import load_config
from stream_filter.server.app import create_app

if __name__ == "__main__":
    config = load_config()
    uvicorn.run(
        create_app(config),
        host=config["service"]["host"],
        port=config["service"]["port"],
        log_level="info",
        proxy_headers=False,
    )
