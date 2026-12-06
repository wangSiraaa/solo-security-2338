"""Narrated walkthrough of the guided-tour cue system (《灯账》 tour show).

Run:  python3 -m licensing.stage_demo

It answers the headline question -- "台词里提到关灯，演示台应当真关哪一盏？"
-- by acting out, on the simulated clock:

  Scene 1  The script legally says "把蓝灯熄了"; with no approved cue the line
           plays verbatim and every lamp stays lit (HELD, not a control order).
  Scene 2  An editor files and approves a blue-lamp-OFF cue bound to s2, and
           gives the left-zone attendant local lamp authority.
  Scene 3  The right zone can only swing its simulated sign; a lamp action is
           refused at filing and a left ticket is rejected at provisioning.
  Scene 4  Real playback reaches s2 -> the BLUE lamp is the one that actually
           goes off, via an OPEN event; duplicate events are idempotently
           skipped.
  Scene 5  Keep the ticket but withdraw the attendant's grant -> the same cue
           is blocked (REFUSED); re-grant a new attendant -> it fires again.
  Scene 6  DISCONNECT ACCEPTANCE: fixed tickets are carried with the program,
           the line breaks mid-sentence and the audience later resumes from the
           pause point; a late make-up cue admitted offline cannot land and is
           reconciled as MISSED. An adaptation must be a brand-new future cue.
  Scene 7  Tampered ticket -> signature failure, rig untouched.

Every tick is simulated; every signature is a toy HMAC. No real keys.
"""
from __future__ import annotations

from dataclasses import replace

from .clock import SimClock
from .edit_desk import EditDesk
from .guide_device import GuideDevice
from .stage import CueEventKind, CueVerb, DeviceKind, StageRig, Zone
from .stage_content import show as get_show
from .stage_player import ShowPlayer

BLUE, RED, SIGN = "lamp-blue", "lamp-red", "sign-swing"
SHOW = "show-lamp"


def banner(t: str) -> None:
    print("\n" + "=" * 76)
    print(t)
    print("=" * 76)


def rig_line(dev: GuideDevice) -> str:
    lamps = ", ".join(f"{d}={'ON' if on else 'off'}"
                      for d, on in sorted(dev.state.lamp_on.items()))
    signs = ", ".join(f"{d}={'swinging' if s else 'still'}"
                      for d, s in sorted(dev.state.sign_swinging.items()))
    return f"   [{dev.zone.value} rig] {lamps} | {signs}"


def show_cue_events(dev: GuideDevice) -> None:
    for e in dev.events:
        print(f"     - t={e.at} {e.kind.value:16s} {e.ticket_id or e.seg_id:12s} {e.detail}")


def flush(player: ShowPlayer) -> None:
    for ln in player.lines():
        print("     " + ln)


def main() -> None:
    clock = SimClock(0)
    left_rig = StageRig(Zone.LEFT, {BLUE: DeviceKind.LAMP, RED: DeviceKind.LAMP})
    right_rig = StageRig(Zone.RIGHT, {SIGN: DeviceKind.SIGN})
    desk = EditDesk(clock, {Zone.LEFT: left_rig, Zone.RIGHT: right_rig})
    left = GuideDevice("guide-left", Zone.LEFT, left_rig, desk, clock)
    right = GuideDevice("guide-right", Zone.RIGHT, right_rig, desk, clock)
    player = ShowPlayer("show-player", clock, SHOW)
    left.attach(player, "run-1")
    right.attach(player, "run-1")
    left.online = right.online = player.online = True

    print(f"节目: {get_show(SHOW).title}")
    for s in get_show(SHOW).segments:
        print(f"   {s.seg_id}: {s.text}")

    # ------------------------------------------------------------- Scene 1
    banner("SCENE 1  台词合法含“把蓝灯熄了”，但没有获准提示 -> 照常播，灯不动")
    print(rig_line(left))
    player.open("show-lamp.s1")
    player.open("show-lamp.s2")
    left.sweep()
    flush(player)
    print(rig_line(left))
    print("   装置判定:", [e.detail for e in left.events_of(CueEventKind.HELD)])

    # ------------------------------------------------------------- Scene 2
    banner("SCENE 2  编辑端立项 + 签准电子票，并给左区值班人灯权")
    filed = desk.file_cue(SHOW, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
    print(f"   立项: {filed.ok} -> {filed.cue.cue_id} 状态={filed.cue.state.value}")
    appr = desk.approve_cue(filed.cue.cue_id)
    blue_off = appr.ticket
    print(f"   签准: {appr.message} -> {blue_off.ticket_id} (HMAC 绑定 "
          f"{blue_off.show_id}/{blue_off.seg_id}/{blue_off.device_id})")
    grant = desk.issue_grant(Zone.LEFT, "值班人 李", [BLUE, RED])
    left.accept_grant(grant.grant)
    print(f"   本地授权: {grant.grant.grant_id} 覆盖 {list(grant.grant.devices)}")
    # A fresh, properly-cued run starts; s2 has not played on this player yet.
    left.reset_run("run-2")
    right.reset_run("run-2")
    run2 = ShowPlayer("show-player-run2", clock, SHOW)
    left.attach(run2, "run-2")
    right.attach(run2, "run-2")
    print("   预装票（随节目带走）:", left.provision(blue_off))

    # ------------------------------------------------------------- Scene 3
    banner("SCENE 3  右区只能摆模拟指示牌：灯动作在立项与预装两处都被挡")
    bad_file = desk.file_cue(SHOW, "show-lamp.s2", Zone.RIGHT, SIGN, CueVerb.OFF)
    print(f"   右区申报关灯: ok={bad_file.ok} -- {bad_file.message}")
    print(f"   左区灯票装到右区装置: ok={right.provision(blue_off)}")
    swing_res = desk.file_cue(SHOW, "show-lamp.s4", Zone.RIGHT, SIGN, CueVerb.SWING)
    swing_ticket = desk.approve_cue(swing_res.cue.cue_id).ticket
    right.provision(swing_ticket)
    right.accept_grant(desk.issue_grant(Zone.RIGHT, "值班人 王", [SIGN]).grant)
    print("   右区摆动指示牌的票与授权均合法，待 s4 触发。")

    # ------------------------------------------------------------- Scene 4
    banner("SCENE 4  正常节目播到 s2 -> 真关的是“蓝灯”，且同场次只关一次")
    run2.open("show-lamp.s1")
    run2.open("show-lamp.s2")
    left.sweep()
    print(rig_line(left), " <- s2 的 OPEN 事件让蓝灯熄灭")
    run2.open("show-lamp.s4")
    right.sweep()
    print(rig_line(right))
    run2.open("show-lamp.s2")   # 同场次重放该段
    left.sweep()
    print("   重放 s2 后控制单数:", len(left.control_orders()),
          "（幂等，DUP_SKIP）")

    # ------------------------------------------------------------- Scene 5
    banner("SCENE 5  保留票、只收回值班人灯权 -> 动作被挡；换班重新授权 -> 恢复")
    rev = desk.revoke_grant(grant.grant.grant_id)
    left.accept_revocation(rev.notice)
    print("   票仍在装置上:", blue_off.ticket_id in left.provisioned_ticket_ids(),
          "| 灯权:", left.has_authority_for(BLUE))
    left.reset_run("run-3")
    p3a = ShowPlayer("show-player-3a", clock, SHOW)
    left.attach(p3a, "run-3")
    p3a.open("show-lamp.s2")
    left.sweep()
    print(rig_line(left))
    print("   被挡原因:", [e.detail for e in left.events_of(CueEventKind.REFUSED)][-1])
    grant2 = desk.issue_grant(Zone.LEFT, "接班 赵", [BLUE])
    left.accept_grant(grant2.grant)
    left.reset_run("run-4")
    p3b = ShowPlayer("show-player-3b", clock, SHOW)
    left.attach(p3b, "run-4")
    p3b.open("show-lamp.s2")
    left.sweep()
    print(rig_line(left), " <- 新值班人持权，同一张票再次生效")

    # ------------------------------------------------------------- Scene 6
    banner("SCENE 6  断连验收：固定票随身、句子断线后续听；补场票迟到记 MISSED")
    clock.set(1000)
    left.reset_run("run-5")
    left.clear_manifest()        # this tour carries only its own fixed manifest
    tour = ShowPlayer("tour-player", clock, SHOW)
    left.attach(tour, "run-5")
    fixed = desk.file_cue(SHOW, "show-lamp.s2", Zone.LEFT, BLUE, CueVerb.OFF)
    fixed_ticket = desk.approve_cue(fixed.cue.cue_id).ticket
    left.provision(fixed_ticket)
    left.accept_grant(desk.issue_grant(Zone.LEFT, "李", [BLUE, RED]).grant)
    # 断连后编辑端才准入的补场动作（红灯，s3）。
    late = desk.file_cue(SHOW, "show-lamp.s3", Zone.LEFT, RED, CueVerb.OFF)
    late_ticket = desk.approve_cue(late.cue.cue_id).ticket

    tour.online = False
    left.online = False
    print("   隧道断连；补场票尝试预装 ->", left.provision(late_ticket),
          "（离线不收票）")
    tour.open("show-lamp.s1")
    tour.open("show-lamp.s2")
    tour.pause()
    print("   s2 播了一半暂停（OPEN 已让蓝灯熄灭一次）:")
    left.sweep()
    print(rig_line(left))
    clock.advance(120)
    tour.resume()                       # 观众稍后从暂停点续听
    left.sweep()
    print("   续听后控制单数仍为:", len(left.control_orders()),
          "（RESUME 不重复落地）")
    tour.open("show-lamp.s3")
    left.sweep()
    print(rig_line(left), " <- 红灯补场票从未送达，保持点亮")

    left.online = True
    missed = desk.reconcile_late_cues(
        tour.played, carried_ticket_ids=left.provisioned_ticket_ids(),
        only_cue_ids=[late.cue.cue_id])
    print("   重连核对，迟到提示:", [(m.cue_id, m.state.value) for m in missed])

    print("   改编只能新立项、绑未来段（s4），绝不改写旧票:")
    adapt = desk.file_cue(SHOW, "show-lamp.s4", Zone.LEFT, BLUE, CueVerb.ON)
    adapt_ticket = desk.approve_cue(adapt.cue.cue_id).ticket
    print("   新票预装:", left.provision(adapt_ticket))
    tour.open("show-lamp.s4")
    left.sweep()
    print(rig_line(left), " <- 蓝灯按新提示重新点亮")

    # ------------------------------------------------------------- Scene 7
    banner("SCENE 7  篡改的票过不了签名，装置保持原状")
    forged = replace(late_ticket, device_id=BLUE)   # 改目标设备，留旧签名
    clock.set(2000)
    print("   预装篡改票:", left.provision(forged))
    print("   编辑端直接验签:", desk.verify_ticket(forged),
                  "| 原票验签:", desk.verify_ticket(late_ticket))

    banner("编辑端审计日志（节选）")
    for line in desk.audit()[:12]:
        print("   " + line)
    print("\n结论：台词本身不关任何灯；唯有“签准票 × 本地灯权 × 真实播放到段”"
          "三者齐备，蓝灯才在 s2 熄灭。")


if __name__ == "__main__":
    main()
