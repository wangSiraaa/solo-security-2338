"""The counter at return is final for the player and the issue desk."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from licensing.clock import SimClock
from licensing.desk import Desk
from licensing.model import LeaseScope, ReturnStatus
from licensing.player import Player


class SealedReturnTest(unittest.TestCase):
    def test_sealing_stops_new_opens_and_finalizes_consumed_credits(self):
        clock = SimClock()
        desk = Desk(clock, {"ch2": 4})
        player = Player("fixture-seal", clock)
        player.online = True
        lease = desk.issue_lease(
            "ch2", player.device_id, "fixture-reader", 3, LeaseScope.FULL, 900
        ).lease
        player.bind(lease)
        player.prefetch(lease.lease_id)
        self.assertTrue(player.open(lease.lease_id, "ch2.s1"))
        self.assertTrue(player.seal(lease.lease_id))
        self.assertFalse(player.open(lease.lease_id, "ch2.s2"))
        proof = player.return_proof(lease.lease_id)
        result = desk.settle_return(proof)
        self.assertTrue(result.ok)
        self.assertEqual(result.receipt.status, ReturnStatus.SETTLED)
        self.assertEqual(result.receipt.credits_returned, 2)
        self.assertEqual(desk.pool_status()["ch2"]["available"], 3)


if __name__ == "__main__":
    unittest.main()
