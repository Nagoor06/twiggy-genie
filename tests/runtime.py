"""Run a real HTTP server on an ephemeral port and a fresh SQLite database."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx


@contextmanager
def running(**overrides):
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as directory:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {**os.environ, "TWIGGY_DB": str(Path(directory) / "test.db"),
               "TWIGGY_SECURE": "0", "GENIE_API_KEY": "", "TWIGGY_FAST_STREAM": "1", **overrides}
        # Never run test accounts or orders against a configured production database.
        env["TWIGGY_DATABASE_URL"] = os.getenv("TWIGGY_TEST_POSTGRES_URL", "")
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port),
                                 "--log-level", "error"], cwd=root, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=20) as client:
                for _ in range(200):
                    if proc.poll() is not None:
                        raise RuntimeError(proc.stderr.read())
                    try:
                        if client.get("/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        time.sleep(0.05)
                else:
                    raise RuntimeError("Server did not start")
                yield client
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stderr.close()


def token(client, **profile):
    result = client.post("/api/eval/token", json=profile)
    result.raise_for_status()
    return {"Authorization": "Bearer " + result.json()["token"]}


def chat(client, headers, prompt):
    response = client.post("/api/chat", headers=headers, json={"message": prompt})
    response.raise_for_status()
    calls, reply = [], ""
    for block in response.text.strip().split("\n\n"):
        event, data = block.splitlines()
        content = json.loads(data.removeprefix("data: "))
        if event == "event: tool":
            calls.append(content["name"])
        elif event == "event: delta":
            reply += content["text"]
        elif event == "event: done":
            if reply != content["text"]:
                raise AssertionError("Streamed reply does not match final result")
            return content, calls
    raise AssertionError("Incomplete response: " + response.text[-300:])
