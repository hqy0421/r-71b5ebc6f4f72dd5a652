from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from hearingproof.service import Hearing
from hearingproof.storage.ledger import RuleError


AUTHOR = {"actor": "Editor", "reason": "Verified by listening"}


class SyncCalibrationTest(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.hearing = Hearing(Path(self.folder.name) / "hearing.sqlite")
        self.send("recognize")

    def send(self, path, **body):
        return self.hearing.post(path.split("/"), body)[1]

    def view(self, path):
        return self.hearing.get(path.split("/"), "")[1]

    def accept_draft3(self, **fields):
        return self.send("review/draft-3", action="accept", **AUTHOR, **fields)["revisions"][0]

    def calibrate(self, points):
        return self.send("tools/sync", **AUTHOR, points=points)

    def plan(self, quote):
        return {"title": "North Bank minutes",
                "sections": [{"title": "Public testimony", "quote_ids": [quote["id"]]}]}

    def test_quote_spanning_a_sync_point_maps_each_end_in_its_own_segment(self):
        row = self.accept_draft3(start_ms=9000, end_ms=10500)
        quote = self.send("quotes", revision_id=row["id"], **AUTHOR)
        calibration = self.calibrate({"public": [
            {"transcript_ms": 7000, "recording_ms": 7000},
            {"transcript_ms": 10000, "recording_ms": 10300},
        ]})
        preview = self.send("preview", **self.plan(quote))
        anchor = preview["sections"][0]["citations"][0]["anchor"]
        # Start 9000 sits in the drift segment: 7000 + 2000 * 300/3000 = 9200,
        # not the 9300 a single offset would give. End 10500 lies beyond the
        # last point and holds the verified +300 offset.
        self.assertEqual((anchor["start_ms"], anchor["end_ms"]), (9200, 10800))
        self.assertEqual((anchor["transcript_start_ms"], anchor["transcript_end_ms"]), (9000, 10500))
        self.assertEqual(anchor["calibration"], calibration["id"])
        self.assertEqual(preview["calibration"], calibration["id"])

    def test_identity_mapping_without_sync_points(self):
        row = self.accept_draft3()
        quote = self.send("quotes", revision_id=row["id"], **AUTHOR)
        preview = self.send("preview", **self.plan(quote))
        anchor = preview["sections"][0]["citations"][0]["anchor"]
        self.assertEqual((anchor["start_ms"], anchor["end_ms"]), (7300, 10500))
        self.assertIsNone(anchor["calibration"])
        self.assertIsNone(preview["calibration"])

    def test_publication_must_match_the_auditioned_calibration(self):
        row = self.accept_draft3()
        quote = self.send("quotes", revision_id=row["id"], **AUTHOR)
        plan = self.plan(quote)
        auditioned = self.send("preview", **plan)
        self.calibrate({"public": [
            {"transcript_ms": 7000, "recording_ms": 7000},
            {"transcript_ms": 10000, "recording_ms": 10300},
        ]})
        with self.assertRaises(RuleError) as error:
            self.send("editions", **plan, **AUTHOR, expected_calibration=auditioned["calibration"])
        self.assertEqual(error.exception.status, 409)
        fresh = self.send("preview", **plan)
        edition = self.send("editions", **plan, **AUTHOR, expected_calibration=fresh["calibration"])
        self.assertEqual(edition["sections"][0]["citations"][0]["anchor"],
                         fresh["sections"][0]["citations"][0]["anchor"])
        self.assertEqual(edition["calibration"], fresh["calibration"])

    def test_recalibration_never_moves_a_published_edition(self):
        row = self.accept_draft3()
        quote = self.send("quotes", revision_id=row["id"], **AUTHOR)
        plan = self.plan(quote)
        first = self.calibrate({"public": [
            {"transcript_ms": 7000, "recording_ms": 7000},
            {"transcript_ms": 10000, "recording_ms": 10300},
        ]})
        edition = self.send("editions", **plan, **AUTHOR)
        published = edition["sections"][0]["citations"][0]["anchor"]
        self.assertEqual((published["start_ms"], published["end_ms"]), (7330, 10800))
        # The editor hears a new reference point and revises the calibration.
        second = self.calibrate({"public": [
            {"transcript_ms": 7000, "recording_ms": 7000},
            {"transcript_ms": 10000, "recording_ms": 10200},
            {"transcript_ms": 11000, "recording_ms": 11400},
        ]})
        self.assertEqual(self.view("tools/sync")["current"], second["id"])
        shifted = self.send("preview", **plan)["sections"][0]["citations"][0]["anchor"]
        self.assertEqual((shifted["start_ms"], shifted["end_ms"]), (7320, 10800))
        self.assertEqual(shifted["calibration"], second["id"])
        # The old edition still replays the calibration of its time.
        stored = self.view(f"editions/{edition['id']}")
        self.assertEqual(stored["sections"][0]["citations"][0]["anchor"], published)
        self.assertEqual(stored["calibration"], first["id"])

    def test_sync_points_are_validated(self):
        backwards = [{"transcript_ms": 5000, "recording_ms": 6000},
                     {"transcript_ms": 7000, "recording_ms": 5500}]
        with self.assertRaises(RuleError):
            self.calibrate({"public": backwards})
        repeated = [{"transcript_ms": 5000, "recording_ms": 5000},
                    {"transcript_ms": 5000, "recording_ms": 5100}]
        with self.assertRaises(RuleError):
            self.calibrate({"public": repeated})
        with self.assertRaises(RuleError):
            self.calibrate({"hidden": []})
        with self.assertRaises(RuleError):
            self.calibrate({"public": [{"transcript_ms": 5000, "recording_ms": 12001}]})
        with self.assertRaises(RuleError):
            self.send("tools/sync", points={"public": []})
        self.assertEqual(self.view("tools/sync"), {"current": None, "versions": []})

    def test_calibration_mapping_outside_the_recording_is_flagged(self):
        row = self.accept_draft3()
        quote = self.send("quotes", revision_id=row["id"], **AUTHOR)
        plan = self.plan(quote)
        self.calibrate({"public": [{"transcript_ms": 10000, "recording_ms": 12000}]})
        with self.assertRaises(RuleError) as error:
            self.send("preview", **plan)
        self.assertIn("sync point", str(error.exception))
        listed = self.view("tools/quotes")["quotes"][0]
        self.assertIn("sync_error", listed)
        # A new verified point near the end repairs the map.
        self.calibrate({"public": [
            {"transcript_ms": 10000, "recording_ms": 11000},
            {"transcript_ms": 10500, "recording_ms": 11500},
        ]})
        anchor = self.send("preview", **plan)["sections"][0]["citations"][0]["anchor"]
        self.assertEqual((anchor["start_ms"], anchor["end_ms"]), (8030, 11500))
