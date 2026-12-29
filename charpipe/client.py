"""TokenHub HTTP client. Submit is never blindly retried (a 5xx may already have billed)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class TokenHubError(RuntimeError):
    def __init__(self, message, *, status=None, body=None, billed_unknown=False):
        super().__init__(message)
        self.status = status
        self.body = body
        self.billed_unknown = billed_unknown


def _headers(api_key: str, extra=None) -> dict:
    h = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "User-Agent": "charpipe-tokenhub/0.1",
    }
    if extra:
        h.update(extra)
    return h


def request_json(url, payload, api_key, *, timeout=60, retries=0, idempotent=False):
    """POST JSON.

    retries > 0 is allowed only when idempotent=True (query, models).
    Submit must use retries=0: an HTTP 5xx after the request left this process
    may already have created a paid job.
    """
    if retries and not idempotent:
        raise TokenHubError("Refusing to retry a non-idempotent TokenHub call (would risk a second paid job).")
    data = json.dumps(payload).encode("utf-8")
    last_err = None
    attempts = 1 + (retries if idempotent else 0)
    for attempt in range(attempts):
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers=_headers(api_key, {"Content-Type": "application/json"}),
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            billed = e.code >= 500
            last_err = TokenHubError(f"HTTP {e.code}: {body}", status=e.code, body=body, billed_unknown=billed)
            if idempotent and e.code >= 500 and attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise last_err from e
        except Exception as e:
            last_err = TokenHubError(str(e), billed_unknown=False)
            if idempotent and attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise last_err from e
    raise last_err


class TokenHubClient:
    def __init__(self, host, api_key, opener=None):
        self.host = (host or "https://tokenhub-intl.tencentcloudmaas.com").rstrip("/")
        self.api_key = (api_key or "").strip()
        self.opener = opener  # optional callable(url, payload, api_key, **kw) for tests

    def _call(self, path, payload, **kw):
        url = f"{self.host}{path}"
        if self.opener:
            return self.opener(url, payload, self.api_key, **kw)
        return request_json(url, payload, self.api_key, **kw)

    def submit(self, payload: dict) -> dict:
        if not self.api_key:
            raise TokenHubError("Missing TokenHub API key.")
        # Never retry submit. Caller must persist the task id on success and Resume on crash.
        return self._call("/v1/api/3d/submit", payload, timeout=60, retries=0, idempotent=False)

    def query(self, model: str, task_id: str) -> dict:
        if not self.api_key:
            raise TokenHubError("Missing TokenHub API key.")
        return self._call(
            "/v1/api/3d/query",
            {"model": model, "id": task_id},
            timeout=60,
            retries=3,
            idempotent=True,
        )

    def list_models(self) -> dict:
        url = f"{self.host}/v1/models"
        if self.opener:
            return self.opener(url, None, self.api_key, method="GET")
        req = urllib.request.Request(url, method="GET", headers=_headers(self.api_key))
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))


def extract_result_urls(query_body: dict) -> list:
    """Normalize Hy3D `data[]` and Tripo `output` into [{type, url, preview}]."""
    items = []
    for item in (query_body.get("data") or []):
        if item.get("url"):
            items.append({
                "type": (item.get("type") or "bin").lower(),
                "url": item["url"],
                "preview": item.get("preview_image_url") or "",
            })
    out_obj = query_body.get("output") if isinstance(query_body.get("output"), dict) else {}
    if out_obj.get("model_url"):
        murl = out_obj["model_url"]
        ext = murl.split("?", 1)[0].rsplit(".", 1)[-1].lower() if "." in murl.split("?", 1)[0] else "glb"
        items.append({"type": ext, "url": murl, "preview": out_obj.get("rendered_image_url") or out_obj.get("generated_image_url") or ""})
    if out_obj.get("riggable") is not None:
        items.append({"type": "rig_check", "url": "", "preview": "", "riggable": out_obj.get("riggable"), "rig_type": out_obj.get("rig_type")})
    return items


def credits_from_query(query_body: dict):
    c = query_body.get("result_credit_consumed")
    if c is None:
        c = query_body.get("credits_consumed")
    return c
