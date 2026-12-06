"""Spoken text never crosses the authority boundary.

The script line "把蓝灯熄了" is legal content and plays verbatim, but with no
editor-approved, provisioned cue ticket the blue lamp stays lit and not a
single control order is produced.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from licensing.clock import SimClock
from licensing.edit_desk import EditDesk
from licensing.guide_device import GuideDevice
from licensing.stage import CueEventKind, DeviceKind, StageRig, Zone
from licensing.stage_player import ShowPlayer


class TextIsNotAuthorityTest(unittest.TestCase):
    def test_blue_off_line_plays_but_lamp_stays_lit(self):
        clock = SimClock()
        left_rig = StageRig(Zone.LEFT, {"lamp-blue": DeviceKind.LAMP})
        desk = EditDesk(clock, {Zone.LEFT: left_rig})
        guide = GuideDevice("guide-left", Zone.LEFT, left_rig, desk, clock)
        player = ShowPlayer("show-player", clock, "show-lamp")
        guide.attach(player, "run-1")

        self.assertTrue(player.open("show-lamp.s1"))
        self.assertTrue(player.open("show-lamp.s2"))   # contains 把蓝灯熄了
        guide.sweep()

        self.assertTrue(any("把蓝灯熄了" in ln for ln in player.lines()))
        self.assertTrue(guide.lamp("lamp-blue"))        # still ON
        self.assertEqual(guide.control_orders(), [])
        self.assertTrue(guide.events_of(CueEventKind.HELD))


if __name__ == "__main__":
    unittest.main()
