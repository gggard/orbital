"""A Python web app (issue #361) for the e2e tests: FastAPI, served by uvicorn.

Started from the repository root with
    uvicorn --app-dir e2e/fixtures/python-fastapi main:app --host 0.0.0.0 --port $PORT
its dependencies (fastapi, uvicorn) come from the root's uv.lock: Orbital
looks for a python app's dependency file at the repository root. GET / says
what the platform gave the app.
"""

import os
import tomllib

from fastapi import FastAPI

app = FastAPI(root_path=os.environ.get("ORBITAL_BASE_PATH", ""))


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/")
def index() -> dict:
    secrets_file = os.environ.get("ORBITAL_SECRETS_FILE")
    secrets = {}
    if secrets_file:
        with open(secrets_file, "rb") as f:
            secrets = tomllib.load(f)
    return {
        "app": "orbital-e2e-python-fastapi",
        "port": os.environ.get("PORT"),
        "base_path": os.environ.get("ORBITAL_BASE_PATH", ""),
        "secret_keys": sorted(secrets),
        "uid": os.getuid(),
    }
