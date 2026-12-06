"""The exhibition editor desk: where cues become actionable tickets.

Workflow enforced here:
  1. FILE every cue separately (单独立项) -- a cue names show, segment, zone,
     physical device and verb, and is checked against the rig inventory and the
     zone's structural policy (left = lamps only, right = sign only).
  2. APPROVE a filed cue to mint a signed CueTicket (电子票). Text in the
     script never produces a ticket; an editor signature does. Rejecting leaves
     an explicit REJECTED record.
  3. Independently issue/revoke LOCAL ControlGrants for on-duty attendants.
     Tickets and grants are different objects on purpose: a retained ticket
     with a withdrawn grant must still be blocked at the device.
  4. RECONCILE cues whose trigger segment already played before the ticket
     could be provisioned (the offline "make-up" cue): they are marked MISSED,
     never back-fired, and any adaptation must be filed as a brand-new cue for a
     future segment -- the desk never silently rewrites a ticket.

Signatures are the same toy HMAC binding used by the lending desk.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence

from .clock import SimClock
from .crypto import TOY_DESK_SECRET, mac, verify
from .stage import (
    ControlGrant,
    CueState,
    CueTicket,
    CueVerb,
    DeviceKind,
    EditResult,
    FiledCue,
    KIND_ALLOWED_VERBS,
    RevocationNotice,
    StageRig,
    Zone,
    ZONE_ALLOWED_KINDS,
)


@dataclass
class _GrantRecord:
    grant: ControlGrant
    revoked_epoch: Optional[int] = None


class EditDesk:
    def __init__(self, clock: SimClock, rigs: Dict[Zone, StageRig],
                 default_ttl: int = 10_000) -> None:
        self.clock = clock
        self.rigs = dict(rigs)
        self.default_ttl = default_ttl
        self.cues: Dict[str, FiledCue] = {}
        self.grants: Dict[str, _GrantRecord] = {}
        self._cseq = itertools.count(1)
        self._tseq = itertools.count(1)
        self._gseq = itertools.count(1)
        self._audit: List[str] = []

    def audit(self) -> List[str]:
        return list(self._audit)

    def _log(self, msg: str) -> None:
        self._audit.append(msg)

    # ------------------------------------------------------------- filing
    def file_cue(self, show_id: str, seg_id: str, zone: Zone,
                 device_id: str, verb: CueVerb) -> EditResult:
        """Single-item filing (立项). Validates the cue against the rig/policy."""
        cue_id = f"cue-{next(self._cseq):03d}"
        rig = self.rigs.get(zone)
        if rig is None:
            return self._reject_file(cue_id, f"no rig installed in zone {zone.value}")
        kind = rig.kind_of(device_id)
        if kind is None:
            return self._reject_file(
                cue_id,
                f"device {device_id!r} is not part of the {zone.value} zone rig",
            )
        if kind not in ZONE_ALLOWED_KINDS[zone]:
            return self._reject_file(
                cue_id,
                f"zone {zone.value} may not file against a {kind.value}; allowed: "
                f"{[k.value for k in ZONE_ALLOWED_KINDS[zone]]}",
            )
        if verb not in KIND_ALLOWED_VERBS[kind]:
            return self._reject_file(
                cue_id,
                f"{kind.value} {device_id!r} cannot take verb {verb.value}; "
                f"allowed: {[v.value for v in KIND_ALLOWED_VERBS[kind]]}",
            )
        cue = FiledCue(cue_id=cue_id, show_id=show_id, seg_id=seg_id, zone=zone,
                       device_id=device_id, verb=verb, state=CueState.FILED)
        self.cues[cue_id] = cue
        self._log(f"FILE {cue_id} {show_id}/{seg_id} {zone.value} "
                  f"{device_id}.{verb.value} -> filed")
        return EditResult(True, "cue filed, awaiting approval", cue=cue)

    def _reject_file(self, cue_id: str, why: str) -> EditResult:
        self._log(f"REJECT-FILE {cue_id}: {why}")
        return EditResult(False, f"refused: {why}")

    # ------------------------------------------------------------ approval
    def approve_cue(self, cue_id: str, ttl: Optional[int] = None) -> EditResult:
        cue = self.cues.get(cue_id)
        if cue is None:
            return EditResult(False, "no such filed cue")
        if cue.state == CueState.APPROVED:
            return EditResult(False, "cue already approved", cue=cue,
                              ticket=cue.ticket)
        if cue.state == CueState.REJECTED:
            return EditResult(False, "a rejected cue must be re-filed, not approved")
        now = self.clock.now()
        ticket = CueTicket(
            ticket_id=f"ticket-{next(self._tseq):03d}",
            show_id=cue.show_id,
            seg_id=cue.seg_id,
            zone=cue.zone,
            device_id=cue.device_id,
            verb=cue.verb,
            issued_at=now,
            expires_at=now + (self.default_ttl if ttl is None else ttl),
        )
        ticket = replace(ticket, signature=mac(TOY_DESK_SECRET, ticket.payload()))
        cue.state = CueState.APPROVED
        cue.ticket = ticket
        self._log(f"APPROVE {cue_id} -> {ticket.ticket_id} signed for "
                  f"{ticket.show_id}/{ticket.seg_id}")
        return EditResult(True, "cue approved; ticket minted", cue=cue, ticket=ticket)

    def reject_cue(self, cue_id: str, note: str) -> EditResult:
        cue = self.cues.get(cue_id)
        if cue is None:
            return EditResult(False, "no such filed cue")
        if cue.state != CueState.FILED:
            return EditResult(False, f"cannot reject a {cue.state.value} cue")
        cue.state = CueState.REJECTED
        cue.note = note
        self._log(f"REJECT {cue_id}: {note}")
        return EditResult(True, "cue rejected", cue=cue)

    # ------------------------------------------------------- local grants
    def issue_grant(self, zone: Zone, grantee_id: str,
                    devices: Sequence[str]) -> EditResult:
        rig = self.rigs.get(zone)
        if rig is None:
            return EditResult(False, f"no rig in zone {zone.value}")
        for d in devices:
            if rig.kind_of(d) is None:
                return EditResult(False,
                                  f"device {d!r} not on the {zone.value} rig")
        grant_id = f"grant-{next(self._gseq):03d}"
        epoch = 1
        grant = ControlGrant(
            grant_id=grant_id, zone=zone, grantee_id=grantee_id,
            devices=tuple(devices), epoch=epoch, issued_at=self.clock.now(),
        )
        grant = replace(grant, signature=mac(TOY_DESK_SECRET, grant.payload()))
        self.grants[grant_id] = _GrantRecord(grant=grant)
        self._log(f"GRANT {grant_id} {zone.value} grantee={grantee_id} "
                  f"devices={list(devices)} epoch={epoch}")
        return EditResult(True, "local control grant issued", grant=grant)

    def revoke_grant(self, grant_id: str) -> EditResult:
        """Withdraw the on-duty attendant's device control, keeping any tickets."""
        rec = self.grants.get(grant_id)
        if rec is None:
            return EditResult(False, "no such grant")
        if rec.revoked_epoch is not None:
            return EditResult(False, "grant already revoked",
                              notice=self._notice_for(rec))
        rec.revoked_epoch = rec.grant.epoch
        notice = self._notice_for(rec)
        self._log(f"REVOKE {grant_id} epoch={rec.grant.epoch} "
                  f"grantee={rec.grant.grantee_id}")
        return EditResult(True, "grant revoked; retained tickets now lack authority",
                          notice=notice)

    def _notice_for(self, rec: _GrantRecord) -> RevocationNotice:
        g = rec.grant
        notice = RevocationNotice(
            grant_id=g.grant_id, zone=g.zone, grantee_id=g.grantee_id,
            epoch=g.epoch, at=self.clock.now(),
        )
        return replace(notice, signature=mac(TOY_DESK_SECRET, notice.payload()))

    # ---------------------------------------------------------- verification
    def verify_ticket(self, ticket: CueTicket) -> bool:
        return verify(TOY_DESK_SECRET, ticket.payload(), ticket.signature)

    def verify_notice(self, notice: RevocationNotice) -> bool:
        return verify(TOY_DESK_SECRET, notice.payload(), notice.signature)

    # --------------------------------------------------------- reconciliation
    def reconcile_late_cues(self, already_played: Sequence[str],
                            carried_ticket_ids: Sequence[str] = (),
                            only_cue_ids: Optional[Sequence[str]] = None) -> List[FiledCue]:
        """Mark approved-but-unlanded cues MISSED when their segment has passed.

        This is the offline make-up path: a cue admitted after the device went
        offline cannot be provisioned, and by reconnect its trigger segment has
        already played. The desk does not invent a replacement; it records the
        honest gap. Tickets actually carried on the device (even if they have
        not fired yet, e.g. awaiting a grant) are NOT late and stay approved.
        Pass `only_cue_ids` to scope reconciliation to one tour's pending cues
        (earlier runs' cues are not part of this tour's settlement). Any
        re-adaptation is a NEW filed cue bound to a future segment.
        """
        played = set(already_played)
        carried = set(carried_ticket_ids)
        scope = set(only_cue_ids) if only_cue_ids is not None else None
        missed: List[FiledCue] = []
        for cue in self.cues.values():
            if scope is not None and cue.cue_id not in scope:
                continue
            if (cue.state == CueState.APPROVED
                    and cue.seg_id in played
                    and cue.ticket.ticket_id not in carried):
                cue.state = CueState.MISSED
                cue.note = "trigger segment already played before ticket landed"
                missed.append(cue)
                self._log(f"MISS {cue.cue_id} ({cue.ticket.ticket_id}): "
                          f"{cue.seg_id} already played; no retroactive fire")
        return missed
