
"""
local redis like cache
"""

# %% baseline set/get/delete

from dataclasses import dataclass
import time
from typing import Any, Optional


@dataclass
class Entry:
    value: Any
    expires_at: Optional[float] = None  # monotonic timestamp, None = persistent


class LocalRedis:
    def __init__(self) -> None:
        self._storage: dict[str, Entry] = {}

    def _is_expired(self, entry: Entry) -> bool:
        return entry.expires_at is not None and time.monotonic() >= entry.expires_at

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        if ttl is not None and ttl <= 0:
            self._storage.pop(key, None)
            return
        expires_at = time.monotonic() + ttl if ttl is not None else None
        self._storage[key] = Entry(value=value, expires_at=expires_at)

    def get(self, key: str) -> Optional[Any]:
        entry = self._storage.get(key)
        if entry is None:
            return None
        if self._is_expired(entry):
            del self._storage[key]
            return None
        return entry.value

    def delete(self, key: str) -> bool:
        entry = self._storage.pop(key, None)
        if entry is None or self._is_expired(entry):
            return False
        return True

## test -----------------------------------------------------------------------

cache = LocalRedis()
cache.set('test:d123', {'test':'123'}, 5)
cache.get('test:d123')
time.sleep(5)
cache.get('test:d123')


# %% single transaction
from dataclasses import dataclass
import time
from typing import Any, Optional

_DELETED = object()  # sentinel distinguishing "deleted in tx" from "untouched in tx"

from loguru import logger


@dataclass
class Entry:
    value: Any
    expires_at: Optional[float] = None


class LocalRedis:

    def __init__(self) -> None:
        self._storage: dict[str, Entry] = {}
        self._tx_stack: Optional[dict[str, Any]] = None

    def _is_expired(self, entry: Entry) -> bool:
        return entry.expires_at is not None and time.monotonic() >= entry.expires_at

    def _target(self) -> dict[str, Any]:
        return self._tx_stack if self._tx_stack is not None else self._storage

    def _print_stack(self):
        print(f"{self._tx_stack}")

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        if ttl is not None and ttl <= 0:
            self.delete(key)
            return
        expires_at = time.monotonic() + ttl if ttl is not None else None
        self._target()[key] = Entry(value=value, expires_at=expires_at)

    def get(self, key: str) -> Optional[Any]:
        if self._tx_stack is not None and key in self._tx_stack:
            item = self._tx_stack[key]
            if item is _DELETED:
                return None
            if self._is_expired(item):
                self._tx_stack[key] = _DELETED
                return None
            return item.value

        item = self._storage.get(key)
        if item is None:
            return None
        if self._is_expired(item):
            del self._storage[key]
            return None
        return item.value

    def delete(self, key: str) -> bool:
        existed = self.get(key) is not None
        if self._tx_stack is not None:
            self._tx_stack[key] = _DELETED
        else:
            self._storage.pop(key, None)
        return existed

    def begin(self) -> None:
        if self._tx_stack is not None:
            raise RuntimeError("Transaction already in progress")
        self._tx_stack = {}

    def rollback(self) -> bool:
        if self._tx_stack is None:
            return False
        self._tx_stack = None
        return True

    def commit(self) -> bool:
        if self._tx_stack is None:
            return False

        new_storage = self._storage.copy()
        for key, val in self._tx_stack.items():
            if val is _DELETED:
                new_storage.pop(key, None)
            else:
                new_storage[key] = val

        self._storage = new_storage
        self._tx_stack = None
        return True


## scratch
cache = LocalRedis()
cache.set("a","v0")
cache.set("c","keep")
cache.get('c')

cache.begin()
cache._target() == cache._tx_stack

# a -> "v1000" 1st call
cache.set("a", "v1000")
cache._print_stack() # {'a': Entry(value='v1000', expires_at=None)}

# a -> "v1000" 2nd call
cache.set("a", "v1000")
cache._target() # {'a': Entry(value='v1000', expires_at=None)}
cache._print_stack()

cache.set("b", "v1")
cache._target()
cache._print_stack()

cache.commit()
cache._storage

# Are all dataclasses immutable?
# No—by default, @dataclass classes are mutable (entry.value = "new" works).
# To enforce immutability, you must pass @dataclass(frozen=True), which raises FrozenInstanceError
# if anything tries to mutate an attribute in place.
# In our LocalRedis, Entry was only treated as immutable by convention because set() always constructed a brand-new Entry(...).

# People often say "primitives (int, str) behave like copies" (value semantics) because
# immutability makes it impossible for b to accidentally mutate a:


a = "hello"
b = a          # Both point to the same "hello" object in memory
b = "world"    # b repoints to a new "world" object; a is still "hello"

# Compare that with a mutable list or dict:
a = [[1, 2], [3, 4]]
b = a.copy()   # Shallow copy: new outer list, same inner lists
b.append([5])  # Only affects b
b[0][0] = 99   # Mutates the shared inner list -> a is now [[99, 2], [3, 4]]!

# To get a true deep copy of nested mutable structures (list of dicts, etc.), you must explicitly call copy.deepcopy(a).

# THREE LEVELS OF COPYING IN PYTHON
#
# 1. Assignment (b = a):
#    - Zero copy (alias only): `a is b` is True.
#    - Same outer container, same inner items. Mutating b mutates a.
#
# 2. Shallow Copy (b = a.copy() or list(a) or a[:]):
#    - 1 level deep: `a is b` is False, `a[0] is b[0]` is True.
#    - New outer container, shared inner items.
#    - Top-level add/remove/rebind is isolated, but nested mutable items stay shared.
#
# 3. Deep Copy (b = copy.deepcopy(a)):
#    - Recursive: `a is b` is False, `a[0] is b[0]` is False.
#    - New outer container and new inner items at every depth. Fully isolated.

# PYTHON COPY & MUTABILITY CHEAT SHEET
# Rule: Python NEVER deep-copies by default; everything passes object references.
#
# 1. Immutable types (int, float, str, tuple, frozenset):
#    - Assignment (b = a) shares the reference, but value cannot change in place.
#    - Reassignment (b = "new") creates a new object and repoints b -> acts like value copy.
#
# 2. Mutable containers (list, dict, set, standard dataclass):
#    - Assignment (b = a): Both point to the exact same object (mutating b mutates a).
#    - Shallow copy (b = a.copy()): Isolates top-level add/remove/rebind,
#      but nested mutable items (e.g., list of dicts) remain shared.
#    - Deep copy (copy.deepcopy(a)): Required to fully isolate nested mutable structures.
#
# 3. Copy-on-Write Dict Pattern (e.g., atomic commit):
#    - new_d = d.copy(); new_d[k] = new_val; d = new_d
#    - Safe and O(N) pointer copy as long as values are replaced rather than mutated in place.

# %% multi/nested transactions
## tx stack as list of dict with -1

from dataclasses import dataclass
import time
from typing import Any, Optional

_DELETED = object()  # sentinel distinguishing "deleted in tx" from "untouched in tx"

from loguru import logger


@dataclass
class Entry:
    value: Any
    expires_at: Optional[float] = None


class LocalRedis:

    def __init__(self) -> None:
        self._storage: dict[str, Entry] = {}
        self._tx_stack: list[dict[str, Any]] = []

    def _log_stack(self):
        logger.debug(f"{self._tx_stack}")

    def _is_expired(self, entry: Entry) -> bool:
        return entry.expires_at is not None and time.monotonic() >= entry.expires_at

    def _target(self) -> dict[str, Any]:
        # Active transaction top frame if in a transaction, else base storage
        return self._tx_stack[-1] if self._tx_stack else self._storage

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        if ttl is not None and ttl <= 0: # negative ttl
            self.delete(key)
            return
        expires_at = time.monotonic() + ttl if ttl is not None else None
        self._target()[key] = Entry(value=value, expires_at=expires_at)

    def delete(self, key: str) -> bool:
        existed = self.get(key) is not None
        if self._tx_stack:
            # Record tombstone in current tx frame so outer frames/storage are shadowed
            self._tx_stack[-1][key] = _DELETED
        else:
            self._storage.pop(key, None)
        return existed

    def get(self, key: str) -> Optional[Any]:
        # 1. Search transaction frames from newest (top) to oldest
        for frame in reversed(self._tx_stack):
            if key in frame:
                val = frame[key]
                if val is _DELETED:
                    return None
                if self._is_expired(val):
                    frame[key] = _DELETED
                    return None
                return val.value

        # 2. Fall back to committed base storage
        entry = self._storage.get(key)
        if entry is None:
            return None
        if self._is_expired(entry):
            del self._storage[key]
            return None
        return entry.value

    def begin(self) -> None:
        self._tx_stack.append({})

    def rollback(self) -> bool:
        if not self._tx_stack:
            return False
        self._tx_stack.pop()
        return True

    def commit(self) -> bool:
        if not self._tx_stack:
            return False
        top = self._tx_stack.pop()
        if self._tx_stack:
            self._tx_stack[-1].update(top)
        else:
            new_storage = self._storage.copy()
            for key, val in top.items():
                if val is _DELETED:
                    new_storage.pop(key, None)
                else:
                    new_storage[key] = val
            self._storage = new_storage
        return True


cache = LocalRedis()
# cache.set('test:d123', {'test':'123'}, )
# cache.get('test:d123')
cache.set("a","v0")
cache.set("c","keep")
cache.get('c')

cache.begin()
# _target() sees _tx_stack is not empty, so it returns _tx_stack[-1] (that new empty dict) instead of _storage.
# append enw empty dict to _tx_stack
# _tx_stack = [{}]
cache._target() == cache._tx_stack[-1]  # cache._target() == {} also True

# a -> "v1000" 1st call
cache.set("a", "v1000")
cache._log_stack()

# a -> "v1000" 2nd call
cache.set("a", "v1000")
cache._target() # {'a': Entry(value='v1000', expires_at=None)}
# _target() returns the exact same dict _tx_stack[-1]
# Python executes target["a"] = "v1000", which overwrites "a" inside that dict
# _tx_stack = [ {"a": "v1000"} ] (still just one entry for "a")
cache._log_stack()

cache.set("b", "v1")
cache._target()
# _target() returns _tx_stack[-1].
# Python executes target["b"] = "v1".
# cache.rollback()
cache._log_stack()
cache.commit()
