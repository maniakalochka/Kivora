import uvicorn

from kivora.api import app

if __name__ == "__main__":
    uvicorn.run(app, access_log=False)
