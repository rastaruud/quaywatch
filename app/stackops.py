"""Whole-stack actions: which containers, in which order (parents first when starting, last when stopping)."""


def order(devs, reverse=False):
    """Sort the devices of one stack by dependency depth: a device comes after its parent_id (if the parent is in the stack too).
    reverse=True gives the stop order (children first). Loops in parent_id cannot hang this: depth is capped."""
    by_id = {d["id"]: d for d in devs}

    def depth(d):
        n, seen, cur = 0, {d["id"]}, d
        while cur.get("parent_id") in by_id and cur["parent_id"] not in seen:
            cur = by_id[cur["parent_id"]]
            seen.add(cur["id"])
            n += 1
        return n

    out = sorted(devs, key=lambda d: (depth(d), str(d.get("name", "")).lower(), d["id"]))
    return out[::-1] if reverse else out


ACTIONS = ("start", "stop", "restart", "update")


def plan(action, devs):
    """[(step, device)] for an action. restart = stop everything (children first), then start (parents first)."""
    if action == "restart":
        return [("stop", d) for d in order(devs, True)] + [("start", d) for d in order(devs)]
    if action == "stop":
        return [("stop", d) for d in order(devs, True)]
    return [(action, d) for d in order(devs)]
