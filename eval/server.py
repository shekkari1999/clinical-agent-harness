"""A fresh FHIR server per run. Orders persist on the server, so runs must not share one."""

import subprocess
import time
from contextlib import contextmanager

import requests

API_BASE = "http://localhost:8080/fhir/"
NAME = "medagent-eval"
IMAGE = "medagentbench-native"  # built from fhir/Containerfile
BOOT_TIMEOUT = 180  # seconds; a normal boot takes about 20


def podman(*args, check=True):
    return subprocess.run(["podman", *args], check=check, capture_output=True, text=True)


def count(resource):
    url = f"{API_BASE}{resource}?_summary=count"
    return requests.get(url, timeout=60).json()["total"]


def delete_order(order):
    url = f"{API_BASE}{order['resourceType']}/{order['id']}"
    requests.delete(url, timeout=60).raise_for_status()


@contextmanager
def fresh_server():
    podman("rm", "-f", "-i", NAME)
    # Like vendor/medagentbenchv2/bin/run_emr.sh, with more heap (theirs is 1 GB). Fails if port 8080 is taken.
    podman(
        "run", "-d", "--rm", "--name", NAME,
        "-e", "JAVA_TOOL_OPTIONS=-XX:+UseSerialGC -Xms256m -Xmx3g",
        "-p", "8080:8080", IMAGE,
    )
    try:
        wait_until_ready()
        assert count("Patient") > 0, "FHIR server has no patients"
        assert count("ServiceRequest") == 0, "FHIR server is not fresh: it already has orders"
        yield
    finally:
        podman("rm", "-f", "-i", NAME, check=False)


def wait_until_ready():
    deadline = time.time() + BOOT_TIMEOUT
    while time.time() < deadline:
        try:
            if requests.get(f"{API_BASE}metadata", timeout=5).ok:
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    logs = podman("logs", "--tail", "20", NAME, check=False)
    raise TimeoutError(f"FHIR server not ready after {BOOT_TIMEOUT}s\n{logs.stdout}{logs.stderr}")
