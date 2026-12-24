"""Exercise the resolved recovery entrypoint without a Docker daemon."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


with open(sys.argv[1]) as config_file:
    config = json.load(config_file)
script = config["services"]["qbittorrent-recovery"]["entrypoint"][2].replace("$$", "$")
subprocess.run(["sh", "-n"], input=script, text=True, check=True)

fake_docker = """#!/bin/sh
case "$1" in
    inspect)
        case "$3" in
            *State.Health*) printf '%s\n' "$VPN_HEALTH" ;;
            '{{.Id}}') echo vpn-id ;;
            *State.Error*) printf 'qbit-id|container:%s|%s|%s\n' "$NETWORK_ID" "$TORRENT_STATE" "$TORRENT_ERROR" ;;
            *) exit 1 ;;
        esac
        ;;
    start|restart) printf '%s\n' "$*" >> "$CALLS" ;;
    *) exit 1 ;;
esac
"""

fake_sleep = """
sleep_count=0
sleep() {
    sleep_count=$((sleep_count + 1))
    if [ "$RECONNECT" = yes ] && [ "$sleep_count" -eq 1 ]; then
        echo second > "$VPN_UP_MARKER_FILE"
    fi
    if [ "$sleep_count" -eq 4 ]; then
        exit 0
    fi
}
"""

startup_error = "cannot join network of a non running container: vpn-id"
cases = [
    ("retry the failed start", "exited", startup_error, "vpn-id", "healthy", "no", "start qbit-id"),
    ("preserve a deliberate stop", "exited", "", "vpn-id", "healthy", "yes", ""),
    ("preserve other startup errors", "exited", "permission denied", "vpn-id", "healthy", "no", ""),
    ("skip the stale namespace", "exited", startup_error, "old-id", "healthy", "no", ""),
    ("skip an unhealthy VPN", "exited", startup_error, "vpn-id", "unhealthy", "no", ""),
    ("leave a running client alone on initial startup", "running", "", "vpn-id", "healthy", "no", ""),
    ("restart a running client after a reconnect", "running", "", "vpn-id", "healthy", "yes", "restart -t 30 qbit-id"),
]

with tempfile.TemporaryDirectory() as directory:
    temp = Path(directory)
    docker = temp / "docker"
    docker.write_text(fake_docker)
    docker.chmod(0o700)
    marker = temp / "marker"
    calls = temp / "calls"
    for name, state, error, network, health, reconnect, expected in cases:
        marker.write_text("first\n")
        calls.write_text("")
        env = os.environ | {
            "PATH": f"{temp}:{os.environ['PATH']}",
            "VPN_UP_MARKER_FILE": str(marker),
            "GLUETUN_CONTAINER": "gluetun",
            "QBITTORRENT_CONTAINER": "qbittorrent",
            "HEALTH_WAIT_TIMEOUT": "5",
            "POLL_INTERVAL": "5",
            "RECOVERY_DELAY": "10",
            "CALLS": str(calls),
            "NETWORK_ID": network,
            "RECONNECT": reconnect,
            "TORRENT_ERROR": error,
            "TORRENT_STATE": state,
            "VPN_HEALTH": health,
        }
        subprocess.run(["sh"], input=fake_sleep + script, text=True, env=env,
                       check=True, capture_output=True, timeout=5)
        actual = calls.read_text().strip()
        if actual != expected:
            raise SystemExit(f"FAIL: {name}: expected {expected!r}, got {actual!r}")
        print(f"PASS: {name}")
