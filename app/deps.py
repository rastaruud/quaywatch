"""Dependencies between devices: a device can depend on several others ("depends on" = its parents).

The first parent is also kept in devices.parent_id (old exports, older clients); the whole ordered list is in devices.parent_ids ("3,7")."""
MAX_PARENTS = 8
WALK_LIMIT = 200          # devices looked at per walk; a loop in bad data can never hang anything


def parse(text):
    """'3, 7,x,3' -> [3, 7] (numbers only, no duplicates, order kept)."""
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in out:
            out.append(int(part))
    return out


def dump(ids):
    return ",".join(str(i) for i in ids)


def parents(row):
    """All parent ids of a device row/dict: parent_ids when set, else the single old parent_id."""
    ids = parse(row.get("parent_ids") if hasattr(row, "get") else row["parent_ids"])
    first = row.get("parent_id") if hasattr(row, "get") else row["parent_id"]
    if not ids and first:
        ids = [int(first)]
    return ids


def clean(ids, own_id, exists, parents_of):
    """Validate a list of parent ids; returns (ids, error). exists(id) -> bool, parents_of(id) -> list of ids.
    Fails on: unknown device, itself, more than MAX_PARENTS, or a loop (a parent that already depends on this device)."""
    out = []
    for i in ids or []:
        if i in out:
            continue
        out.append(int(i))
    if len(out) > MAX_PARENTS:
        return [], f"a device can depend on at most {MAX_PARENTS} others"
    for p in out:
        if own_id is not None and p == own_id:
            return [], "a device cannot depend on itself"
        if not exists(p):
            return [], "the device it depends on does not exist"
        if own_id is not None and reaches(p, own_id, parents_of):
            return [], "that would create a loop of dependencies"
    return out, None


def reaches(start, target, parents_of):
    """True when walking up from `start` through its parents arrives at `target`."""
    seen, todo = set(), [start]
    while todo and len(seen) < WALK_LIMIT:
        cur = todo.pop()
        if cur == target:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        todo.extend(parents_of(cur))
    return False


def down_ancestor(start_ids, parents_of, is_down):
    """The nearest device (breadth first) in the parent graph above `start_ids` that is_down(id) says is down; None if none."""
    seen, level = set(), list(start_ids)
    while level and len(seen) < WALK_LIMIT:
        nxt = []
        for pid in level:
            if pid in seen:
                continue
            seen.add(pid)
            if is_down(pid):
                return pid
            nxt.extend(parents_of(pid))
        level = nxt
    return None


def depth_map(devs):
    """{id: longest chain of parents above it inside this list}; used to order stack actions. Loops are cut."""
    by_id = {d["id"]: d for d in devs}
    memo = {}

    def depth(i, path):
        if i in memo:
            return memo[i]
        ps = [p for p in parents(by_id[i]) if p in by_id and p not in path]
        memo[i] = 0 if not ps else 1 + max(depth(p, path | {i}) for p in ps)
        return memo[i]

    return {i: depth(i, frozenset()) for i in by_id}
