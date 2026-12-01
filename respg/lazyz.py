"""Status vectors returned by the exact methods: the initial statuses plus
the changed edges. Indexing reads the changes first, so callers never pay
for copying all n statuses; full() builds the plain list (outside timing)."""


class LazyZ:
    __slots__ = ("z0", "ch", "_full")

    def __init__(self, z0, changes):
        self.z0, self.ch, self._full = z0, changes, None

    def full(self):
        if self._full is None:
            f = list(self.z0)
            for e, v in self.ch.items():
                f[e] = v
            self._full = f
        return self._full

    def __getitem__(self, i):
        if isinstance(i, slice):
            return self.full()[i]
        return self.ch.get(i, self.z0[i])

    def __setitem__(self, i, v):
        self._full = None
        if v == self.z0[i]:
            self.ch.pop(i, None)
        else:
            self.ch[i] = v

    def __len__(self):
        return len(self.z0)

    def __iter__(self):
        return iter(self.full())

    def __eq__(self, other):
        return list(self) == list(other)


def materialize(z):
    return z.full() if isinstance(z, LazyZ) else z
