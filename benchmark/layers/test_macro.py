import json
import random
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import macro  # noqa: E402

DATA = None


def data():
    global DATA
    if DATA is None:
        DATA = macro.Data.load(macro.DEF_CBOE, macro.DEF_FRED)
    return DATA


def asofs():
    out = set()
    with open(macro.DEF_SETTLE) as fh:
        for line in fh:
            out.add(json.loads(line)["asof"][:10])
    return sorted(out)


def cut(d, asof, extra_days):
    """Copy of the data keeping only keys < asof + extra_days."""
    lim = asof + timedelta(days=extra_days)
    f = lambda s: {k: v for k, v in s.items() if k < lim}
    return macro.Data(f(d.spx), f(d.vix), f(d.vvix), f(d.dgs10))


def poison(d, asof):
    """Future values (>= asof) wildly changed; FRED values from the previous weekday on too."""
    cutf = macro.prev_weekday(asof)
    spx = {k: (v * 7 if k >= asof else v) for k, v in d.spx.items()}
    vix = {k: ((v[0] * 3, v[1] * 3, v[2] * 3, v[3] * 3) if k >= asof else v) for k, v in d.vix.items()}
    vvix = {k: (v * 5 if k >= asof else v) for k, v in d.vvix.items()}
    dgs = {k: (v + 9 if k >= cutf else v) for k, v in d.dgs10.items()}
    return macro.Data(spx, vix, vvix, dgs)


class MacroCausality(unittest.TestCase):
    def sample(self):
        a = [date.fromisoformat(x) for x in asofs()]
        return random.Random(7).sample(a, min(25, len(a)))

    def test_future_30_days_does_not_change_text(self):
        d = data()
        for a in self.sample():
            t0 = macro.build_text(cut(d, a, 0), a)
            t1 = macro.build_text(cut(d, a, 30), a)
            self.assertIsNotNone(t0, a)
            self.assertEqual(t0, t1, a)

    def test_poisoned_future_does_not_change_text(self):
        d = data()
        for a in self.sample():
            self.assertEqual(macro.build_text(d, a), macro.build_text(poison(d, a), a), a)

    def test_blind_and_length(self):
        d = data()
        for a in self.sample():
            text = macro.build_text(d, a)[0]
            self.assertLessEqual(len(text), 1200)
            self.assertIsNone(re.search(r"(19|20)\d\d", text), text)
            self.assertNotIn("USDT", text)
            self.assertIn("CP-09", text)
            self.assertIn("Regime:", text)

    def test_deterministic(self):
        d = data()
        a = self.sample()[0]
        self.assertEqual(macro.build_text(d, a), macro.build_text(d, a))


class MacroUnits(unittest.TestCase):
    def test_prev_weekday(self):
        self.assertEqual(macro.prev_weekday(date(2025, 3, 3)), date(2025, 2, 28))  # Monday -> Friday
        self.assertEqual(macro.prev_weekday(date(2025, 3, 4)), date(2025, 3, 3))

    def test_monday_uses_friday_cboe_thursday_fred(self):
        d = data()
        a = date(2025, 3, 3)
        self.assertEqual(macro._upto(d.spx, a)[-1][0], date(2025, 2, 28))
        self.assertEqual(macro._upto(d.dgs10, macro.prev_weekday(a))[-1][0], date(2025, 2, 27))

    def test_sig3_pct(self):
        self.assertEqual(macro.pct(0.012345), "+1.23%")
        self.assertEqual(macro.pct(-0.05), "-5%")
        self.assertEqual(macro.pct(0.0), "0%")

    def test_vix_bucket(self):
        self.assertEqual([macro.vix_bucket(x) for x in (14.9, 15, 20, 25, 35)],
                         ["below 15", "15-20", "20-25", "25-35", "above 35"])


if __name__ == "__main__":
    unittest.main()
