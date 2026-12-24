"""A separate large-area propagation model, not a change to the reference RNG.

Sample the fixed shadow of just the pairs encountered, symmetrically and
independently of call order. Quantized normal with tails clipped at 3 sigma.
Only for synthetic propagation, never for identities or protocol randomness.
"""
from __future__ import annotations

from array import array
from functools import lru_cache
from hashlib import blake2s
from math import isfinite
from statistics import NormalDist
from struct import Struct

_PAIR = Struct("!QHH")


@lru_cache(maxsize=1)
def _quantiles():
    inverse = NormalDist().inv_cdf
    return array("d", (min(3., max(-3., inverse((i+.5)/65536))) for i in range(65536)))


class SparseShadow:
    def __init__(self, seed, sigma):
        if not isfinite(sigma) or sigma < 0:
            raise ValueError("invalid shadow standard deviation")
        self.minimum = -3*sigma
        quantiles = _quantiles()

        @lru_cache(maxsize=131072)
        def draw(a, b):
            word = blake2s(_PAIR.pack(seed, a, b), digest_size=2).digest()
            return sigma*quantiles[(word[0] << 8) | word[1]]
        self.draw = draw

    def __getitem__(self, pair):
        a, b = pair
        return self.draw(a,b) if a <= b else self.draw(b,a)
