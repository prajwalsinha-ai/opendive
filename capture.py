"""Capture: change-gated frame ring buffer.

The observer grabs frames continuously but only keeps the
latest, and only does work when the screen actually changed.
Change detection is a tiny grayscale thumbnail diff, the same
trick freefall uses: 96x60, mean absolute difference. JPEG
encoding happens lazily, when a model call actually needs the
frame, never on every grab, and the encoded image is cached
on the frame so a repeated decide on an unchanged screen
never re-encodes. The thumbnail hash doubles as the vision
cache key: same hash, same screen, reuse the last decision
instead of paying for another model call (the same idea as
Skyfall's vision cache).

Settle waiting lives here too: after an action, poll the
thumbnail until it stops changing for a quiet window, with a
hard timeout, instead of sleeping a fixed guess. Fast apps
settle in tens of milliseconds; slow ones get the time they
need and no more.

On Windows the source is mss (fast DXGI-backed grabs). Any
object with grab() returning (width, height, rgb_bytes) works,
which is how tests drive it.
"""

import hashlib
import time


class Frame:
    def __init__(self, width, height, rgb, taken_at=None):
        self.width = width
        self.height = height
        self.rgb = rgb
        self.taken_at = taken_at or time.time()
        self._thumb = None
        self._jpeg_cache = {}

    def thumbnail(self, tw=96, th=60):
        """Downsampled grayscale bytes for change detection."""
        if self._thumb is not None and (tw, th) == (96, 60):
            return self._thumb
        out = bytearray(tw * th)
        for y in range(th):
            sy = y * self.height // th
            for x in range(tw):
                sx = x * self.width // tw
                i = (sy * self.width + sx) * 3
                out[y * tw + x] = (self.rgb[i] + self.rgb[i + 1]
                                   + self.rgb[i + 2]) // 3
        result = bytes(out)
        if (tw, th) == (96, 60):
            self._thumb = result
        return result

    def fingerprint(self):
        """Short hash of the thumbnail: same screen, same hash."""
        return hashlib.sha256(self.thumbnail()).hexdigest()[:16]

    def jpeg_base64(self, target_width=1024, quality=70):
        """Encode for the model, cached per size and quality.

        Needs Pillow; imported lazily so the core runs without
        it.
        """
        key = (target_width, quality)
        if key in self._jpeg_cache:
            return self._jpeg_cache[key]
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
        encoded = base64.b64encode(buffer.getvalue()).decode()
        self._jpeg_cache[key] = encoded
        return encoded


def diff_score(a, b, limit=None):
    """Mean absolute difference, with early exit past `limit`."""
    if len(a) != len(b):
        return 999.0
    total = 0
    cap = None if limit is None else limit * len(a)
    for x, y in zip(a, b):
        total += abs(x - y)
        if cap is not None and total > cap:
            return total / len(a)
    return total / len(a)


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
                   or diff_score(thumb, self._last_thumb,
                                 limit=self.threshold)
                   > self.threshold)
        self.latest = frame
        if changed:
            self._last_thumb = thumb
            self.changes += 1
        return changed

    def wait_settled(self, timeout_s=1.5, quiet_s=0.08,
                     poll_s=0.01, sleep=time.sleep,
                     clock=time.monotonic):
        """Wait until the screen stops changing.

        Returns (settled, waited_s). A screen that never moves
        settles after one quiet window; a busy screen gets up
        to the timeout. This replaces fixed sleeps after
        actions, which are wrong in both directions.
        """
        start = clock()
        last_change = start
        while True:
            if self.poll():
                last_change = clock()
            now = clock()
            if now - last_change >= quiet_s:
                return True, now - start
            if now - start >= timeout_s:
                return False, now - start
            sleep(poll_s)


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
