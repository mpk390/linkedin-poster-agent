import datetime as dt
import io
import json
from urllib.error import HTTPError
import unittest
from unittest.mock import Mock
import zipfile

from app import direct_linkedin as p
from app import private_handoff as h
from test_direct_linkedin import KEY, PROFILE


class Response(io.BytesIO):
    status = 200


class PrivateHandoffTests(unittest.TestCase):
    file = "file_test_identifier"
    folder = "folder_test_identifier"
    owner = "owner@example.invalid"
    reader = "runner@example.invalid"
    slot = "2026-12-04-1900"
    now = dt.datetime.fromisoformat("2026-12-04T19:00:02+05:30")
    png = bytes.fromhex("89504e470d0a1a0a") + b"x" * 1_584_222

    def setUp(self):
        self.bundle = {"version": 1, "decision": "approved", "date_ist": "2026-12-04",
                       "slot_ist": "19:00", "approved_at": "2026-12-04T18:52:00+05:30",
                       "approval_message_id": "synthetic-approval", "profile_sub": PROFILE,
                       "caption": "Fictional test only.", "poster_sha256": p.digest(self.png)}
        self.package = self.build()
        self.info = {"id": self.file, "parents": [self.folder], "version": "1",
                     "size": str(len(self.package)), "mimeType": "application/zip",
                     "capabilities": {"canDownload": True}, "trashed": False}
        self.acl = {"permissions": [{"type": "user", "role": "owner", "emailAddress": self.owner},
                                    {"type": "user", "role": "reader", "emailAddress": self.reader}]}

    def build(self, *, png=None, extra=None, compression=zipfile.ZIP_STORED):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", compression=compression) as z:
            z.writestr("approval.json", json.dumps({"bundle": self.bundle,
                                                   "signature": p.sign(self.bundle, KEY)}))
            z.writestr("poster.png", self.png if png is None else png)
            if extra:
                z.writestr(extra, "ignored")
        return out.getvalue()

    def opener(self, **opts):
        def meta(v):
            return Response(json.dumps(v).encode())
        op = Mock()
        op.open.side_effect = [meta(self.info), meta(self.acl), Response(self.package),
                               meta(opts.get("final_info", self.info)),
                               meta(opts.get("final_acl", self.acl))]
        return op

    def read(self, op, file_id=None):
        return h.read_private_package(file_id or self.file, self.folder, "synthetic-token",
                                      {self.owner, self.reader}, opener=op)

    def check(self, package=None, *, slot=None, now=None):
        return h.validate_package(self.package if package is None else package, KEY, PROFILE,
                                  slot or self.slot, now=now or self.now)

    def test_private_round_trip_over_dispatch_size(self):
        op = self.opener()
        data = self.read(op)
        self.assertGreater(len(data), 65535)
        self.assertEqual(self.check(data), {"status": "private_handoff_dry_run", "slot": self.slot})
        for call in op.open.call_args_list:
            req = call.args[0]
            self.assertTrue(req.full_url.startswith(h.DRIVE + self.file + "/")
                            or req.full_url.startswith(h.DRIVE + self.file + "?"))
            self.assertEqual(req.get_header("Authorization"), "Bearer synthetic-token")

    def test_missing_or_wrong_folder_never_reads_image(self):
        self.info["parents"] = ["wrong_folder"]
        op = self.opener()
        with self.assertRaisesRegex(p.Blocked, "staging folder"):
            self.read(op)
        self.assertEqual(op.open.call_count, 1)

    def test_public_permission_is_rejected_before_download(self):
        self.acl["permissions"].append({"type": "anyone", "role": "reader"})
        op = self.opener()
        with self.assertRaisesRegex(p.Blocked, "allowlist"):
            self.read(op)
        self.assertEqual(op.open.call_count, 2)

    def test_unverifiable_permission_pagination_fails_closed(self):
        self.acl["nextPageToken"] = "future"
        op = self.opener()
        with self.assertRaisesRegex(p.Blocked, "access details"):
            self.read(op)
        self.assertEqual(op.open.call_count, 2)

    def test_denied_file_does_not_expose_bearer_or_response(self):
        op = Mock()
        op.open.side_effect = HTTPError("https://unprinted.invalid", 403, "sensitive", {}, None)
        with self.assertRaisesRegex(p.Blocked, "^Private Drive request returned HTTP 403"):
            self.read(op)

    def test_replace_during_transfer_is_rejected(self):
        with self.assertRaisesRegex(p.Blocked, "changed"):
            self.read(self.opener(final_info=dict(self.info, version="2")))

    def test_permissions_changed_during_transfer_are_rejected(self):
        with self.assertRaisesRegex(p.Blocked, "changed"):
            self.read(self.opener(final_acl={"permissions": self.acl["permissions"][:1]}))

    def test_identifier_does_not_allow_url_injection(self):
        op = self.opener()
        with self.assertRaisesRegex(p.Blocked, "not configured"):
            self.read(op, "https://unrelated.invalid/file")
        op.open.assert_not_called()

    def test_changed_png_cannot_pass_signed_approval(self):
        with self.assertRaisesRegex(p.Blocked, "PNG"):
            self.check(self.build(png=self.png[:-1] + b"y"))

    def test_non_exact_or_compressed_archive_is_rejected(self):
        for package in (self.build(extra="../unapproved"), self.build(compression=zipfile.ZIP_DEFLATED)):
            with self.assertRaisesRegex(p.Blocked, "contents"):
                self.check(package)

    def test_exact_approval_can_preflight_before_posting_minute(self):
        early = dt.datetime.fromisoformat("2026-12-04T18:52:00+05:30")
        self.assertEqual(self.check(now=early)["status"], "private_handoff_dry_run")

    def test_future_approval_is_not_accepted(self):
        before_approval = dt.datetime.fromisoformat("2026-12-04T18:51:59+05:30")
        with self.assertRaisesRegex(p.Blocked, "Approval time"):
            self.check(now=before_approval)

    def test_wrong_slot_or_late_package_is_rejected(self):
        with self.assertRaisesRegex(p.Blocked, "requested run"):
            self.check(slot="2026-12-04-0800")
        with self.assertRaisesRegex(p.Blocked, "posting minute"):
            self.check(now=self.now + dt.timedelta(minutes=1))


if __name__ == "__main__":
    unittest.main()
