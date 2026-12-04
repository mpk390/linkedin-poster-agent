import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from app import direct_linkedin as p

KEY = b"synthetic test key that is at least 32 bytes"
POSTER = bytes.fromhex("89504e470d0a1a0a") + b"test bytes"
PROFILE = "test_subject"
TEST_URL = "https://www.linkedin.com/feed/update/urn:li:share:123/"


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "ledger"
        self.bundle = {
            "version": 1, "decision": "approved", "date_ist": "2026-12-04",
            "slot_ist": "08:00", "approved_at": "2026-12-04T07:55:00+05:30",
            "approval_message_id": "synthetic", "profile_sub": PROFILE,
            "caption": "Exact caption\n\n#Example", "poster_sha256": p.digest(POSTER),
        }
        self.client = Mock()
        self.client.upload.return_value = "urn:li:image:synthetic"
        self.client.post.return_value = TEST_URL
        self.when = dt.datetime.fromisoformat("2026-12-04T08:00:12+05:30")

    def call(self, *, live=True, poster=POSTER, signature=None, profile=PROFILE, now=None):
        return p.publish(self.bundle, signature or p.sign(self.bundle, KEY), poster, KEY,
                         profile, self.ledger, client=self.client, live=live,
                         clock=lambda: now or self.when)

    def test_dry_run_uses_no_network_or_ledger(self):
        self.assertEqual(self.call(live=False)["status"], "dry_run")
        self.assertEqual(self.client.mock_calls, [])
        self.assertFalse(self.ledger.exists())

    def test_posts_exact_caption_and_image_with_verified_author(self):
        self.assertEqual(self.call()["url"], TEST_URL)
        self.client.identify.assert_called_once_with(PROFILE)
        self.client.upload.assert_called_once_with("urn:li:person:" + PROFILE, POSTER)
        self.client.post.assert_called_once_with("urn:li:person:" + PROFILE,
                                                self.bundle["caption"], "urn:li:image:synthetic")
        self.assertEqual(json.loads((self.ledger / "2026-12-04-0800.json").read_text())["url"], TEST_URL)

    def test_changed_caption_invalidates_signature(self):
        s = p.sign(self.bundle, KEY)
        self.bundle["caption"] = "changed"
        with self.assertRaisesRegex(p.Blocked, "signature"):
            self.call(signature=s)
        self.assertEqual(self.client.mock_calls, [])

    def test_changed_poster_is_blocked(self):
        with self.assertRaisesRegex(p.Blocked, "PNG"):
            self.call(poster=POSTER + b"changed")
        self.assertEqual(self.client.mock_calls, [])

    def test_skip_is_blocked_even_when_signed(self):
        self.bundle["decision"] = "skip"
        with self.assertRaises(p.Blocked):
            self.call()
        self.assertEqual(self.client.mock_calls, [])

    def test_early_and_late_runs_are_blocked(self):
        for offset in (-30, 60):
            with self.subTest(offset=offset), self.assertRaisesRegex(p.Blocked, "posting minute"):
                self.call(now=self.when + dt.timedelta(seconds=offset))
        self.assertEqual(self.client.mock_calls, [])

    def test_approval_outside_window_is_blocked(self):
        for value in ("2026-12-04T07:49:59+05:30", "2026-12-04T08:00:00+05:30"):
            self.bundle["approved_at"] = value
            with self.subTest(value=value), self.assertRaisesRegex(p.Blocked, "ten minutes"):
                self.call()
        self.assertEqual(self.client.mock_calls, [])

    def test_configured_profile_mismatch_is_blocked(self):
        with self.assertRaisesRegex(p.Blocked, "destination"):
            self.call(profile="not_the_owner")
        self.assertEqual(self.client.mock_calls, [])

    def test_failed_profile_detection_does_not_upload_or_post(self):
        self.client.identify.side_effect = p.Blocked("Profile mismatch.")
        with self.assertRaises(p.Blocked):
            self.call()
        self.client.upload.assert_not_called()
        self.client.post.assert_not_called()
        self.assertFalse((self.ledger / "2026-12-04-0800.started").exists())

    def test_pre_submission_upload_failure_may_be_reconciled_within_slot(self):
        self.client.upload.side_effect = p.Blocked("Pre-submission upload failed.")
        with self.assertRaisesRegex(p.Blocked, "upload failed"):
            self.call()
        self.client.post.assert_not_called()
        self.assertFalse((self.ledger / "2026-12-04-0800.started").exists())
        self.client.upload.side_effect = None
        self.assertEqual(self.call()["status"], "published")
        self.client.post.assert_called_once()

    def test_slot_expiring_during_upload_does_not_submit_or_mark(self):
        when = self.when
        times = iter([when, when, when + dt.timedelta(minutes=1)])
        with self.assertRaisesRegex(p.Blocked, "posting minute"):
            p.publish(self.bundle, p.sign(self.bundle, KEY), POSTER, KEY, PROFILE, self.ledger,
                      client=self.client, live=True, clock=lambda: next(times))
        self.client.post.assert_not_called()
        self.assertFalse((self.ledger / "2026-12-04-0800.started").exists())

    def test_ambiguous_post_is_not_retried(self):
        self.client.post.side_effect = p.Blocked("No verifiable result")
        with self.assertRaises(p.Blocked):
            self.call()
        with self.assertRaisesRegex(p.Blocked, "already attempted"):
            self.call()
        self.client.post.assert_called_once()
        self.assertTrue((self.ledger / "2026-12-04-0800.started").is_file())
        self.assertFalse((self.ledger / "2026-12-04-0800.json").exists())

    def test_two_slots_per_ist_date_and_duplicate_block(self):
        self.assertEqual(self.call()["slot"], "2026-12-04-0800")
        with self.assertRaisesRegex(p.Blocked, "already attempted"):
            self.call()
        self.bundle.update(slot_ist="19:00", approved_at="2026-12-04T18:52:00+05:30")
        self.assertEqual(self.call(now=self.when.replace(hour=19))["slot"], "2026-12-04-1900")
        self.assertEqual(self.client.post.call_count, 2)

    def test_upload_destination_is_restricted_before_sending_bytes(self):
        li = p.LinkedIn("synthetic")
        li.request = Mock(return_value=({}, json.dumps({"value": {
            "uploadUrl": "https://unrelated.example/dms-uploads/anything",
            "image": "urn:li:image:safe"}}).encode()))
        with self.assertRaisesRegex(p.Blocked, "recognized"):
            li.upload("urn:li:person:" + PROFILE, POSTER)
        li.request.assert_called_once()

    def test_no_provider_receipt_means_no_confirmed_post(self):
        li = p.LinkedIn("synthetic")
        li.request = Mock(return_value=({}, b""))
        with self.assertRaisesRegex(p.Blocked, "no usable post ID"):
            li.post("urn:li:person:" + PROFILE, "caption", "urn:li:image:synthetic")


if __name__ == "__main__":
    unittest.main()
