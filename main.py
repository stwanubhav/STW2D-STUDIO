"""Launch STW 2D Studio."""
import uvicorn

from studio import config

if __name__ == "__main__":
    print(f"\n  STW 2D Studio running at http://{config.HOST}:{config.PORT}\n", flush=True)
    uvicorn.run("studio.server:app", host=config.HOST, port=config.PORT, log_level="warning")
