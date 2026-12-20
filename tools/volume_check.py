"""Exercise two network-isolated containers sharing a fresh anonymous volume."""

import subprocess
import sys

WRITE = """
from pathlib import Path
from fastapi.testclient import TestClient
from autolink.api import app
from autolink.session_replay import EXAMPLE
with TestClient(app) as client:
    assert app.version=="0.5.4"
    assert client.get("/health").json()["mode"]=="replay"
    assert client.get("/sessions").json()==[]
    a=client.post("/sessions/messages",json={"text":EXAMPLE}).json()
    assert a["status"]=="recommended" and a["model_calls"]==0
    assert client.post("/sessions/"+a["session_id"]+"/confirm",json={"revision":1,"option_id":a["best_id"]}).is_success
    assert Path("/data/sessions.sqlite").is_file()
"""
READ = """
from fastapi.testclient import TestClient
from autolink.api import app
with TestClient(app) as client:
    assert client.get("/ready").is_success
    [session]=client.get("/sessions").json()
    sid=session["session_id"]
    [a]=client.get("/sessions/"+sid+"/history").json()
    [trip]=client.get("/trips").json()
    assert sid==a["session_id"]==trip["session_id"]
    assert a["revision"]==trip["revision"]==1
    assert a["best_id"]==trip["route"]["id"]
    assert a["execution"]["source"]=="probe-01"
    assert len(a["execution"]["steps"])==7
    assert client.get("/sessions/"+sid+"/map?revision=1").json()[a["best_id"]]["points"]
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def main(image):
    common = [
        "--pull=never",
        "--network=none",
        "-e",
        "AUTOLINK_MODE=replay",
        "-e",
        "AUTOLINK_DB=/data/sessions.sqlite",
    ]
    owner = docker("create", *common, "--volume", "/data", image, "python", "-c", WRITE)
    try:
        docker("start", "-a", owner)
        if docker("inspect", "-f", "{{.State.ExitCode}}", owner) != "0":
            raise SystemExit("write failed")
        docker(
            "run", "--rm", *common, "--volumes-from", owner, image, "python", "-c", READ
        )
    finally:
        # Only the newly created test container and its own anonymous volume.
        docker("rm", "-v", owner)
    print("PASS 2 containers / 1 temporary volume: history, trip, trace and geometry")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "autolink-phase54-autolink")
