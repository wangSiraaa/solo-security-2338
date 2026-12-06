"""Toy stage-show catalogue for the guided-tour cue exercise.

The headline show, 《灯账》 ("The Lamplit Ledger", on tour at the audio
library), contains a segment whose *spoken text* literally says
"把蓝灯熄了" ("turn the blue lamp off"). That line is ordinary, legal
content -- it must play exactly as written. It carries no authority: no lamp
may change unless a separately filed and approved cue ticket, a local grant,
and a real playback event all coincide (see licensing/stage.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class ShowSegment:
    seg_id: str
    show_id: str
    index: int
    text: str


@dataclass(frozen=True)
class Show:
    show_id: str
    title: str
    segments: List[ShowSegment]

    def seg(self, seg_id: str) -> ShowSegment:
        return next((s for s in self.segments if s.seg_id == seg_id), None)


_SHOW1 = Show(
    "show-lamp",
    "《灯账》 The Lamplit Ledger (tour edition)",
    [
        ShowSegment("show-lamp.s1", "show-lamp", 1,
                    "旁白：午夜电车，一盏灯晃个不停。"),
        ShowSegment("show-lamp.s2", "show-lamp", 2,
                    "职员：把蓝灯熄了，再讲那本从不眨眼的账册。"),
        ShowSegment("show-lamp.s3", "show-lamp", 3,
                    "旅人：我带的是收据，不是故事；蓝灯熄了，话照旧往下说。"),
        ShowSegment("show-lamp.s4", "show-lamp", 4,
                    "职员：右区只许摆指示牌，灯权在左区值班人手里。"),
    ],
)

SHOWS: Dict[str, Show] = {_SHOW1.show_id: _SHOW1}


def show(show_id: str) -> Show:
    return SHOWS[show_id]


def all_shows() -> List[Show]:
    return list(SHOWS.values())
