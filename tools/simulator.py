"""External source simulator: sends signed events to the agent, exactly like a real source would.

Standard library only. Reads the source secret from agent/sources.json (created by dev_setup.py).

    python tools/simulator.py                               # one event from sensor-pump-7
    python tools/simulator.py --source scada-north          # SCADA alarm format
    python tools/simulator.py --count 5 --interval 2        # five events, 2s apart
    python tools/simulator.py --title "Water leak" --priority critical --location "Gate 3"
    python tools/simulator.py --duplicate                   # same event twice -> stored once
    python tools/simulator.py --bad-signature               # must be rejected with 401
"""

import argparse
import hashlib
import hmac
import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = [
    ("Pressure drop on main line", "high", "North station"),
    ("Door sensor triggered", "normal", "Warehouse B"),
    ("Power failure", "critical", "Pumping site 4"),
    ("Temperature above threshold", "normal", "Server room 2"),
    ("נזילת מים בחדר משאבות", "high", "אתר דרום"),
]


def load_secret(source_id: str) -> tuple[str, str]:
    for s in json.loads((ROOT / "agent" / "sources.json").read_text(encoding="utf-8")):
        if s["id"] == source_id:
            return s["type"], s["secret"]
    sys.exit(f"source {source_id!r} not found in agent/sources.json")


def payload_for(source_type: str, args, n: int) -> dict:
    title, priority, location = random.choice(SAMPLES)
    title, priority, location = args.title or title, args.priority or priority, args.location or location
    external_id = args.external_id or f"sim-{int(time.time() * 1000)}-{n}"
    if source_type == "scada_alarm":
        severity = {"critical": 1, "high": 2, "normal": 3, "low": 4}[priority]
        return {"alarmId": external_id, "tag": "SIM.TAG", "message": title, "site": location,
                "severity": severity, "raisedAt": int(time.time())}
    return {"external_id": external_id, "title": title, "description": "Sent by tools/simulator.py",
            "location": location, "priority": priority, "occurred_at": datetime.now(UTC).isoformat()}


def send(url: str, secret: str, payload: dict, bad_signature: bool) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode()
    ts = int(time.time())
    sig = "sha256=" + hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    if bad_signature:
        sig = "sha256=" + "0" * 64
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Timestamp": str(ts), "X-Signature": sig})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print(f"{r.status} {r.read().decode()}  <- {payload.get('title') or payload.get('message')}")
    except urllib.error.HTTPError as e:
        print(f"{e.code} {e.read().decode()}")
    except urllib.error.URLError as e:
        print(f"agent not reachable at {url}: {e.reason}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--agent", default="http://127.0.0.1:8100")
    p.add_argument("--source", default="sensor-pump-7")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--title")
    p.add_argument("--priority", choices=["low", "normal", "high", "critical"])
    p.add_argument("--location")
    p.add_argument("--external-id")
    p.add_argument("--duplicate", action="store_true", help="send the same event twice")
    p.add_argument("--bad-signature", action="store_true")
    args = p.parse_args()

    source_type, secret = load_secret(args.source)
    url = f"{args.agent.rstrip('/')}/ingest/{args.source}"
    for n in range(args.count):
        payload = payload_for(source_type, args, n)
        send(url, secret, payload, args.bad_signature)
        if args.duplicate:
            send(url, secret, payload, args.bad_signature)
        if n < args.count - 1:
            time.sleep(args.interval)


if __name__ == "__main__":
    main()
