"""An in-memory stand-in for the catalog API, for testing refresh failure semantics."""

import json
import threading
import uuid as uuidlib
from urllib.parse import urlparse

import requests as real_requests


class FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    @property
    def text(self):
        return json.dumps(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise real_requests.HTTPError(f"HTTP {self.status_code}")


class FakeCatalog:
    """Serves the handful of endpoints the pipeline uses.

    `upload_status` drives what POST /guidelines/batch returns: 201, or a status code to
    fail with. `fail_uploads_after` fails only once that many batches have succeeded, to
    exercise the partial-upload path.
    """

    def __init__(
        self,
        existing: int = 5000,
        archived: int = 300,
        upload_status: int = 201,
        fail_uploads_after: int | None = None,
        delete_fails_first: int = 0,
    ):
        self.rows = {str(uuidlib.uuid4()) for _ in range(existing)}
        self.original = set(self.rows)
        self.archived = archived
        self.upload_status = upload_status
        self.fail_uploads_after = fail_uploads_after
        self.delete_fails_first = delete_fails_first

        self.upload_batches = 0
        self.deleted_uuids: set[str] = set()
        self._lock = threading.Lock()

    # --- endpoints ---------------------------------------------------------------

    def _uuids(self):
        with self._lock:
            return FakeResponse(200, {"uuids": sorted(self.rows), "archived": self.archived})

    def _count(self):
        with self._lock:
            return FakeResponse(200, {"count": len(self.rows)})

    def _create(self, batch):
        with self._lock:
            self.upload_batches += 1
            over_limit = (
                self.fail_uploads_after is not None
                and self.upload_batches > self.fail_uploads_after
            )
            if self.upload_status != 201 or over_limit:
                status = self.upload_status if self.upload_status != 201 else 422
                return FakeResponse(
                    status,
                    {"detail": [{"type": "missing", "loc": ["body", 0, "procedure_codes"]}]},
                )
            created = [str(uuidlib.uuid4()) for _ in batch]
            self.rows.update(created)
            return FakeResponse(201, {"created": len(created), "uuids": created})

    def _delete(self, uuids):
        with self._lock:
            if self.delete_fails_first > 0:
                self.delete_fails_first -= 1
                raise real_requests.Timeout("simulated slow delete")
            present = [u for u in uuids if u in self.rows]
            self.rows.difference_update(present)
            self.deleted_uuids.update(present)
            return FakeResponse(200, {"deleted": len(present)})

    # --- requests-shaped surface -------------------------------------------------

    def request(self, method, url, timeout=None, json=None, params=None):
        path = urlparse(url).path
        method = method.upper()

        if method == "GET" and path == "/guidelines/uuids":
            return self._uuids()
        if method == "GET" and path == "/guidelines/count":
            return self._count()
        if method == "POST" and path == "/guidelines/batch":
            return self._create(json)
        if method == "DELETE" and path == "/guidelines/batch":
            return self._delete(json["uuids"])
        raise AssertionError(f"unexpected call: {method} {path}")

    def get(self, url, timeout=None, params=None):
        return self.request("GET", url, timeout=timeout, params=params)

    def post(self, url, json=None, timeout=None):
        return self.request("POST", url, json=json, timeout=timeout)

    # The pipeline catches requests.RequestException; keep the real classes so those
    # except clauses behave as they do in production.
    RequestException = real_requests.RequestException
    Timeout = real_requests.Timeout
    HTTPError = real_requests.HTTPError
