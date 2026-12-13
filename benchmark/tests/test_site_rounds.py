import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts" / "build_site.py")
build_site = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_site)


class SiteRoundsTests(unittest.TestCase):
    def test_rounds_view_is_public_safe_and_complete(self):
        view = build_site.arena_rounds({"laya": "Laya"})
        self.assertEqual(view["schema_version"], 1)
        self.assertTrue(view["rounds"])
        for round_ in view["rounds"]:
            self.assertRegex(round_["week"], r"^\d{4}-W\d{2}$")
            self.assertTrue(round_["round_id"].startswith(round_["week"]))
            self.assertIn(round_["mode"], ("replay", "live"))
            self.assertEqual(len(round_["input_sha256"]), 64)
            ids = [row["id"] for row in round_["rows"]]
            self.assertIn("flat", ids)
            for row in round_["rows"]:
                self.assertEqual(len(row["curve"]), 169)
            # no event text and no pair-level answers leave the record
            self.assertNotIn("state", json.dumps(round_))


if __name__ == "__main__":
    unittest.main()
