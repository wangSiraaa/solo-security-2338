"""The guide device: reference monitor between playback events and the rig.

It holds three independent things and requires ALL of them before a physical
device changes:

  * a provisioned, signature-valid CueTicket bound to this show/segment/zone;
  * an active LOCAL ControlGrant for the named physical device (the attendant's
    "灯权"); withdrawing it blocks the action even though the ticket is kept;
  * a real OPEN/RESUME event for the bound segment emitted by the trusted
    ShowPlayer -- never a textual match of the spoken script.

Disconnect policy (chosen): OFFLINE PORTABLE TICKETS. Provisioning needs a
connection, but once a fixed cue list is provisioned every check is local
(HMAC verification + local grant table + event cursor), so a tunnel
disconnect and a later pause/resume still fire the cue exactly once. A cue that
arrives while disconnected cannot be provisioned and is reconciled as MISSED by
the editor desk; this device never improvises a substitute.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Set, Tuple

from .clock import SimClock
from .edit_desk import EditDesk
from .model import EventKind, PlayEvent
from .stage import (
    ControlGrant,
    ControlOrder,
    CueEvent,
    CueEventKind,
    CueTicket,
    RevocationNotice,
    RigState,
    StageRig,
    Zone,
)
from .stage_player import ShowPlayer


class GuideDevice:
    def __init__(self, device_id: str, zone: Zone, rig: StageRig,
                 desk: EditDesk, clock: SimClock) -> None:
        self.device_id = device_id
        self.zone = zone
        self.rig = rig
        self.state = RigState(rig=rig)
        self._desk = desk
        self.clock = clock
        self.online = True

        self._tickets: Dict[str, CueTicket] = {}          # ticket_id -> ticket
        self._by_seg: Dict[str, List[str]] = {}           # seg_id -> ticket ids
        self._grants: Dict[str, ControlGrant] = {}        # grant_id -> grant
        self._device_grant: Dict[str, str] = {}           # physical device -> grant_id
        self._fired: Set[str] = set()                     # ticket ids already fired this run
        self._held_segs: Set[str] = set()                 # HELD announced once per seg
        self.events: List[CueEvent] = []
        self._player: Optional[ShowPlayer] = None
        self._cursor = 0
        self.run_id = ""

    # ---------------------------------------------------------------- events
    def _log(self, kind: CueEventKind, detail: str, ticket_id: str = "",
             seg_id: str = "") -> CueEvent:
        ev = CueEvent(at=self.clock.now(), kind=kind, ticket_id=ticket_id,
                      seg_id=seg_id, detail=detail)
        self.events.append(ev)
        return ev

    def reset_run(self, run_id: str) -> None:
        """A fresh show run: rig back to initial, cues may fire once again."""
        self.run_id = run_id
        self.state.reset()
        self._fired.clear()
        self._held_segs.clear()
        self._cursor = self._player.event_count if self._player else 0

    def attach(self, player: ShowPlayer, run_id: str) -> None:
        self._player = player
        self.reset_run(run_id)

    # -------------------------------------------------------- provisioning
    def provision(self, ticket: CueTicket) -> bool:
        """Take a ticket while connected. A late ticket (segment already played)
        is refused: the trigger point cannot be replayed retroactively."""
        if not self.online:
            self._log(CueEventKind.PROVISION_REFUSED,
                      "offline: tickets can only be provisioned while connected",
                      ticket.ticket_id, ticket.seg_id)
            return False
        if not self._desk.verify_ticket(ticket):
            self._log(CueEventKind.PROVISION_REFUSED,
                      "ticket signature invalid (edited or forged)",
                      ticket.ticket_id, ticket.seg_id)
            return False
        if ticket.zone != self.zone:
            self._log(CueEventKind.PROVISION_REFUSED,
                      f"ticket zone {ticket.zone.value} != device zone {self.zone.value}",
                      ticket.ticket_id, ticket.seg_id)
            return False
        if self.rig.kind_of(ticket.device_id) is None:
            self._log(CueEventKind.PROVISION_REFUSED,
                      f"device {ticket.device_id} not on this rig",
                      ticket.ticket_id, ticket.seg_id)
            return False
        if self.clock.now() >= ticket.expires_at:
            self._log(CueEventKind.PROVISION_REFUSED, "ticket expired",
                      ticket.ticket_id, ticket.seg_id)
            return False
        if self._player is not None and self._player.has_played(ticket.seg_id):
            self._log(CueEventKind.PROVISION_REFUSED,
                      "trigger segment already played; cue cannot land retroactively",
                      ticket.ticket_id, ticket.seg_id)
            return False
        self._tickets[ticket.ticket_id] = ticket
        self._by_seg.setdefault(ticket.seg_id, []).append(ticket.ticket_id)
        self._log(CueEventKind.PROVISION,
                  f"ticket carried for {ticket.device_id}.{ticket.verb.value}",
                  ticket.ticket_id, ticket.seg_id)
        return True

    def provisioned_ticket_ids(self) -> Set[str]:
        return set(self._tickets)

    def clear_manifest(self) -> None:
        """Unload the provisioned cue manifest (a new tour carries a new one).

        Local grants are untouched -- they are a separate authority object."""
        self._tickets.clear()
        self._by_seg.clear()
        self._fired.clear()

    def fired_ticket_ids(self) -> Set[str]:
        """Tickets that have already landed on this rig this run (settlement
        evidence the desk uses at reconnect to tell carried cues from late
        ones that never reached the device)."""
        return set(self._fired)

    # ------------------------------------------------------- local grants
    def accept_grant(self, grant: ControlGrant) -> bool:
        if not self._desk_verifies(grant):
            return False
        if grant.zone != self.zone:
            return False
        self._grants[grant.grant_id] = grant
        for dev in grant.devices:
            if self.rig.kind_of(dev) is not None:
                self._device_grant[dev] = grant.grant_id
        self._log(CueEventKind.GRANT,
                  f"{grant.grantee_id} may control {list(grant.devices)} "
                  f"(epoch {grant.epoch})")
        return True

    def accept_revocation(self, notice: RevocationNotice) -> bool:
        """Surrender the on-duty attendant's device control. Tickets stay."""
        if not self._desk.verify_notice(notice):
            return False
        grant = self._grants.get(notice.grant_id)
        if grant is None or notice.epoch != grant.epoch:
            return False
        for dev, gid in list(self._device_grant.items()):
            if gid == notice.grant_id:
                del self._device_grant[dev]
        del self._grants[notice.grant_id]
        self._log(CueEventKind.REVOKE,
                  f"{notice.grantee_id} lost control of "
                  f"{list(grant.devices)} (epoch {notice.epoch}); tickets retained")
        return True

    def _desk_verifies(self, grant: ControlGrant) -> bool:
        from .crypto import TOY_DESK_SECRET, verify
        return verify(TOY_DESK_SECRET, grant.payload(), grant.signature)

    def has_authority_for(self, device_id: str) -> bool:
        return device_id in self._device_grant

    # ----------------------------------------------------------- the sweep
    def sweep(self) -> List[CueEvent]:
        """Consume every new trusted playback event and decide on each cue."""
        assert self._player is not None, "attach() a ShowPlayer first"
        new_events: List[PlayEvent] = self._player.events_since(self._cursor)
        self._cursor = self._player.event_count
        for ev in new_events:
            if ev.kind not in (EventKind.OPEN, EventKind.RESUME):
                continue
            if ev.seg_id is None:
                continue
            self._evaluate_segment(ev)
        return [e for e in self.events if e.at >= (new_events[0].at if new_events else 0)]

    def _evaluate_segment(self, ev: PlayEvent) -> None:
        ticket_ids = self._by_seg.get(ev.seg_id, [])
        if not ticket_ids:
            # Spoken content with no actionable ticket: the line plays, the
            # stage stays still. Announced once per segment per run.
            if ev.seg_id not in self._held_segs:
                self._held_segs.add(ev.seg_id)
                self._log(CueEventKind.HELD,
                          "script played with no approved/provisioned cue; "
                          "no device changes", seg_id=ev.seg_id)
            return

        for tid in ticket_ids:
            ticket = self._tickets[tid]
            if tid in self._fired:
                self._log(CueEventKind.DUP_SKIP,
                          "cue already fired this run; duplicate event ignored",
                          tid, ev.seg_id)
                continue
            blocked, why = self._blocked(ticket)
            if blocked:
                self._log(CueEventKind.REFUSED, why, tid, ev.seg_id)
                continue
            order = ControlOrder(
                ticket_id=tid, show_id=ticket.show_id, seg_id=ev.seg_id,
                zone=self.zone, device_id=ticket.device_id, verb=ticket.verb,
                run_id=self.run_id, at=self.clock.now(),
                reason=ev.kind.value,
            )
            if not self.state.apply(order):
                self._log(CueEventKind.REFUSED, "rig rejected the order",
                          tid, ev.seg_id)
                continue
            self._fired.add(tid)
            kind = (CueEventKind.OPEN_FIRE if ev.kind == EventKind.OPEN
                    else CueEventKind.RESUME_FIRE)
            self._log(kind,
                      f"{ticket.device_id}.{ticket.verb.value} executed on "
                      f"{ev.kind.value}", tid, ev.seg_id)

    def _blocked(self, ticket: CueTicket) -> Tuple[bool, str]:
        if not self._desk.verify_ticket(ticket):
            return True, "ticket signature invalid"
        if ticket.zone != self.zone:
            return True, "zone mismatch"
        if self.rig.kind_of(ticket.device_id) is None:
            return True, "device not on this rig"
        if self.clock.now() >= ticket.expires_at:
            return True, "ticket expired"
        if not self.has_authority_for(ticket.device_id):
            # The exact "ticket kept, local control withdrawn" case.
            return True, ("no local control grant for "
                          f"{ticket.device_id}; attendant authority withdrawn")
        return False, ""

    # ------------------------------------------------------------- readouts
    def lamp(self, device_id: str) -> Optional[bool]:
        return self.state.lamp_on.get(device_id)

    def sign(self, device_id: str) -> Optional[bool]:
        return self.state.sign_swinging.get(device_id)

    def control_orders(self) -> List[ControlOrder]:
        return list(self.state.orders)

    def events_of(self, kind: CueEventKind) -> List[CueEvent]:
        return [e for e in self.events if e.kind == kind]
