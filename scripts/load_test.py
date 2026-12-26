"""OPS-05: 20 people using MizanAI at once. 95% of calls must answer within 500 ms.

  ADMIN=name ADMIN_PASSWORD=... python3 scripts/load_test.py --url https://127.0.0.1:8000 [--users 20] [--seconds 60]

For a test installation only: it adds accounts and records decisions. Needs a scored list.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import random  # paces the calls; the passwords come from `secrets`
import secrets
import ssl
import sys
import threading
import time
import urllib.parse

DISTRICTS = [f"D{i:02d}" for i in range(1, 25)]
LIMIT_MS = 500
IDLE_SECONDS = 4  # the server closes an unused connection after 5


class Person:
    """One browser: its own connection, session and pace."""

    def __init__(self, url: str):
        u = urllib.parse.urlsplit(url)
        # The certificate of a test installation is self-made, so it is not checked here.
        self.c = (
            http.client.HTTPSConnection(u.hostname, u.port, timeout=30, context=ssl._create_unverified_context())  # noqa: S323
            if u.scheme == "https"
            else http.client.HTTPConnection(u.hostname, u.port, timeout=30)
        )
        self.cookie = ""
        self.used = 0.0
        self.calls: list[tuple[str, float, int]] = []

    def call(self, name: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict | list | None]:
        head = {"X-Mizan-Request": "1", "Content-Type": "application/json", "Cookie": self.cookie}
        start = time.perf_counter()
        if start - self.used > IDLE_SECONDS:
            self.c.close()  # closed by the server, or about to be; a browser opens a new one too
        self.c.request(method, f"/api{path}", json.dumps(body) if body else None, head)
        r = self.c.getresponse()
        data = r.read()
        self.used = time.perf_counter()
        self.calls.append((name, (time.perf_counter() - start) * 1000, r.status))
        if "mizan_session=" in (r.getheader("Set-Cookie") or ""):
            self.cookie = r.getheader("Set-Cookie", "").split(";")[0]
        return r.status, json.loads(data) if data else None

    def sign_in(self, username: str, password: str) -> None:
        status, _ = self.call("sign in", "POST", "/auth/login", {"username": username, "password": password})
        if status != 200:
            sys.exit(f"cannot sign in as {username}: {status}")


def work(p: Person, role: str, until: float, pause: float, errors: list[str]) -> None:
    """Open the list, read loans from it, filter it, and now and then record a decision."""
    try:
        while time.time() < until:
            _, page = p.call("weekly list", "GET", "/worklist")
            loans = [x["loan_id"] for x in page["items"]]
            time.sleep(random.uniform(0, 2 * pause))
            for loan in random.sample(loans, min(4, len(loans))):
                _, shown = p.call("loan page", "GET", f"/loans/{loan}")
                time.sleep(random.uniform(0, 2 * pause))
                if random.random() < 0.25:
                    note = {"decision": "keep_watching", "note": "Load test", "run_id": shown["run_id"]}
                    p.call("decision", "POST", f"/loans/{loan}/decisions", note)
            p.call("filtered list", "GET", "/worklist?sector=agriculture")
            if role == "risk_lead":
                for name, path in (
                    ("report", "/reports/performance"),
                    ("monitoring", "/monitoring"),
                    ("models", "/models"),
                ):
                    p.call(name, "GET", path)
            time.sleep(random.uniform(0, 2 * pause))
    except Exception as e:  # noqa: BLE001 - reported below; a broken person must fail the test
        errors.append(f"{type(e).__name__}: {e}")


def share(values: list[float], q: float) -> float:
    return sorted(values)[min(len(values) - 1, int(q * len(values)))]


def main() -> int:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--url", default="https://127.0.0.1:8000")
    a.add_argument("--users", type=int, default=20)
    a.add_argument("--seconds", type=int, default=60)
    a.add_argument("--pause", type=float, default=1.0, help="average seconds a person waits between calls")
    a.add_argument(
        "--new-list", action="store_true", help="a list is being scored meanwhile, so decisions may be refused"
    )
    o = a.parse_args()

    admin, people = Person(o.url), []
    admin.sign_in(os.environ["ADMIN"], os.environ["ADMIN_PASSWORD"])
    for i in range(o.users):
        role = "risk_lead" if i % 10 == 0 else "officer"
        name, password = f"load-{secrets.token_hex(4)}", secrets.token_urlsafe(16)
        body = {
            "username": name,
            "password": password,
            "role": role,
            "districts": DISTRICTS if role == "officer" else [],
        }
        if admin.call("add user", "POST", "/users", body)[0] != 201:
            sys.exit("cannot add an account")
        p = Person(o.url)
        p.sign_in(name, password)
        if not p.call("first list", "GET", "/worklist")[1]["items"]:
            sys.exit("there is no list to read; import and score first")
        p.calls.clear()
        people.append((p, role))

    errors: list[str] = []
    until = time.time() + o.seconds
    threads = [threading.Thread(target=work, args=(p, role, until, o.pause, errors)) for p, role in people]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    calls = [x for p, _ in people for x in p.calls]
    # The loan was scored again after its page was opened: the person is asked to read it again, as intended.
    stale = [x for x in calls if x[0] == "decision" and x[2] == 409 and o.new_list]
    bad = [x for x in calls if x[2] >= 400 and x not in stale]
    for name in sorted({x[0] for x in calls}):
        ms = [x[1] for x in calls if x[0] == name]
        mid, high = share(ms, 0.5), share(ms, 0.95)
        print(f"{name:14} {len(ms):6} calls   median {mid:5.0f} ms   95% {high:5.0f} ms   max {max(ms):5.0f} ms")
    p95 = share([x[1] for x in calls], 0.95)
    rate = len(calls) / o.seconds
    print(f"{o.users} people, {rate:.0f} calls a second, 95% within {p95:.0f} ms, {len(bad)} failed calls")
    if stale:
        print(f"{len(stale)} decisions were refused because a new list had just arrived, as they should be")
    for name, _, status in bad[:5]:
        print(f"failed: {name} answered {status}", file=sys.stderr)
    for e in errors[:5]:
        print(f"stopped early: {e}", file=sys.stderr)
    read, saved = (sum(x[0] == n and x[2] < 400 for x in calls) for n in ("loan page", "decision"))
    if not read or not saved:
        print("no loan was read, or no decision was saved, so this proves nothing", file=sys.stderr)
    good = p95 <= LIMIT_MS and not bad and not errors and read > 0 and saved > 0
    print("PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
