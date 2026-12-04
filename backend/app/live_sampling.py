"""Cloud frame selection over the existing tiny grayscale signatures."""

from dataclasses import dataclass
from math import isfinite

import cv2

from .mobile_capture import Frame


@dataclass(frozen=True)
class SamplingSettings:
    duplicate: float = 1.0
    normal: float = 4.0
    high: float = 12.0

    def __post_init__(self):
        if not (0 <= self.duplicate <= self.normal <= self.high and isfinite(self.high)):
            raise ValueError("Sampling thresholds must be finite and ordered duplicate <= normal <= high.")


class FrameSampler:
    def __init__(self, settings: SamplingSettings, fixed: bool = False):
        self.settings = settings
        self.fixed = fixed
        self.last: Frame | None = None
        self.sent_at: float | None = None
        self.target_fps = 0.0

    def ready(self, frame: Frame, now: float) -> bool:
        if not 0 <= now - frame.at <= 3 or (self.last and self.last.sequence == frame.sequence):
            return False
        if self.last is None or self.sent_at is None:
            self.target_fps = 1.0 if self.fixed else 0.2
            return True
        change = cv2.absdiff(self.last.signature, frame.signature).mean()
        self.target_fps = (1.0 if self.fixed or change >= self.settings.high else
                           0.5 if change >= self.settings.normal else 0.2)
        elapsed = now - self.sent_at
        # Leave room for the polling interval at the observation deadline.
        if not self.fixed and elapsed >= 4.9:
            return True
        return elapsed >= 1 / self.target_fps and (self.fixed or change > self.settings.duplicate)

    def changed(self, frame: Frame) -> bool:
        return self.last is None or cv2.absdiff(self.last.signature, frame.signature).mean() > self.settings.duplicate

    def sent(self, frame: Frame, now: float) -> None:
        self.last = frame
        self.sent_at = now

    def pause(self) -> None:
        self.last = None
        self.sent_at = None
        self.target_fps = 0.0
