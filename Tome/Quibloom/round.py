"""The rules of one round of catching lights: an exact copy of games/quibloom/scripts/ui/spark_round.gd.

The browser sends the taps of a round, and the site plays the round again from its own seed to
find the score. So both must do exactly the same: whole numbers only, and chance only from
_pick(). Change the two together, and then make the fixture again (see tests/record_rounds.gd there).

One tick is a 60th of a second. x and y are thousandths of a pixel, speeds are those per tick.
"""
TICKS = 60
FULL_ROUND = 20 * TICKS
# Nobody plays longer than this. The round then ends by itself, and so it does after MAX_TAPS hits.
MAX_TICKS = 20 * 60 * TICKS
MAX_TAPS = 6000
# The smallest and largest field, in pixels.
MIN_SIDE = 240
MAX_SIDE = 4000
REACH = 36
STATIC_REACH = 22
NET_RADIUS = 120
RUSH = 13
OVERTIME_STREAK = 10
MOST_SPARKS = 10
MOST_STATICS = 4
GOLD_WORTH = 3
LAST_SPAWN = 78
STATIC_GAP = 198
SPARK_WOBBLE = 300
GOLD_WOBBLE = 1000
# A quarter of a sine wave, in thousandths.
SINE = (
    0, 25, 49, 74, 98, 122, 147, 171, 195, 219, 243, 267, 290, 314, 337, 360, 383, 405, 428, 450, 471, 493,
    514, 535, 556, 576, 596, 615, 634, 653, 672, 690, 707, 724, 741, 757, 773, 788, 803, 818, 831, 845, 858,
    870, 882, 893, 904, 914, 924, 933, 942, 950, 957, 964, 970, 976, 981, 985, 989, 992, 995, 997, 999, 1000, 1000,
)
MASK = 0xFFFFFFFF


class RoundError(ValueError):
    """These taps cannot have been played."""


def replay(seed, width, height, net, taps, end):
    """Play a round again and return it, finished. taps: [tick, x, y] in order, end: the tick it ended at."""
    game = SparkRound(seed, width, height, net)
    taps = iter(taps)
    tap = next(taps, None)
    while True:
        while tap is not None and tap[0] == game.clock:
            if game.finished:
                raise RoundError('There are taps after the end of the round.')
            game.tap(tap[1], tap[2])
            tap = next(taps, None)
        if game.finished or game.clock >= end:
            break
        game.tick()
    if tap is not None:
        raise RoundError('There are taps out of order or after the end of the round.')
    if game.clock != end or not game.stop():
        raise RoundError('The round did not end at that moment.')
    return game


class Light:
    __slots__ = ('x', 'y', 'vx', 'vy', 'age', 'life', 'gold')

    def __init__(self, x, y, vx, vy, life, gold=False):
        self.x, self.y, self.vx, self.vy, self.life, self.gold = x, y, vx, vy, life, gold
        self.age = 0

    def distance(self, x, y):
        """The square of the distance."""
        return (self.x - x) ** 2 + (self.y - y) ** 2


class SparkRound:
    def __init__(self, seed_hex, width, height, net):
        self.width = width * 1000
        self.height = height * 1000
        self.net = net
        self.sparks = []
        self.statics = []
        self.score = self.streak = self.best_streak = 0
        self.overtime = self.finished = False
        # Ticks played, overtime included.
        self.clock = 0
        # The taps that hit something: [clock, x, y], in pixels.
        self.taps = []
        words = [int(seed_hex[i:i + 8], 16) for i in range(0, 64, 8)]
        self.a, self.b, self.c, self.d = (words[i] ^ words[i + 4] for i in range(4))
        for _ in range(12):
            self._random()
        # All three are times on the clock, in thousandths of a tick.
        self.next_spark = 0
        self.next_static = FULL_ROUND * self._pick(200, 300)
        self.golds = [FULL_ROUND * self._pick(300, 550)]
        if self._pick(1, 10) <= 6:
            self.golds.append(FULL_ROUND * self._pick(700, 900))

    def tick(self):
        """Let one 60th of a second pass."""
        if self.finished:
            return
        self.clock += 1
        self._spawn_due()
        for light in self.sparks:
            self._move(light)
        for light in self.statics:
            self._move(light)
        escaped = any(light.age >= light.life and not light.gold for light in self.sparks)
        self.sparks = [light for light in self.sparks if light.age < light.life]
        self.statics = [light for light in self.statics if light.age < light.life]
        if escaped:
            self._break_streak()
        if self.finished:
            return
        if self.clock >= MAX_TICKS:
            self._finish()
        elif not self.overtime and self.clock >= FULL_ROUND:
            if self.streak >= OVERTIME_STREAK:
                self._begin_overtime()
            else:
                self._finish()

    def tap(self, x, y):
        """A tap at a place in the field, in whole pixels. True when a light was caught."""
        if self.finished:
            return False
        at_x, at_y = x * 1000, y * 1000
        best = _nearest(self.sparks, at_x, at_y, REACH)
        bad = _nearest(self.statics, at_x, at_y, STATIC_REACH)
        if best is None and bad is None:
            return False
        self.taps.append([self.clock, x, y])
        caught = bad is None or (best is not None and bad.distance(at_x, at_y) >= best.distance(at_x, at_y))
        if caught:
            self._catch(best)
        else:
            self.statics.remove(bad)
            self._break_streak()
        if not self.finished and len(self.taps) >= MAX_TAPS:
            self._finish()
        return caught

    def stop(self):
        """The player stops. True when the round counts, which it only does once the full time has been played."""
        if self.overtime:
            self._finish()
        return self.finished

    def rush(self):
        """How much faster the streak makes things, in thousandths. It has no upper limit."""
        return 1000 + RUSH * self.streak

    # Lights

    def _progress(self):
        """How far the round has got, in thousandths. Overtime stays at the end."""
        return min(1000, self.clock * 1000 // FULL_ROUND)

    def _spawn_due(self):
        # The last moments bring nothing new, unless the streak will carry on.
        if self.streak < OVERTIME_STREAK and FULL_ROUND - self.clock < LAST_SPAWN:
            return
        now = self.clock * 1000
        if now >= self.next_spark:
            if len(self.sparks) < MOST_SPARKS:
                self._spawn_spark()
            self.next_spark = now + (69000 - 33 * self._progress()) * self._pick(800, 1200) // self.rush()
        if now >= self.next_static:
            if len(self.statics) < MOST_STATICS:
                self._spawn_static()
            self.next_static = now + STATIC_GAP * 1000 * self._pick(800, 1200) // self.rush()
        if self.golds and now >= self.golds[0]:
            self.golds.pop(0)
            self._spawn_gold()
            if self.overtime:
                self.golds.append(now + self._pick(360000, 540000))

    def _spawn_spark(self):
        x, y = self._free_spot()
        pace = (800 + 3 * self._progress() // 5) * self.rush()
        vx = _toward_zero(self._pick(-26000, 26000) * pace, 60000000)
        vy = _toward_zero(self._pick(-46000, -18000) * pace, 60000000)
        life = max(1, (156000 - 54 * self._progress()) * self._pick(920, 1080) // self.rush() // 1000)
        self.sparks.append(Light(x, y, vx, vy, life))
        if self.net and self._pick(1, 10) <= 5:
            # It drifts along at a thumb's width, so one catch can take both.
            aside = self._pick(44000, 60000)
            if x >= self.width // 2:
                aside = -aside
            self.sparks.append(Light(x + aside, y + self._pick(-20000, 20000), vx, vy, life))

    def _spawn_static(self):
        x, y = self._free_spot()
        vx = _toward_zero(self._pick(-12000, 12000) * self.rush(), 60000)
        vy = _toward_zero(self._pick(-14000, -4000) * self.rush(), 60000)
        self.statics.append(Light(x, y, vx, vy, self._pick(156, 204)))

    def _spawn_gold(self):
        """Darts across from one side to the other."""
        speed = self._pick(125000, 155000) * self.rush() // 60000
        from_left = self._pick(0, 1) == 1
        y = self._pick(self.height // 5, self.height * 31 // 50)
        life = max(1, (self.width - 56000) // speed)
        x, vx = (28000, speed) if from_left else (self.width - 28000, -speed)
        self.sparks.append(Light(x, y, vx, 0, life, gold=True))

    def _free_spot(self):
        """Of a few places, the one with the most room, so that lights rarely overlap."""
        best, room = (0, 0), -1
        for _ in range(5):
            x = self._pick(32000, self.width - 32000)
            y = self._pick(self.height // 5, self.height - 48000)
            free = min([light.distance(x, y) for light in self.sparks + self.statics], default=1 << 60)
            if free > room:
                room, best = free, (x, y)
        return best

    def _move(self, light):
        light.age += 1
        light.x += light.vx
        light.y += light.vy
        if light.gold:
            light.y += _toward_zero(GOLD_WOBBLE * _sine(light.age * 869 + 16384), 1000)
            return
        light.x += _toward_zero(SPARK_WOBBLE * _sine(light.age * 522 + light.life * 174), 1000)
        # Keeps it inside the field.
        right, bottom = self.width - 20000, self.height - 24000
        if (light.x < 20000 and light.vx < 0) or (light.x > right and light.vx > 0):
            light.vx = -light.vx
        if (light.y < 24000 and light.vy < 0) or (light.y > bottom and light.vy > 0):
            light.vy = -light.vy
        light.x = max(20000, min(light.x, right))
        light.y = max(24000, min(light.y, bottom))

    # Catching

    def _catch(self, light):
        self._take(light)
        if self.net:
            near = _nearest(self.sparks, light.x, light.y, NET_RADIUS)
            while near is not None:
                self._take(near)
                near = _nearest(self.sparks, light.x, light.y, NET_RADIUS)

    def _take(self, light):
        self.sparks.remove(light)
        self.score += GOLD_WORTH if light.gold else 1
        self.streak += 1
        self.best_streak = max(self.best_streak, self.streak)

    def _break_streak(self):
        """Everything slows down again. In overtime this ends the round."""
        self.streak = 0
        if self.overtime:
            self._finish()

    def _begin_overtime(self):
        self.overtime = True
        self.golds = [self.clock * 1000 + self._pick(240000, 360000)]

    def _finish(self):
        self.finished = True
        self.sparks = []
        self.statics = []

    # Chance: the generator "sfc32"

    def _pick(self, low, high):
        """A whole number from low to high, both included."""
        return low + self._random() % (high - low + 1)

    def _random(self):
        t = (self.a + self.b + self.d) & MASK
        self.d = (self.d + 1) & MASK
        self.a = self.b ^ (self.b >> 9)
        self.b = (self.c + (self.c << 3)) & MASK
        self.c = ((self.c << 21) | (self.c >> 11)) & MASK
        self.c = (self.c + t) & MASK
        return t


def _nearest(lights, x, y, reach):
    """The closest one within reach (in pixels), or None. Of two at the same distance, the later one."""
    best, closest = None, reach * reach * 1000000
    for light in lights:
        distance = light.distance(x, y)
        if distance <= closest:
            best, closest = light, distance
    return best


def _toward_zero(value, by):
    """Division that drops the fraction, as whole-number division does in GDScript."""
    return value // by if value >= 0 else -(-value // by)


def _sine(turn):
    """The sine in thousandths. A full turn is 65536."""
    i = (turn >> 8) & 255
    half = i & 127
    value = SINE[half] if half <= 64 else SINE[128 - half]
    return value if i < 128 else -value
