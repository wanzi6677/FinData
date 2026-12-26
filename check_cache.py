import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import planner

Q = "按过去60期涨幅选3只，每20期调仓"
PLAN = dict(metric="momentum",lookback=60,hold=20,count=3)
REPLY = {"content":json.dumps(PLAN)}


class CacheTests(unittest.TestCase):
    def test_hit(self):
        cache=Mock()
        cache.get.return_value=json.dumps(PLAN)
        p=planner.Planner(Mock(),cache)
        self.assertEqual(p.resolve(Q),(PLAN,"hit"))
        p.chat.assert_not_called()
        self.assertNotIn(Q,planner.key_for(Q))
        self.assertNotEqual(planner.key_for(Q),planner.key_for(Q+"。"))

    def test_bad_record(self):
        cache=Mock()
        cache.get.return_value=json.dumps(PLAN|{"count":2})
        p=planner.Planner(Mock(return_value=REPLY),cache)
        self.assertEqual(p.resolve(Q),(PLAN,"miss"))
        cache.set.assert_called_once_with(planner.key_for(Q),json.dumps(PLAN),ex=600)

    def test_failure_not_cached(self):
        cache=Mock()
        cache.get.return_value=None
        p=planner.Planner(Mock(side_effect=[ValueError("bad plan"),REPLY]),cache)
        with self.assertRaises(ValueError):
            p.resolve(Q)
        cache.set.assert_not_called()
        self.assertEqual(p.resolve(Q),(PLAN,"miss"))

    def test_outage(self):
        for phase in ("get","set"):
            cache=Mock()
            cache.get.return_value=None
            getattr(cache,phase).side_effect=planner.RedisError("down")
            p=planner.Planner(Mock(return_value=REPLY),cache)
            self.assertEqual(p.resolve(Q),(PLAN,"bypass"))
            p.chat.assert_called_once()

    def test_concurrent(self):
        gate=Barrier(8)
        def slow(*args,**kwargs):
            time.sleep(.15)
            return REPLY
        p=planner.Planner(Mock(side_effect=slow))
        def request(_):
            gate.wait(timeout=3)
            return p.resolve(Q)[1]
        with ThreadPoolExecutor(8) as pool:
            results=list(pool.map(request,range(8)))
        self.assertEqual(results.count("joined"),7)
        self.assertFalse(p.pending)
        p.chat.assert_called_once()


if __name__=="__main__":
    unittest.main()
