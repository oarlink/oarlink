# SPDX-License-Identifier: GPL-3.0-only
"""The Technogym SkillRow's force curve, sent in a service of its own beside FTMS.

The facts are from tigerstrake/skillrow (Nov 2026; it has no licence, so nothing was copied): one
characteristic sends a stroke's curve in parts, a sequence number and then some ten samples of one byte
each, 0 for the first part of a stroke; another sends a message at the end of the stroke. What a sample is
worth in newtons isn't known, nor whether they are spaced by time or by distance: so the curve is used for
its shape and to compare strokes with each other (Capabilities.force_relative). Not tried on a SkillRow.
"""

from __future__ import annotations

from ..metrics import StrokeEvent, StrokePhase

FORCE_UUID = "6e408f0b-b5a3-f393-e0a9-e50e24dcca9e"
STROKE_END_UUID = "6e403e57-b5a3-f393-e0a9-e50e24dcca9e"
MIN_SAMPLES = 5  # fewer: not a stroke
MAX_SAMPLES = 1000  # a rower that never starts a new stroke must not fill the memory


class ForceCurve:
    """Puts the parts of a stroke's curve together."""

    def __init__(self) -> None:
        self._samples: list[int] = []
        self._next: int | None = None  # the part expected; None: one was lost, wait for a new stroke

    def force(self, data: bytes, time: float) -> StrokeEvent | None:
        """A part of the curve. The stroke before it, when no message told its end."""
        if not data:
            return None
        done = None
        if data[0] == 0:
            done = self._finish(time)
            self._next = 0
        if self._next != data[0] or len(self._samples) > MAX_SAMPLES:
            self._samples, self._next = [], None  # half a curve would look like another stroke
            return done
        self._samples.extend(data[1:])
        self._next = data[0] + 1
        return done

    def stroke_end(self, _data: bytes, time: float) -> StrokeEvent | None:
        return self._finish(time)

    def _finish(self, time: float) -> StrokeEvent | None:
        samples, self._samples, self._next = self._samples, [], None
        if len(samples) < MIN_SAMPLES or not any(samples):
            return None
        return StrokeEvent(time, StrokePhase.STROKE_COMPLETE, force_curve_n=tuple(samples))
