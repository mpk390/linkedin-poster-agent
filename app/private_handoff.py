"""Fetch and validate a private Drive package. Dry run only; never calls LinkedIn."""
import argparse
import datetime as dt
import io
import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
import zipfile

from app import direct_linkedin as publisher

DRIVE = "https://www.googleapis.com/drive/v3/files/"
MAX_APPROVAL = 16 * 1024
MAX_PACKAGE = publisher.MAX_POSTER_BYTES + MAX_APPROVAL + 4096
ID = re.compile(r"[A-Za-z0-9_-]{10,200}")
MEMBERS = {"approval.json": MAX_APPROVAL, "poster.png": publisher.MAX_POSTER_BYTES}


def read_private_package(file_id, folder_id, token, allowed_readers, *, opener=None):
    if (not ID.fullmatch(file_id or "") or not ID.fullmatch(folder_id or "")
            or not token or not allowed_readers):
        raise publisher.Blocked("Private handoff is not configured.")
    opener = opener or build_opener(publisher.NoRedirect())

    def get(query, limit, path=""):
        url = DRIVE + file_id + path + "?" + urlencode(query)
        try:
            req = Request(url, headers={"Authorization": "Bearer " + token})
            with opener.open(req, timeout=12) as response:
                if response.status != 200:
                    raise publisher.Blocked("Drive did not return the private handoff.")
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise publisher.Blocked("Drive handoff exceeds the allowed size.")
                return data
        except HTTPError as exc:
            raise publisher.Blocked(f"Private Drive request returned HTTP {exc.code}.") from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise publisher.Blocked("Private Drive request could not be verified.") from None

    fields = "id,parents,trashed,shared,version,size,mimeType,capabilities(canDownload)"
    query = {"fields": fields}
    first = json.loads(get(query, 64 * 1024))
    if (first.get("id") != file_id or first.get("parents") != [folder_id]
            or first.get("trashed") is not False or first.get("mimeType") != "application/zip"
            or not first.get("version") or not first.get("capabilities", {}).get("canDownload")
            or not 0 < int(first.get("size", 0)) <= MAX_PACKAGE):
        raise publisher.Blocked("Drive file did not match the authorized staging folder or format.")
    permission_query = {"fields": "nextPageToken,permissions(type,role,emailAddress,deleted)"}
    acl = json.loads(get(permission_query, 64 * 1024, "/permissions"))
    permissions = acl.get("permissions")
    if (acl.get("nextPageToken") or not isinstance(permissions, list) or not permissions
            or not any(p.get("role") == "owner" for p in permissions)):
        raise publisher.Blocked("Drive did not return verifiable access details.")
    allowed = {x.casefold() for x in allowed_readers}
    if any(p.get("type") != "user" or p.get("deleted", False)
           or p.get("emailAddress", "").casefold() not in allowed
           or p.get("role") not in {"owner", "reader"}
           for p in permissions):
        raise publisher.Blocked("Drive file access does not match the private allowlist.")
    data = get({"alt": "media"}, MAX_PACKAGE)
    second = json.loads(get(query, 64 * 1024))
    second_acl = json.loads(get(permission_query, 64 * 1024, "/permissions"))
    if first != second or acl != second_acl or len(data) != int(first["size"]):
        raise publisher.Blocked("Drive file or permissions changed during the handoff.")
    return data


def validate_package(data, key, profile, expected_slot, *, now=None):
    if len(data) > MAX_PACKAGE:
        raise publisher.Blocked("Handoff bundle is too large.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = z.infolist()
            if (len(entries) != len(MEMBERS) or {i.filename for i in entries} != set(MEMBERS)
                    or any(i.flag_bits & 1 or i.compress_type != zipfile.ZIP_STORED
                           or not 0 < i.file_size <= MEMBERS[i.filename] for i in entries)):
                raise publisher.Blocked("Unexpected package contents.")
            approval = json.loads(z.read("approval.json"))
            poster = z.read("poster.png")
        if not isinstance(approval, dict) or set(approval) != {"bundle", "signature"}:
            raise publisher.Blocked("Invalid approval receipt format.")
        when, slot = publisher.verify(approval["bundle"], approval["signature"], poster, key, profile)
    except (zipfile.BadZipFile, RuntimeError, OSError, ValueError, TypeError, KeyError, AttributeError):
        raise publisher.Blocked("Invalid private approval package.") from None
    if slot != expected_slot:
        raise publisher.Blocked("Package slot does not match the requested run.")
    # Preparation may start as soon as the exact draft is approved. This
    # command never posts; the direct publisher still applies its live gate.
    checked_at = now if now is not None else dt.datetime.now(dt.timezone.utc)
    approved_at = dt.datetime.fromisoformat(approval["bundle"]["approved_at"])
    if checked_at.utcoffset() is None or checked_at < approved_at:
        raise publisher.Blocked("Approval time has not arrived.")
    if checked_at >= when + dt.timedelta(minutes=1):
        raise publisher.Blocked("The posting minute has already passed.")
    return {"status": "private_handoff_dry_run", "slot": slot}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file_id")
    parser.add_argument("slot", help="YYYY-MM-DD-0800 or YYYY-MM-DD-1900")
    args = parser.parse_args()
    try:
        readers = {x.strip() for x in os.environ.get("DOT_DRIVE_ALLOWED_READERS", "").split(",")
                   if x.strip()}
        media = read_private_package(args.file_id, os.environ.get("DOT_DRIVE_FOLDER_ID"),
                                     os.environ.get("DOT_DRIVE_READ_TOKEN"), readers)
        result = validate_package(media, os.environ.get("DOT_APPROVAL_HMAC", "").encode(),
                                  os.environ.get("LINKEDIN_EXPECTED_SUB", ""), args.slot)
    except (publisher.Blocked, ValueError, TypeError, AttributeError) as exc:
        print(str(exc) if isinstance(exc, publisher.Blocked) else "Invalid private handoff response.",
              file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
