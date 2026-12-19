"""Safe operational events. Requests never wait for an alert receiver."""
from collections import deque
from datetime import datetime, timezone
from http.client import HTTPSConnection
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
from threading import Event, Lock, Thread
from urllib.parse import urlsplit
from uuid import uuid4


log = logging.getLogger("uvicorn.error.kcpa")
BOOT_ID = uuid4().hex[:16]


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def enabled(name, default=False):
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"true", "1", "yes", "on"}


def identity():
    instance = os.getenv("RENDER_INSTANCE_ID", "")
    commit = os.getenv("RENDER_GIT_COMMIT", "")
    return dict(boot=BOOT_ID, instance=instance if re.fullmatch(r"[A-Za-z0-9_-]{1,96}", instance) else None,
                commit=commit if re.fullmatch("[0-9a-fA-F]{7,64}", commit) else None)


def _post(url, token, body):
    # Admin-configured HTTPS only. No redirects, ambient auth, response bodies
    # or exception strings (the URL may itself be a secret).
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment):
        return False
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
    conn = HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=3)
    try:
        conn.request("POST", path, body=body, headers=headers)
        return 200 <= conn.getresponse().status < 300
    finally:
        conn.close()


class Events:
    """One bounded local history and optional delivery worker per app lifespan."""

    def __init__(self):
        self.identity = identity()
        self._lock = Lock()
        self._history = deque(maxlen=96)
        self._incidents = deque(maxlen=32)
        self._active = set()
        self._queue = Queue(maxsize=32)
        self._stop = Event()
        self._thread = self._disk = None
        self._url = os.getenv("KCPA_ALERT_WEBHOOK_URL", "").strip()
        self._token = os.getenv("KCPA_ALERT_TOKEN", "").strip()
        self._delivery = dict(sent=0, failed=0, dropped=0)

    def start(self):
        directory = os.getenv("KCPA_EVENT_DIR")
        if directory:
            try:
                folder = Path(directory)
                if not folder.is_absolute() or folder.is_symlink():
                    raise ValueError
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                if folder.stat().st_mode & 0o077:
                    raise ValueError
                # This optional local sink is for one writer per directory.
                file = folder / "kcpa-events.jsonl"
                if file.is_symlink():
                    raise ValueError
                self._disk = RotatingFileHandler(file, maxBytes=2_000_000, backupCount=3,
                                                 encoding="utf-8")
            except (ValueError, OSError):
                log.error("kcpa_event_store_unavailable")
        if self._url:
            self._thread = Thread(target=self._deliver, daemon=True, name="kcpa-alerts")
            self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=0.5)
        with self._lock:
            if self._disk:
                self._disk.close()
                self._disk = None

    def _deliver(self):
        while not self._stop.is_set() or not self._queue.empty():
            try:
                payload = self._queue.get(timeout=0.2)
            except Empty:
                continue
            try:
                try:
                    success = _post(self._url, self._token, payload)
                except Exception:
                    success = False
                with self._lock:
                    self._delivery["sent" if success else "failed"] += 1
                if not success:
                    log.error("kcpa_alert_delivery_failed")
            finally:
                self._queue.task_done()

    def _record(self, kind, fields, *, alert=False, warning=False):
        # Callers pass only fixed labels, times, public peer IPs and counts.
        row = {**fields, **self.identity, "at": utc(), "event": kind}
        self._history.append(row)
        line = json.dumps(row, separators=(",", ":"))
        if self._disk:
            self._disk.emit(logging.LogRecord("kcpa", logging.INFO, "", 0, line, (), None))
        if alert:
            self._incidents.append(row)
            if self._thread:
                try:
                    self._queue.put_nowait(line.encode())
                except Full:
                    self._delivery["dropped"] += 1
                    log.error("kcpa_alert_queue_full")
        log.log(logging.WARNING if warning or alert else logging.INFO, "kcpa_event %s", line)

    def record(self, kind, **fields):
        with self._lock:
            self._record(kind, fields, warning=bool(fields.get("failure")))

    def incident(self, kind, label, failed, **fields):
        # Once per transition. A second real outage after a recovery must not be lost.
        key = (kind, label)
        with self._lock:
            if failed == (key in self._active):
                return
            if failed:
                self._active.add(key)
            else:
                self._active.remove(key)
            self._record(kind + ("_down" if failed else "_recovered"),
                         dict(label=label, **fields), alert=True)

    def snapshot(self):
        with self._lock:
            return dict(identity=self.identity, recent=list(self._history),
                        incidents=list(self._incidents), file_enabled=self._disk is not None,
                        delivery=dict(webhook=bool(self._thread), queued=self._queue.qsize(),
                                      **self._delivery))
