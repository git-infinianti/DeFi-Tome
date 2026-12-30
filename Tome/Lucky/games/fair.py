"""Chance that nobody can bend, and that anyone can check afterwards.

The site picks a secret and shows its fingerprint. The player then adds a word. Round number n of the two
together always gives the same numbers, so once the secret is shown, every round can be played again.
"""
import hashlib
import hmac
import secrets


def new_secret():
    return secrets.token_hex(32)


def commitment(secret):
    """The fingerprint that is shown before the player adds a word."""
    return hashlib.sha256(secret.encode()).hexdigest()


class Draw:
    """An endless row of numbers for one round: HMAC-SHA256(secret, 'word:round:block'), four bytes at a time."""

    def __init__(self, secret, word, number):
        self._key, self._message = secret.encode(), f'{word}:{number}'
        self._block, self._bytes = 0, b''

    def _four(self):
        if len(self._bytes) < 4:
            self._bytes = hmac.new(self._key, f'{self._message}:{self._block}'.encode(), hashlib.sha256).digest()
            self._block += 1
        found, self._bytes = self._bytes[:4], self._bytes[4:]
        return int.from_bytes(found, 'big')

    def below(self, count):
        """A whole number from 0 up to count, each equally likely."""
        # Numbers from the uneven end would make the first ones a little more likely.
        fair = 2 ** 32 - 2 ** 32 % count
        while True:
            number = self._four()
            if number < fair:
                return number % count

    def ticket(self, count, of):
        """Whether this wins, with a chance of count in of. Both can be larger than below() can take."""
        return ((self._four() << 32) + self._four()) * of < count << 64

    def shuffled(self, items):
        """All items in a random order, drawn one by one."""
        rest = list(items)
        while rest:
            place = self.below(len(rest))
            rest[place], rest[-1] = rest[-1], rest[place]
            yield rest.pop()

    def weighted(self, weights):
        """The index of one of the weights, by how heavy it is."""
        number = self.below(sum(weights))
        for index, weight in enumerate(weights):
            number -= weight
            if number < 0:
                return index
