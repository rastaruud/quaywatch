"""Internet quality: latency, jitter and packet loss measured with a series of short TCP connects."""
import asyncio
import time


def summarize(samples):
    """samples: milliseconds per probe, None = lost -> dict(sent, lost, loss, avg, jitter, best, worst)."""
    ok = [s for s in samples if s is not None]
    sent = len(samples)
    jit = sum(abs(a - b) for a, b in zip(ok, ok[1:])) / (len(ok) - 1) if len(ok) > 1 else 0.0
    return {"sent": sent, "lost": sent - len(ok), "loss": round(100.0 * (sent - len(ok)) / sent, 1) if sent else 100.0,
            "avg": round(sum(ok) / len(ok), 1) if ok else None, "jitter": round(jit, 1),
            "best": round(min(ok), 1) if ok else None, "worst": round(max(ok), 1) if ok else None}


async def _one(host, port, delay, timeout):
    await asyncio.sleep(delay)
    t0 = time.perf_counter()
    try:
        _r, w = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
    except Exception:
        return None
    ms = (time.perf_counter() - t0) * 1000
    w.close()
    try:
        await w.wait_closed()
    except Exception:
        pass
    return ms


async def probe(host, port=443, count=10, gap=0.3, timeout=2.0):
    """Start `count` connections `gap` seconds apart; the list keeps the order they were started in."""
    return await asyncio.gather(*(_one(host, port, i * gap, timeout) for i in range(count)))
