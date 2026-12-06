import uvicorn

from . import config

if __name__ == "__main__":
    print(f"\n  Infinity Content OS  ->  http://{config.HOST}:{config.PORT}\n")
    uvicorn.run("backend.app.main:app", host=config.HOST, port=config.PORT, log_level="warning")
