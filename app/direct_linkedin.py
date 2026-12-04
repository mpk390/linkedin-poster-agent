"""Direct publisher for a signed Dot approval bundle; dry-run unless explicitly enabled."""
import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
API = "https://api.linkedin.com"
FIELDS = {"version", "decision", "approved_at", "date_ist", "slot_ist",
          "approval_message_id", "profile_sub", "caption", "poster_sha256"}
SUB = re.compile(r"[A-Za-z0-9_-]{1,160}")
MAX_POSTER_BYTES = 10 * 1024 * 1024


class Blocked(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sign(bundle, key):
    payload = json.dumps(bundle, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def verify(bundle, signature, poster, key, expected_sub):
    if (not isinstance(bundle, dict) or set(bundle) != FIELDS
            or type(bundle["version"]) is not int or bundle["version"] != 1
            or bundle["decision"] != "approved" or not isinstance(signature, str)
            or len(key) < 32):
        raise Blocked("No valid approval envelope.")
    if not re.fullmatch(r"[0-9a-f]{64}", signature) or not hmac.compare_digest(signature, sign(bundle, key)):
        raise Blocked("Approval signature does not match this draft.")
    if not SUB.fullmatch(expected_sub) or bundle["profile_sub"] != expected_sub:
        raise Blocked("The approved destination does not match the configured profile.")
    if not isinstance(bundle["approval_message_id"], str) or not bundle["approval_message_id"].strip():
        raise Blocked("No approval receipt.")
    if not isinstance(bundle["caption"], str) or not bundle["caption"].strip() or len(bundle["caption"]) > 3000:
        raise Blocked("Invalid LinkedIn caption.")
    if (not poster.startswith(bytes.fromhex("89504e470d0a1a0a"))
            or len(poster) > MAX_POSTER_BYTES or digest(poster) != bundle["poster_sha256"]):
        raise Blocked("The approved PNG does not match.")
    try:
        day = dt.date.fromisoformat(bundle["date_ist"])
        slot = bundle["slot_ist"]
        if day.isoformat() != bundle["date_ist"] or slot not in ("08:00", "19:00"):
            raise ValueError
        when = dt.datetime.combine(day, dt.time.fromisoformat(slot), IST)
        approved = dt.datetime.fromisoformat(bundle["approved_at"])
        if approved.utcoffset() is None or not when - dt.timedelta(minutes=10) <= approved < when:
            raise ValueError
    except (TypeError, ValueError):
        raise Blocked("Approval must be in the ten minutes before the specified IST slot.") from None
    return when, day.isoformat() + "-" + slot.replace(":", "")


def current_slot(when, now):
    if not when <= now < when + dt.timedelta(minutes=1):
        raise Blocked("Outside the approved posting minute; no catch-up posting.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LinkedIn:
    def __init__(self, token, version="202611"):
        if not token or not re.fullmatch(r"20[0-9]{2}(0[1-9]|1[0-2])", version):
            raise Blocked("Missing LinkedIn token or invalid API version.")
        self.token, self.version = token, version
        self.opener = build_opener(NoRedirect())

    def request(self, operation, method, url, expected, *, body=None, raw=None):
        headers = {"Authorization": "Bearer " + self.token}
        if url.startswith(API + "/rest/"):
            headers.update({"Linkedin-Version": self.version, "X-Restli-Protocol-Version": "2.0.0"})
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            headers["Content-Type"] = "image/png"
        try:
            with self.opener.open(Request(url, raw, headers, method=method), timeout=12) as response:
                if response.status not in expected:
                    raise Blocked(operation + " returned an unexpected response.")
                return response.headers, response.read(1024 * 1024) if method != "PUT" else b""
        except HTTPError as e:
            raise Blocked(f"{operation} returned HTTP {e.code}.") from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise Blocked(operation + " did not return a verifiable response.") from None

    def identify(self, expected_sub):
        _, response = self.request("LinkedIn profile verification", "GET", API + "/v2/userinfo", {200})
        if json.loads(response).get("sub") != expected_sub:
            raise Blocked("LinkedIn did not confirm the intended profile.")

    def upload(self, author, image):
        _, response = self.request("LinkedIn image registration", "POST",
                                   API + "/rest/images?action=initializeUpload", {200},
                                   body={"initializeUploadRequest": {"owner": author}})
        result = json.loads(response)["value"]
        url, urn = result["uploadUrl"], result["image"]
        p = urlsplit(url)
        if (p.scheme != "https" or p.netloc not in {"www.linkedin.com", "media.licdn.com"}
                or not p.path.startswith("/dms-uploads/") or p.fragment
                or not re.fullmatch(r"urn:li:image:[\w-]+", urn, flags=re.ASCII)):
            raise Blocked("LinkedIn did not return a recognized image upload destination.")
        self.request("LinkedIn image upload", "PUT", url, {200, 201, 204}, raw=image)
        return urn

    def post(self, author, caption, image_urn):
        payload = {
            "author": author, "commentary": caption, "visibility": "PUBLIC",
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                             "thirdPartyDistributionChannels": []},
            "content": {"media": {"id": image_urn}},
            "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False,
        }
        headers, _ = self.request("LinkedIn post creation", "POST", API + "/rest/posts", {201}, body=payload)
        urn = headers.get("x-restli-id", "")
        if not re.fullmatch(r"urn:li:(ugcPost|share):[0-9]+", urn):
            raise Blocked("LinkedIn returned no usable post ID; reconcile before retrying.")
        return "https://www.linkedin.com/feed/update/" + urn + "/"


def publish(bundle, signature, poster, key, profile, ledger, *, client=None, live=False,
            clock=lambda: dt.datetime.now(dt.timezone.utc)):
    when, slot = verify(bundle, signature, poster, key, profile)
    if not live:
        return {"status": "dry_run", "slot": slot}
    current_slot(when, clock())
    if client is None:
        raise Blocked("Live LinkedIn client unavailable.")
    ledger.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = ledger / (slot + ".started")
    receipt = ledger / (slot + ".json")
    if lock.exists() or receipt.exists():
        raise Blocked("Slot already attempted; reconcile before retrying.")
    client.identify(profile)
    current_slot(when, clock())
    author = "urn:li:person:" + profile
    image_urn = client.upload(author, poster)
    current_slot(when, clock())
    # Persist the marker before crossing the public submission boundary.
    # A remote error after this point is ambiguous; do not clear the marker.
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Blocked("Slot already attempted; reconcile before retrying.") from None
    with os.fdopen(fd, "w") as f:
        f.write(digest(signature.encode()) + "\n")
        f.flush()
        os.fsync(f.fileno())
    current_slot(when, clock())
    url = client.post(author, bundle["caption"], image_urn)
    outcome = {"status": "published", "slot": slot, "url": url}
    with os.fdopen(os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump(outcome, f)
        f.flush()
        os.fsync(f.fileno())
    return outcome


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("approval_file", type=Path)
    p.add_argument("poster_file", type=Path)
    p.add_argument("private_ledger", type=Path)
    p.add_argument("--publish", action="store_true")
    args = p.parse_args()
    try:
        live = args.publish and os.environ.get("DOT_LINKEDIN_ENABLE_LIVE") == "1"
        if args.publish and not live:
            raise Blocked("Live publishing has not been enabled.")
        with args.approval_file.open("rb") as f:
            approval = json.loads(f.read(16 * 1024))
        with args.poster_file.open("rb") as f:
            poster = f.read(MAX_POSTER_BYTES + 1)
        client = LinkedIn(os.environ.get("LINKEDIN_ACCESS_TOKEN"),
                          os.environ.get("LINKEDIN_API_VERSION", "202611")) if live else None
        result = publish(approval["bundle"], approval["signature"], poster,
                         os.environ.get("DOT_APPROVAL_HMAC", "").encode(),
                         os.environ.get("LINKEDIN_EXPECTED_SUB", ""), args.private_ledger,
                         client=client, live=live)
        print(json.dumps(result))
    except Blocked as e:
        print(str(e), file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError, OSError, AttributeError):
        print("Invalid input or unverified result. If a slot was attempted, reconcile before retrying.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
