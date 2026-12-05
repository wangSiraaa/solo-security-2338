"""A live taster never becomes one of the cached normal segments."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from licensing.clock import SimClock
from licensing.desk import Desk
from licensing.model import LeaseScope
from licensing.player import Player


class CacheBoundaryTest(unittest.TestCase):
    def test_live_taster_does_not_cross_the_offline_boundary(self):
        clock = SimClock()
        desk = Desk(clock, {"ch1": 2})
        player = Player("fixture-cache", clock)
        player.online = True
        lease = desk.issue_lease(
            "ch1", player.device_id, "fixture-reader", 2, LeaseScope.FULL, 900
        ).lease
        player.bind(lease)
        self.assertTrue(player.play_live(lease.lease_id, "ch1.s0"))
        self.assertEqual(player.receive_until(lease.lease_id, 1), ["ch1.s1"])
        player.online = False
        self.assertFalse(player.play_live(lease.lease_id, "ch1.s0"))
        self.assertEqual(player.cached_segments(lease.lease_id), ["ch1.s1"])
        self.assertTrue(player.open(lease.lease_id, "ch1.s1"))


if __name__ == "__main__":
    unittest.main()
