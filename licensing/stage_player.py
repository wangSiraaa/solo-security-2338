"""The trusted show player: the ONLY source of trusted playback events.

It mirrors the read-aloud Player's pause/resume semantics (same RESUME_WINDOW)
but has no credits -- a tour show is licensed as a whole. What matters here is
that OPEN / PAUSE / RESUME events are emitted by a trusted component on the
simulated clock. The guide device changes an approved device only when it sees
one of these real events for the ticket's bound segment; a string match against
the script can never take that path.

A segment may be interrupted mid-line (pause) and later resumed from the pause
point -- potentially after a disconnect. A cue bound to that segment fires once
per show run, on the first qualifying OPEN or RESUME event, and never twice.
"""
from __future__ import annotations

from typing import List, Optional

from .clock import SimClock
from .model import RESUME_WINDOW, PlayEvent, EventKind
from .stage_content import Show, show as get_show


class ShowPlayer:
    def __init__(self, device_id: str, clock: SimClock, show_id: str) -> None:
        self.device_id = device_id
        self.clock = clock
        self.show_id = show_id
        self._show: Show = get_show(show_id)
        self.online: bool = True
        self.open_seg: Optional[str] = None
        self.paused: bool = False
        self.paused_at: Optional[int] = None
        self.played: List[str] = []          # segments that have OPENed at least once
        self.log: List[PlayEvent] = []
        self._line_sink: List[str] = []

    # --------------------------------------------------------------- output
    def lines(self) -> List[str]:
        out = self._line_sink
        self._line_sink = []
        return out

    def _emit(self, line: str) -> None:
        self._line_sink.append(f"[{self.device_id}] {line}")

    def has_played(self, seg_id: str) -> bool:
        """Whether this segment's trigger point has already passed."""
        return seg_id in self.played

    # ------------------------------------------------------------- playback
    def open(self, seg_id: str) -> bool:
        seg = self._show.seg(seg_id)
        if seg is None:
            self.log.append(PlayEvent(self.clock.now(), EventKind.REFUSED, seg_id,
                                      "not in show"))
            return False

        # Free in-window resume of the SAME paused segment.
        if self.paused and self.open_seg == seg_id and self.paused_at is not None:
            if self.clock.now() - self.paused_at <= RESUME_WINDOW:
                return self._resume(seg_id, "in-window free resume")

        self.open_seg = seg_id
        self.paused = False
        self.paused_at = None
        if seg_id not in self.played:
            self.played.append(seg_id)
        self.log.append(PlayEvent(self.clock.now(), EventKind.OPEN, seg_id,
                                  f"show {self.show_id} segment opened"))
        self._emit(f"PLAY {seg_id}: {seg.text}")
        return True

    def pause(self) -> bool:
        if self.open_seg is None or self.paused:
            return False
        self.paused = True
        self.paused_at = self.clock.now()
        self.log.append(PlayEvent(self.clock.now(), EventKind.PAUSE, self.open_seg,
                                  "paused mid-line"))
        self._emit(f"pause mid-line at {self.open_seg} (t={self.paused_at})")
        return True

    def resume(self) -> bool:
        if self.open_seg is None or not self.paused:
            return False
        if self.clock.now() - (self.paused_at or 0) > RESUME_WINDOW:
            self.log.append(PlayEvent(self.clock.now(), EventKind.REFUSED,
                                      self.open_seg, "resume window passed"))
            self._emit("resume window passed; segment must reopen")
            return False
        return self._resume(self.open_seg, "resumed from pause point")

    def _resume(self, seg_id: str, why: str) -> bool:
        self.paused = False
        self.paused_at = None
        self.log.append(PlayEvent(self.clock.now(), EventKind.RESUME, seg_id, why))
        seg = self._show.seg(seg_id)
        self._emit(f"RESUME {seg_id} ({why}): {seg.text}")
        return True

    # --------------------------------------------------------- introspection
    def events_since(self, n: int) -> List[PlayEvent]:
        return self.log[n:]

    @property
    def event_count(self) -> int:
        return len(self.log)
