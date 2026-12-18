"""Capture: change-gated frame ring buffer.

The observer grabs frames continuously but only keeps the
latest, and only does work when the screen actually changed.
Change detection is a tiny grayscale thumbnail diff, the same
trick freefall uses: 96x60, mean absolute difference. JPEG
encoding happens lazily, when a model call actually needs the
frame, never on every grab.

On Windows the source is mss (fast DXGI-backed grabs). Any
object with grab() returning (width, height, rgb_bytes) works,
which is how tests drive it.
"""

import time


class Frame:
    def __init__(self, width, height, rgb, taken_at=None):
        self.width = width
        self.height = height
        self.rgb = rgb
        self.taken_at = taken_at or time.time()

    def thumbnail(self, tw=96, th=60):
        """Downsampled grayscale bytes for change detection."""
        out = bytearray(tw * th)
        for y in range(th):
            sy = y * self.height // th
            for x in range(tw):
                sx = x * self.width // tw
                i = (sy * self.width + sx) * 3
                out[y * tw + x] = (self.rgb[i] + self.rgb[i + 1]
                                   + self.rgb[i + 2]) // 3
        return bytes(out)

    def jpeg_base64(self, target_width=1024, quality=70):
        """Encode for the model. Needs Pillow; imported lazily so
        the core runs without it."""
        import base64
        import io
        from PIL import Image
        image = Image.frombytes("RGB", (self.width, self.height),
                                self.rgb)
        if self.width > target_width:
            ratio = target_width / self.width
            image = image.resize(
                (target_width, int(self.height * ratio)))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        return base64.b64encode(buffer.getvalue()).decode()


def diff_score(a, b):
    if len(a) != len(b):
        return 999.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class FrameRing:
    """Latest frame only, plus change gating."""

    def __init__(self, source, threshold=1.5):
        self.source = source
        self.threshold = threshold
        self.latest = None
        self._last_thumb = None
        self.grabs = 0
        self.changes = 0

    def poll(self):
        """Grab once. Return True if the screen changed."""
        width, height, rgb = self.source.grab()
        self.grabs += 1
        frame = Frame(width, height, rgb)
        thumb = frame.thumbnail()
        changed = (self._last_thumb is None
                   or diff_score(thumb, self._last_thumb)
                   > self.threshold)
        self.latest = frame
        if changed:
            self._last_thumb = thumb
            self.changes += 1
        return changed


class MssSource:
    """Windows screen source via mss. Imported lazily."""

    def __init__(self, monitor=1):
        import mss
        self._mss = mss.mss()
        self.monitor = self._mss.monitors[monitor]

    def grab(self):
        shot = self._mss.grab(self.monitor)
        return shot.width, shot.height, shot.rgb


class FakeSource:
    """Test source: solid-colour frames, colour set by caller."""

    def __init__(self, width=192, height=120, colour=(30, 30, 30)):
        self.width = width
        self.height = height
        self.colour = colour

    def grab(self):
        return (self.width, self.height,
                bytes(self.colour) * self.width * self.height)
