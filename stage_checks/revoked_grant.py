"""A retained ticket without local device control must not move a lamp.

The cue ticket is still provisioned, but the on-duty attendant's local
ControlGrant is revoked. The guide device then REFUSES the cue when the bound
segment really plays; re-issuing a grant lets the same ticket work in a new
run.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from licensing.clock import SimClock
from licensing.edit_desk import EditDesk
from licensing.guide_device import GuideDevice
from licensing.stage import CueEventKind, CueVerb, DeviceKind, StageRig, Zone
from licensing.stage_player import ShowPlayer


class GrantRevocationTest(unittest.TestCase):
    def test_revoking_grant_blocks_kept_ticket(self):
        clock = SimClock()
        left_rig = StageRig(Zone.LEFT, {"lamp-blue": DeviceKind.LAMP})
        desk = EditDesk(clock, {Zone.LEFT: left_rig})
        guide = GuideDevice("guide-left", Zone.LEFT, left_rig, desk, clock)
        player = ShowPlayer("show-player", clock, "show-lamp")
        guide.attach(player, "run-1")

        filed = desk.file_cue("show-lamp", "show-lamp.s2", Zone.LEFT,
                              "lamp-blue", CueVerb.OFF)
        ticket = desk.approve_cue(filed.cue.cue_id).ticket
        self.assertTrue(guide.provision(ticket))
        grant = desk.issue_grant(Zone.LEFT, "attendant-li", ["lamp-blue"])
        self.assertTrue(guide.accept_grant(grant.grant))

        notice = desk.revoke_grant(grant.grant.grant_id).notice
        self.assertTrue(guide.accept_revocation(notice))
        self.assertIn(ticket.ticket_id, guide.provisioned_ticket_ids())  # kept
        self.assertFalse(guide.has_authority_for("lamp-blue"))

        player.open("show-lamp.s2")
        guide.sweep()
        self.assertTrue(guide.lamp("lamp-blue"))
        self.assertTrue(any(e.kind == CueEventKind.REFUSED
                            and "authority withdrawn" in e.detail
                            for e in guide.events))


if __name__ == "__main__":
    unittest.main()
