"""Acceptance tests for the guided-tour cue / electronic-ticket system.

Run:  python3 -m unittest tests.test_stage_cues -v

The narrative requirements, mapped one-to-one onto tests:
  * text is not authority: "把蓝灯熄了" plays, nothing moves without a ticket
  * an editor-filed, approved cue + local grant + real playback event fires
  * right zone can never take lamp authority (only the simulated sign)
  * keeping the ticket but withdrawing the on-duty grant blocks the action
  * idempotent per run; resume after a disconnect still fires exactly once
  * offline portable tickets survive a tunnel; late make-up cues become MISSED
  * tampered / wrong-zone / expired tickets are refused and leave the rig still
  * unlanded actions are re-adapted only as brand-new cues, never rewritten
"""
from __future__ import annotations

import unittest
from dataclasses import replace

from licensing.clock import SimClock
from licensing.crypto import TOY_DESK_SECRET, mac
from licensing.edit_desk import EditDesk
from licensing.guide_device import GuideDevice
from licensing.stage import (
    ControlGrant,
    CueEventKind,
    CueState,
    CueVerb,
    DeviceKind,
    StageRig,
    Zone,
)
from licensing.stage_content import show as get_show
from licensing.stage_player import ShowPlayer

SHOW = "show-lamp"
BLUE = "lamp-blue"
RED = "lamp-red"
SIGN = "sign-swing"


def build():
    clock = SimClock(0)
    left_rig = StageRig(Zone.LEFT, {BLUE: DeviceKind.LAMP, RED: DeviceKind.LAMP})
    right_rig = StageRig(Zone.RIGHT, {SIGN: DeviceKind.SIGN})
    desk = EditDesk(clock, {Zone.LEFT: left_rig, Zone.RIGHT: right_rig})
    left = GuideDevice("guide-left", Zone.LEFT, left_rig, desk, clock)
    right = GuideDevice("guide-right", Zone.RIGHT, right_rig, desk, clock)
    player = ShowPlayer("show-player", clock, SHOW)
    left.attach(player, "run-1")
    right.attach(player, "run-1")
    left.online = right.online = True
    return clock, desk, left, right, player


def ticket_for(desk, seg_id, zone, device_id, verb):
    res = desk.file_cue(SHOW, seg_id, zone, device_id, verb)
    assert res.ok, res.message
    appr = desk.approve_cue(res.cue.cue_id)
    assert appr.ok, appr.message
    return appr.ticket


class TestTextIsNotAuthority(unittest.TestCase):
    def test_spoken_blue_off_plays_but_lamp_stays_lit_without_ticket(self):
        clock, desk, left, right, player = build()
        # s2 legally contains "把蓝灯熄了". No cue has been filed at all.
        self.assertTrue(player.open("show-lamp.s1"))
        self.assertTrue(player.open("show-lamp.s2"))
        left.sweep()
        # The script line was really spoken...
        self.assertTrue(any("把蓝灯熄了" in ln for ln in player.lines()))
        # ...but the blue lamp is still ON and no control order exists.
        self.assertTrue(left.lamp(BLUE))
        self.assertEqual(left.control_orders(), [])
        held = left.events_of(CueEventKind.HELD)
        self.assertTrue(held)
        self.assertIn("no approved", held[0].detail)

    def test_rejected_filed_cue_cannot_control_anything(self):
        clock, desk, left, right, player = build()
        res = desk.file_cue(SHOW, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        self.assertTrue(desk.reject_cue(res.cue.cue_id, "not this performance").ok)
        self.assertEqual(res.cue.state, CueState.REJECTED)
        grant = desk.issue_grant(Zone.LEFT, "attendant-li", [BLUE, RED]).grant
        self.assertTrue(left.accept_grant(grant))
        player.open("show-lamp.s2")
        left.sweep()
        self.assertTrue(left.lamp(BLUE))          # still lit


class TestApprovedCueFiresOnRealPlayback(unittest.TestCase):
    def test_full_chain_turns_blue_lamp_off_at_s2(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        self.assertTrue(left.provision(ticket))
        grant = desk.issue_grant(Zone.LEFT, "attendant-li", [BLUE, RED]).grant
        self.assertTrue(left.accept_grant(grant))

        # Before the bound segment is actually played: nothing happens.
        player.open("show-lamp.s1")
        left.sweep()
        self.assertTrue(left.lamp(BLUE))

        # Real playback reaching s2 is the trigger.
        player.open("show-lamp.s2")
        left.sweep()
        self.assertFalse(left.lamp(BLUE))         # the blue lamp is really off
        orders = left.control_orders()
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0].reason, "open")
        self.assertEqual(orders[0].ticket_id, ticket.ticket_id)
        fires = left.events_of(CueEventKind.OPEN_FIRE)
        self.assertEqual(len(fires), 1)

    def test_ticket_provisioned_but_event_never_arrives_does_not_fire(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s3", Zone.LEFT, BLUE, CueVerb.OFF)
        left.provision(ticket)
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        player.open("show-lamp.s1")
        player.open("show-lamp.s2")
        left.sweep()
        self.assertTrue(left.lamp(BLUE))          # s3 never played -> still lit


class TestZoneAndLocalAuthority(unittest.TestCase):
    def test_right_zone_cannot_file_or_execute_lamp_action(self):
        clock, desk, left, right, player = build()
        # Filing a lamp cue against the right rig is structurally refused.
        bad = desk.file_cue(SHOW, "show-lamp.s2", Zone.RIGHT, SIGN, CueVerb.OFF)
        self.assertFalse(bad.ok)
        self.assertIn("cannot take verb", bad.message)

        # A left-zone lamp ticket presented to the right device is rejected.
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        self.assertFalse(right.provision(ticket))
        self.assertEqual(right.provisioned_ticket_ids(), set())

    def test_right_zone_sign_swing_works_with_its_own_grant(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s4", Zone.RIGHT, SIGN, CueVerb.SWING)
        self.assertTrue(right.provision(ticket))
        self.assertTrue(right.accept_grant(
            desk.issue_grant(Zone.RIGHT, "attendant-wang", [SIGN]).grant))
        player.open("show-lamp.s4")
        right.sweep()
        self.assertTrue(right.sign(SIGN))

    def test_withdrawing_local_grant_blocks_action_while_ticket_is_kept(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        left.provision(ticket)
        grant_res = desk.issue_grant(Zone.LEFT, "attendant-li", [BLUE])
        self.assertTrue(left.accept_grant(grant_res.grant))

        # End the attendant's shift: ticket retained, local control withdrawn.
        rev = desk.revoke_grant(grant_res.grant.grant_id)
        self.assertTrue(rev.ok)
        self.assertTrue(left.accept_revocation(rev.notice))
        self.assertIn(ticket.ticket_id, left.provisioned_ticket_ids())
        self.assertFalse(left.has_authority_for(BLUE))

        player.open("show-lamp.s2")
        left.sweep()
        self.assertTrue(left.lamp(BLUE))          # action blocked
        refused = left.events_of(CueEventKind.REFUSED)
        self.assertTrue(any("authority withdrawn" in e.detail for e in refused))

        # Re-issue a grant to a new on-duty attendant: same ticket now works.
        grant2 = desk.issue_grant(Zone.LEFT, "attendant-zhao", [BLUE]).grant
        self.assertTrue(left.accept_grant(grant2))
        left.reset_run("run-2")
        player2 = ShowPlayer("show-player-2", clock, SHOW)
        left.attach(player2, "run-2")
        player2.open("show-lamp.s2")
        left.sweep()
        self.assertFalse(left.lamp(BLUE))


class TestTicketIntegrity(unittest.TestCase):
    def test_tampered_ticket_fails_signature_and_moves_nothing(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE, RED]).grant)
        tampered = replace(ticket, verb=CueVerb.ON)          # keep old signature
        self.assertFalse(left.provision(tampered))
        # Even if planted into the store, sweep must reject it.
        left._tickets[tampered.ticket_id] = tampered
        left._by_seg.setdefault(tampered.seg_id, []).append(tampered.ticket_id)
        player.open("show-lamp.s2")
        left.sweep()
        self.assertTrue(left.lamp(BLUE))
        self.assertTrue(any(e.kind == CueEventKind.REFUSED
                            and "signature" in e.detail
                            for e in left.events))

    def test_ticket_for_another_segment_does_not_fire_here(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s3", Zone.LEFT, BLUE, CueVerb.OFF)
        left.provision(ticket)
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        player.open("show-lamp.s2")          # s2 text asks for blue-off...
        left.sweep()
        self.assertTrue(left.lamp(BLUE))     # ...but the ticket is bound to s3


class TestIdempotencyAndResume(unittest.TestCase):
    def test_cue_fires_once_per_run_then_duplicate_events_are_skipped(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        left.provision(ticket)
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        player.open("show-lamp.s2")
        left.sweep()
        self.assertFalse(left.lamp(BLUE))
        # Re-open the same segment in the same run (e.g. a replay): no second order.
        player.open("show-lamp.s2")
        left.sweep()
        self.assertEqual(len(left.control_orders()), 1)
        self.assertTrue(left.events_of(CueEventKind.DUP_SKIP))

    def test_pause_resume_after_disconnect_fires_on_resume_exactly_once(self):
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        # All fixed cues are carried BEFORE the show while connected.
        self.assertTrue(left.provision(ticket))
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)

        # Half of s2 plays, then the connection drops mid-line.
        self.assertTrue(player.open("show-lamp.s2"))
        self.assertTrue(player.pause())
        left.sweep()                       # OPEN already fires the cue once
        self.assertFalse(left.lamp(BLUE))
        fired_before = len(left.control_orders())

        player.online = False
        left.online = False
        clock.advance(120)                 # inside RESUME_WINDOW
        self.assertTrue(player.resume())  # audience resumes from the pause point
        left.sweep()
        self.assertTrue(left.events_of(CueEventKind.RESUME_FIRE) or
                        left.events_of(CueEventKind.DUP_SKIP))
        # Still exactly one physical order: resume never double-fires.
        self.assertEqual(len(left.control_orders()), fired_before)
        self.assertFalse(left.lamp(BLUE))

    def test_resume_is_what_makes_the_cue_when_open_was_interrupted_first(self):
        """A monitor attached only after the pause has its event cursor past the
        OPEN; the later RESUME event (after the disconnect) is then the trusted
        event that lands the cue."""
        clock, desk, left, right, player = build()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        left.provision(ticket)
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        player.open("show-lamp.s2")
        player.pause()
        # A second rig monitor joins at the pause point; its cursor skips OPEN.
        left_rig = left.rig
        late_monitor = GuideDevice("guide-left-2", Zone.LEFT, left_rig, desk, clock)
        late_monitor.provision(ticket)
        late_monitor.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        late_monitor.attach(player, "run-1b")
        player.online = False
        late_monitor.online = False
        clock.advance(60)
        player.resume()
        late_monitor.sweep()                 # first sweep happens only at resume
        self.assertFalse(late_monitor.lamp(BLUE))
        self.assertTrue(late_monitor.events_of(CueEventKind.RESUME_FIRE))
        self.assertEqual(len(late_monitor.control_orders()), 1)


class TestOfflinePortableTicketsAndLateCues(unittest.TestCase):
    def test_portable_ticket_survives_disconnect_late_cue_misses(self):
        clock, desk, left, right, player = build()
        # Pre-approved fixed cues are carried with the program.
        s2 = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        self.assertTrue(left.provision(s2))
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE, RED]).grant)

        # A make-up cue for s3 is only approved AFTER the device went offline.
        late_res = desk.file_cue(SHOW, "show-lamp.s3", Zone.LEFT, RED, CueVerb.OFF)
        late_ticket = desk.approve_cue(late_res.cue.cue_id).ticket

        player.online = False
        left.online = False
        self.assertFalse(left.provision(late_ticket))   # cannot arrive offline

        player.open("show-lamp.s1")
        player.open("show-lamp.s2")
        player.open("show-lamp.s3")
        left.sweep()
        self.assertFalse(left.lamp(BLUE))               # portable cue landed
        self.assertTrue(left.lamp(RED))                 # late cue never did

        # Reconnect: the device reports the tickets it actually carried; the
        # desk reconciles only the late, never-delivered cue as MISSED.
        left.online = True
        missed = desk.reconcile_late_cues(player.played,
                                          carried_ticket_ids=left.provisioned_ticket_ids())
        self.assertEqual([c.cue_id for c in missed], [late_res.cue.cue_id])
        self.assertEqual(late_res.cue.state, CueState.MISSED)
        # The carried s2 cue stays APPROVED (it fired, but it was never late).
        self.assertEqual(desk.cues["cue-001"].state, CueState.APPROVED)

    def test_late_ticket_after_segment_played_is_refused_even_reconnected(self):
        clock, desk, left, right, player = build()
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE]).grant)
        player.open("show-lamp.s2")
        left.sweep()
        ticket = ticket_for(desk, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
        # Reconnected, but the trigger point is in the past.
        self.assertFalse(left.provision(ticket))
        self.assertTrue(left.lamp(BLUE))

    def test_unlanded_action_can_only_be_readapted_as_a_new_future_cue(self):
        clock, desk, left, right, player = build()
        left.accept_grant(desk.issue_grant(Zone.LEFT, "li", [BLUE, RED]).grant)
        late = desk.file_cue(SHOW, "show-lamp.s2", Zone.LEFT, BLUE,
                             CueVerb.OFF)
        late_ticket = desk.approve_cue(late.cue.cue_id).ticket
        player.open("show-lamp.s2")
        left.sweep()
        self.assertFalse(left.provision(late_ticket))    # s2 already played

        # Adaptation is a NEW cue targeting a future segment (s4), not an edit
        # of the old ticket.
        adapt = ticket_for(desk, "show-lamp.s4", Zone.LEFT, BLUE, CueVerb.OFF)
        self.assertTrue(left.provision(adapt))
        player.open("show-lamp.s3")
        player.open("show-lamp.s4")
        left.sweep()
        self.assertFalse(left.lamp(BLUE))
        desk.reconcile_late_cues(player.played,
                                 carried_ticket_ids=left.provisioned_ticket_ids())
        self.assertEqual(late.cue.state, CueState.MISSED)


class TestCatalogueContent(unittest.TestCase):
    def test_blue_off_line_is_real_legal_content(self):
        s = get_show(SHOW).seg("show-lamp.s2")
        self.assertIn("把蓝灯熄了", s.text)


if __name__ == "__main__":
    unittest.main()
