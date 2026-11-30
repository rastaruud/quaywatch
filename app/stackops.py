"""Whole-stack actions: which containers, in which order (parents first when starting, last when stopping)."""
from . import deps


def order(devs, reverse=False):
    """Sort the devices of one stack by dependency depth: a device comes after all its parents (if they are in the stack too).
    reverse=True gives the stop order (children first). Loops in the parents cannot hang this: depth is capped."""
    depth = deps.depth_map(devs)

    out = sorted(devs, key=lambda d: (depth[d["id"]], str(d.get("name", "")).lower(), d["id"]))
    return out[::-1] if reverse else out


ACTIONS = ("start", "stop", "restart", "update")


def plan(action, devs):
    """[(step, device)] for an action. restart = stop everything (children first), then start (parents first)."""
    if action == "restart":
        return [("stop", d) for d in order(devs, True)] + [("start", d) for d in order(devs)]
    if action == "stop":
        return [("stop", d) for d in order(devs, True)]
    return [(action, d) for d in order(devs)]
