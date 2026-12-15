#!/usr/bin/env python3
"""Review page for add-book: Sam picks a cover and checks the details, on a Mac or phone.

  picker.py start  --work DIR [--no-tailscale]   start the page in the background, print URLs
  picker.py wait   --work DIR [--timeout 100]    exit 0 + print choice.json when Sam submits;
                                                 2 = still waiting (run again); 3 = page stopped
  picker.py submit --work DIR --candidate N      Sam typed a number instead of tapping
                  [--draft]                      (publishes unless --draft)
  picker.py stop   --work DIR                    stop the page and remove its Tailscale route
  picker.py serve  --work DIR [--no-tailscale]   foreground server (what `start` runs)

The server listens on 127.0.0.1 only, and is reachable from the tailnet at
https://<this Mac>/book-covers/ while it runs. It always removes that route on exit.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional

from common import crop_box, read_json, write_json

MOUNT = "/book-covers"
HERE = Path(__file__).resolve().parent


# ---- tailscale -------------------------------------------------------------

def _ts(args, runner):
    return runner(["tailscale"] + args, capture_output=True, text=True)


def route_exists(runner=subprocess.run) -> bool:
    r = _ts(["serve", "status", "--json"], runner)
    try:
        web = json.loads(r.stdout or "{}").get("Web") or {}
    except ValueError:
        return False
    return any(MOUNT in (site.get("Handlers") or {}) for site in web.values())


def serve_on(port: int, runner=subprocess.run) -> None:
    r = _ts(["serve", "--bg", "--set-path=" + MOUNT, "http://127.0.0.1:%d" % port], runner)
    if r.returncode != 0:
        raise RuntimeError("tailscale serve failed: " + (r.stderr or ""))


def serve_off(runner=subprocess.run) -> None:
    # Verified 2026-12-07 against the installed tailscale: removes only this path; "/" is untouched.
    _ts(["serve", "--https=443", "--set-path=" + MOUNT, "off"], runner)


def funnel_on(runner=subprocess.run) -> bool:
    """True if Funnel exposes this Mac's HTTPS port to the internet (then /book-covers would be public)."""
    r = _ts(["serve", "status", "--json"], runner)
    try:
        allow = json.loads(r.stdout or "{}").get("AllowFunnel") or {}
    except ValueError:
        return True
    return any(v for k, v in allow.items() if k.endswith(":443"))


def public_url(runner=subprocess.run) -> Optional[str]:
    r = _ts(["status", "--json"], runner)
    try:
        name = (json.loads(r.stdout or "{}").get("Self") or {}).get("DNSName") or ""
    except ValueError:
        return None
    return "https://%s%s/" % (name.rstrip("."), MOUNT) if name else None


# ---- validation ------------------------------------------------------------

def validate(p, cands_by_id) -> Optional[str]:
    if not isinstance(p, dict):
        return "payload must be an object"
    if p.get("action") not in ("create", "more"):
        return "action must be create or more"
    if not isinstance(p.get("publish", False), bool):
        return "publish must be true or false"
    c = p.get("candidate")
    if c is not None and c not in cands_by_id:
        return "unknown candidate"
    crop = p.get("crop") or {}
    if not isinstance(crop, dict):
        return "bad crop"
    for side in ("top", "right", "bottom", "left"):
        v = crop.get(side, 0)
        if not isinstance(v, (int, float)) or not (0 <= v < 0.4):
            return "bad crop " + side
    if c is not None:
        cand = cands_by_id[c]
        box = crop_box(cand["width"], cand["height"], crop)
        if box[2] - box[0] < 600:
            return "cover would be under 600px wide after trimming"
    b = p.get("book")
    if not isinstance(b, dict):
        return "missing book"
    if not str(b.get("title") or "").strip():
        return "title is empty"
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(b.get("slug") or "")):
        return "slug must be lowercase letters, digits and hyphens"
    r = b.get("rating")
    if r is not None and (not isinstance(r, int) or not 1 <= r <= 5):
        return "rating must be 1-5"
    if not re.fullmatch(r"\d{8}", str(b.get("date_read") or "")):
        return "date_read must be YYYYMMDD"
    url = b.get("bookshop_url") or ""
    if url and not url.startswith("https://"):
        return "link must start with https://"
    tags = b.get("tags")
    if not isinstance(tags, list) or not all(isinstance(t, dict) and str(t.get("name") or "").strip()
                                             for t in tags):
        return "bad tags"
    return None


# ---- server ----------------------------------------------------------------

def _wait(event: threading.Event, timeout: float) -> bool:
    return event.wait(timeout)


def run(work: Path, port: int = 0, tailscale: bool = True, timeout_s: float = 3600,
        runner: Callable = subprocess.run, on_ready: Optional[Callable[[int], None]] = None,
        max_idle_s: Optional[float] = None, poll_s: float = 5):
    """Serve until Sam submits, timeout_s passes, or (with max_idle_s) the agent's
    `picker.py wait` stops touching WORK/heartbeat. Returns the choice or None."""
    work = Path(work)
    book = read_json(work / "book.json")
    cands = read_json(work / "candidates.json")
    files = {c["file"] for c in cands}
    by_id = {c["id"]: c for c in cands}
    page = (HERE / "page.html").read_bytes()
    done = threading.Event()
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _path(self):
            p = self.path.split("?", 1)[0]
            if p.startswith(MOUNT):
                p = p[len(MOUNT):]
            return p or "/"

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self._path()
            if p == "/":
                return self._send(200, page, "text/html; charset=utf-8")
            if p == "/data.json":
                return self._send(200, json.dumps({"book": book, "candidates": cands}).encode(),
                                  "application/json")
            if p.startswith("/img/") and p[5:] in files:
                return self._send(200, (work / p[5:]).read_bytes(), "image/jpeg")
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self._path() != "/submit" or done.is_set():
                return self._send(404, b"not found", "text/plain")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(min(n, 1 << 20)).decode("utf-8"))
            except ValueError:
                return self._send(400, b'{"error": "bad json"}', "application/json")
            err = validate(payload, by_id)
            if err:
                return self._send(400, json.dumps({"error": err}).encode(), "application/json")
            if payload["action"] == "more":
                write_json(work / "book.json", payload["book"])  # keep Sam's edits for the next page
            write_json(work / "choice.json", payload)
            result["choice"] = payload
            self._send(200, b'{"ok": true}', "application/json")
            done.set()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    routed = False
    try:
        if tailscale:
            if funnel_on(runner):
                raise RuntimeError("Tailscale Funnel is on for port 443, so the review page would be "
                                   "public. Turn Funnel off, or run with --no-tailscale.")
            if route_exists(runner):
                serve_off(runner)
            serve_on(server.server_address[1], runner)
            routed = True
        if on_ready:
            on_ready(server.server_address[1])
        deadline = time.time() + timeout_s
        beat = work / "heartbeat"
        while not done.is_set():
            left = deadline - time.time()
            if left <= 0:
                break
            if _wait(done, min(poll_s, left)):
                break
            if max_idle_s and beat.exists() and time.time() - beat.stat().st_mtime > max_idle_s:
                break  # the agent stopped waiting (session closed): don't leave the page up
    finally:
        server.shutdown()
        server.server_close()
        if routed:
            serve_off(runner)
    return result.get("choice")


# ---- CLI -------------------------------------------------------------------

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_serve(work: Path, tailscale: bool) -> int:
    def term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, term)
    signal.signal(signal.SIGHUP, term)

    def ready(port):
        info = {"pid": os.getpid(), "port": port, "local_url": "http://127.0.0.1:%d/" % port,
                "public_url": public_url() if tailscale else None}
        write_json(work / "picker.json", info)

    try:
        choice = run(work, tailscale=tailscale, on_ready=ready, max_idle_s=180)
    except KeyboardInterrupt:
        return 130
    return 0 if choice else 2


def cmd_start(work: Path, tailscale: bool) -> int:
    for name in ("choice.json", "picker.json"):
        (work / name).unlink(missing_ok=True)
    (work / "heartbeat").touch()
    args = [sys.executable, str(HERE / "picker.py"), "serve", "--work", str(work)]
    if not tailscale:
        args.append("--no-tailscale")
    log = open(work / "picker.log", "w")
    proc = subprocess.Popen(args, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                            start_new_session=True)
    for _ in range(100):
        if (work / "picker.json").exists():
            info = read_json(work / "picker.json")
            print("On this Mac:  " + info["local_url"])
            if info.get("public_url"):
                print("On your phone: " + info["public_url"])
            return 0
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    sys.stderr.write((work / "picker.log").read_text())
    return 1


def cmd_wait(work: Path, timeout: float) -> int:
    end = time.time() + timeout
    info = read_json(work / "picker.json") if (work / "picker.json").exists() else {}
    while time.time() < end:
        (work / "heartbeat").touch()  # tells the server the agent is still here
        if (work / "choice.json").exists():
            print(json.dumps(read_json(work / "choice.json"), ensure_ascii=False, indent=2))
            return 0
        if info and not _alive(info["pid"]):
            time.sleep(0.2)
            if (work / "choice.json").exists():
                continue
            print("The review page stopped without a choice.")
            return 3
        time.sleep(0.5)
    print("Still waiting for Sam. Run wait again.")
    return 2


def cmd_stop(work: Path) -> int:
    if (work / "picker.json").exists():
        pid = read_json(work / "picker.json")["pid"]
        if _alive(pid):
            os.kill(pid, signal.SIGTERM)
            for _ in range(50):
                if not _alive(pid):
                    break
                time.sleep(0.1)
    if route_exists():
        serve_off()
    print("Review page stopped.")
    return 0


def cmd_submit(work: Path, candidate: int, draft: bool = False) -> int:
    info = read_json(work / "picker.json")
    book = read_json(work / "book.json")
    payload = {"action": "create", "candidate": candidate,
               "crop": {"top": 0, "right": 0, "bottom": 0, "left": 0},
               "book": book, "publish": not draft and book.get("publish") is not False}
    req = urllib.request.Request(info["local_url"] + "submit", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        print(r.read().decode())
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["start", "wait", "submit", "stop", "serve"])
    ap.add_argument("--work", required=True)
    ap.add_argument("--no-tailscale", action="store_true")
    ap.add_argument("--timeout", type=float, default=100)
    ap.add_argument("--candidate", type=int)
    ap.add_argument("--draft", action="store_true", help="submit: leave the post as a draft")
    a = ap.parse_args(argv)
    work = Path(a.work)
    if a.cmd == "serve":
        return cmd_serve(work, not a.no_tailscale)
    if a.cmd == "start":
        return cmd_start(work, not a.no_tailscale)
    if a.cmd == "wait":
        return cmd_wait(work, a.timeout)
    if a.cmd == "stop":
        return cmd_stop(work)
    if a.candidate is None:
        ap.error("submit needs --candidate")
    return cmd_submit(work, a.candidate, a.draft)


if __name__ == "__main__":
    sys.exit(main())
