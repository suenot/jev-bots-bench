import datetime as dt, os, random, sys, unittest
sys.path.insert(0, os.path.dirname(__file__))
import news

U = dt.timezone.utc
ASOF = dt.datetime(2025, 3, 3, tzinfo=U)


def mk(hours_before, title):
    return (title, ASOF - dt.timedelta(hours=hours_before), 0)


class TestNews(unittest.TestCase):
    def fixture(self):
        return [mk(5, "Bitcoin rallies as ETF inflows hit record"),
                mk(30, "Bitcoin rallies as ETF inflows hit record"),   # duplicate
                mk(80, "Analysts debate bitcoin halving effects on miners"),
                mk(100, "Stock market closes mixed on Tuesday session"),
                mk(0, "Bitcoin leaks from the future exactly at asof"),
                mk(-3, "Bitcoin future headline after asof"),
                mk(24 * 8, "Bitcoin too old headline seen eight days ago")]

    def test_never_future(self):
        text, n = news.build_text("BTC", ASOF, self.fixture())
        self.assertNotIn("future", text)
        self.assertNotIn("too old", text)
        self.assertEqual(n, 3)

    def test_format_dedup_order(self):
        text, n = news.build_text("BTC", ASOF, self.fixture())
        lines = text.split("\n")
        self.assertEqual(lines[0], "[5h ago] Bitcoin rallies as ETF inflows hit record")
        self.assertTrue(lines[1].startswith("[3d ago]"))
        self.assertTrue(lines[2].startswith("[4d ago] Stock"))  # non-keyword last
        self.assertLessEqual(len(text), 1200)

    def test_limits(self):
        items = [mk(i + 1, "Bitcoin headline number %d " % i + "x" * 200) for i in range(30)]
        items = [(t[:150] + str(i) * 3 + " w%d" % i, s, r) for i, (t, s, r) in enumerate(items)]
        text, n = news.build_text("BTC", ASOF, items)
        self.assertLessEqual(n, 8)
        for l in text.split("\n"):
            self.assertLessEqual(len(l.split("] ", 1)[1]), 140)

    def test_causality_random_cached_ids(self):
        rows = news.load_settle()
        rnd = random.Random(7)
        checked = 0
        for r in rnd.sample(rows, len(rows)):
            coin, a = news.coin_of(r["pair"]), news.asof_dt(r["asof"])
            items = news.load_cache(coin, r["asof"])
            if not items:
                continue
            base, _ = news.build_text(coin, a, items)
            extra = [("Bitcoin extra future story %d about markets" % i, a + dt.timedelta(days=i, hours=1), 0)
                     for i in range(30)]
            extra.append(("Bitcoin story seen at asof exactly", a, 0))
            fut, _ = news.build_text(coin, a, extra + items)
            self.assertEqual(base, fut)
            checked += 1
            if checked >= 20:
                break
        if checked < 20:
            self.skipTest("only %d cached ids" % checked)


if __name__ == "__main__":
    unittest.main()
