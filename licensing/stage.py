"""Stage model for the audio-library guided-tour cue exercise.

THE QUESTION AT THE BACK OF EVERY TYPE HERE
-------------------------------------------
The script may *say* "把蓝灯熄了" ("turn the blue lamp off"). Speech is content,
not authority. A real lamp changes state only when ALL of the following line up:

  1. an editor-filed, editor-APPROVED CueTicket (an unforgeable, HMAC-bound
     capability), separately authorised -- the script text never mints one;
  2. the ticket is held by THIS guide device and matches THIS zone's rig;
  3. a LOCAL control grant for the on-duty attendant covers that exact device;
  4. the trusted show player has really played the bound segment (an OPEN or
     RESUME playback event), so the cue fires from a *trusted playback event*,
     never from a text scan.

This is the same capability-vs-local-authority split as the lending desk:
a CueTicket is the capability ("you may do this verb to this device at this
segment"), the ControlGrant is the local permission ("this attendant currently
holds this device"), and the reference monitor is GuideDevice.sweep().

Chosen disconnect policy (one of the two offered): OFFLINE PORTABLE TICKETS.
A fixed cue list is approved before the show and carried on the device, so a
mid-line disconnect and later resume still work. Late "make-up" cues admitted
after disconnect simply cannot land and are reconciled as MISSED, never faked.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class Zone(str, Enum):
    LEFT = "left"     # 左区：值班人持有灯权（lamp on/off）
    RIGHT = "right"   # 右区：只允许摆动模拟指示牌（sign swing）


class DeviceKind(str, Enum):
    LAMP = "lamp"
    SIGN = "sign"


class CueVerb(str, Enum):
    ON = "on"
    OFF = "off"
    SWING = "swing"


# What each zone/device-kind combination is structurally allowed to be filed for.
ZONE_ALLOWED_KINDS: Dict[Zone, Tuple[DeviceKind, ...]] = {
    Zone.LEFT: (DeviceKind.LAMP,),
    Zone.RIGHT: (DeviceKind.SIGN,),
}
KIND_ALLOWED_VERBS: Dict[DeviceKind, Tuple[CueVerb, ...]] = {
    DeviceKind.LAMP: (CueVerb.ON, CueVerb.OFF),
    DeviceKind.SIGN: (CueVerb.SWING,),
}


class CueState(str, Enum):
    FILED = "filed"           # 单独立项，尚未签准
    APPROVED = "approved"     # 已签准，票已铸成
    REJECTED = "rejected"     # 编辑端驳回
    FIRED = "fired"           # 装置已真实执行
    MISSED = "missed"         # 签准时段已播过 / 断连期间无法落地


class CueEventKind(str, Enum):
    PROVISION = "provision"           # 票随节目预装到装置
    PROVISION_REFUSED = "provision-refused"
    GRANT = "grant"                   # 本地设备控制权限下发
    REVOKE = "revoke"                 # 本地设备控制权限收回
    OPEN_FIRE = "open-fire"           # 段首 OPEN 触发
    RESUME_FIRE = "resume-fire"       # 断线后续听 RESUME 触发
    DUP_SKIP = "dup-skip"             # 同一场次已落过，幂等跳过
    REFUSED = "refused"               # 校验未过：装置保持不动
    HELD = "held"                     # 无获准提示：台词照常，装置不动
    MISS = "miss"                     # 票到得太晚，触发点已过


@dataclass(frozen=True)
class StageRig:
    """The physical devices installed in one zone. Fixed inventory."""
    zone: Zone
    devices: Dict[str, DeviceKind]

    def kind_of(self, device_id: str) -> Optional[DeviceKind]:
        return self.devices.get(device_id)


@dataclass
class RigState:
    """Mutable, observable state of a rig. All lamps start ON."""
    rig: StageRig
    lamp_on: Dict[str, bool] = field(default_factory=dict)
    sign_swinging: Dict[str, bool] = field(default_factory=dict)
    orders: List["ControlOrder"] = field(default_factory=list)

    def __post_init__(self) -> None:
        for dev_id, kind in self.rig.devices.items():
            if kind == DeviceKind.LAMP:
                self.lamp_on[dev_id] = True
            else:
                self.sign_swinging[dev_id] = False

    def reset(self) -> None:
        """Each new show run starts from the same lit, still stage."""
        for dev_id in self.lamp_on:
            self.lamp_on[dev_id] = True
        for dev_id in self.sign_swinging:
            self.sign_swinging[dev_id] = False
        self.orders.clear()

    def apply(self, order: "ControlOrder") -> bool:
        kind = self.rig.kind_of(order.device_id)
        if kind == DeviceKind.LAMP:
            if order.verb == CueVerb.ON:
                self.lamp_on[order.device_id] = True
            elif order.verb == CueVerb.OFF:
                self.lamp_on[order.device_id] = False
            else:
                return False
        elif kind == DeviceKind.SIGN:
            if order.verb == CueVerb.SWING:
                self.sign_swinging[order.device_id] = True
            else:
                return False
        else:
            return False
        self.orders.append(order)
        return True


@dataclass(frozen=True)
class CueTicket:
    """The unforgeable electronic ticket minted by the editor desk.

    Bound to (show, segment, zone, device, verb); the toy HMAC makes a swapped
    or edited ticket fail verification, exactly like the lease return proofs.
    """
    ticket_id: str
    show_id: str
    seg_id: str
    zone: Zone
    device_id: str
    verb: CueVerb
    issued_at: int
    expires_at: int
    signature: str = ""

    def payload(self) -> Dict[str, Any]:
        return {
            "ticket_id": self.ticket_id,
            "show_id": self.show_id,
            "seg_id": self.seg_id,
            "zone": self.zone.value,
            "device_id": self.device_id,
            "verb": self.verb.value,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True)
class ControlOrder:
    """What the guide device hands to its rig when a cue actually fires."""
    ticket_id: str
    show_id: str
    seg_id: str
    zone: Zone
    device_id: str
    verb: CueVerb
    run_id: str
    at: int
    reason: str          # "open" | "resume"


@dataclass(frozen=True)
class ControlGrant:
    """Local authorisation: an attendant may control these devices in a zone.

    Kept deliberately SEPARATE from tickets: keeping a valid ticket while this
    grant is withdrawn must still block the action.
    """
    grant_id: str
    zone: Zone
    grantee_id: str
    devices: Tuple[str, ...]
    epoch: int
    issued_at: int
    signature: str = ""

    def payload(self) -> Dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "zone": self.zone.value,
            "grantee_id": self.grantee_id,
            "devices": list(self.devices),
            "epoch": self.epoch,
            "issued_at": self.issued_at,
        }


@dataclass(frozen=True)
class RevocationNotice:
    """Signed withdrawal of a ControlGrant. Honours the epoch it revokes."""
    grant_id: str
    zone: Zone
    grantee_id: str
    epoch: int
    at: int
    signature: str = ""

    def payload(self) -> Dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "zone": self.zone.value,
            "grantee_id": self.grantee_id,
            "epoch": self.epoch,
            "at": self.at,
        }


@dataclass
class FiledCue:
    """Editor-side record of one separately-filed cue item (提示单)."""
    cue_id: str
    show_id: str
    seg_id: str
    zone: Zone
    device_id: str
    verb: CueVerb
    state: CueState = CueState.FILED
    ticket: Optional[CueTicket] = None
    note: str = ""


@dataclass(frozen=True)
class CueEvent:
    at: int
    kind: CueEventKind
    ticket_id: str = ""
    seg_id: str = ""
    detail: str = ""


@dataclass
class EditResult:
    ok: bool
    message: str
    cue: Optional[FiledCue] = None
    ticket: Optional[CueTicket] = None
    grant: Optional[ControlGrant] = None
    notice: Optional[RevocationNotice] = None
