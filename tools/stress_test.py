#!/usr/bin/env python3
"""Exponential-ramp stress test through the ingress. Stdlib only.

  python tools/stress_test.py http://INGRESS_IP --admin-password ADMIN_PASSWORD

Stage k fires start_rps * 2^k requests/sec for --duration seconds (open loop:
requests are scheduled on a clock, latency is measured from the scheduled time).
Stops when error rate > --max-error-rate, or --max-rps is reached.
Error = network failure/timeout or HTTP status >= 400.
"""
import argparse
import json
import random
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def call(method, url, token=None, body=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, (json.loads(raw) if raw else None)
        except ValueError:
            return e.code, None
    except Exception:
        return 0, None


def setup(base, admin_pw):
    tag = str(int(time.time()))
    pw = "Stress-pass-1234"
    writer, reader = f"sw{tag}", f"sr{tag}"
    for u in (writer, reader):
        s, _ = call("POST", f"{base}/api/auth/register", None,
                    {"username": u, "email": f"{u}@example.com", "password": pw})
        assert s in (200, 201), f"register {u} failed: {s}"
    s, ad = call("POST", f"{base}/api/auth/login", None, {"username": "admin", "password": admin_pw})
    assert s == 200, f"admin login failed: {s}"
    s, wu = call("POST", f"{base}/api/auth/login", None, {"username": writer, "password": pw})
    assert s == 200, f"writer login failed: {s}"
    s, _ = call("PATCH", f"{base}/api/auth/users/{wu['user']['id']}/role", ad["access_token"] if "access_token" in ad else ad["token"], {"role": "poster"})
    assert s == 200, f"role promote failed: {s}"
    s, wu = call("POST", f"{base}/api/auth/login", None, {"username": writer, "password": pw})
    s2, ru = call("POST", f"{base}/api/auth/login", None, {"username": reader, "password": pw})
    assert s == 200 and s2 == 200, "relogin failed"
    tk = lambda d: d.get("access_token") or d.get("token")
    w_tok, r_tok = tk(wu), tk(ru)
    s, post = call("POST", f"{base}/api/posts", w_tok,
                   {"title": f"stress target {tag}", "body": "b", "categories": ["stress"], "status": "published"})
    assert s in (200, 201), f"target post failed: {s}"
    return w_tok, r_tok, post["id"]


def build_ops(base, w_tok, r_tok, post_id):
    n = [0]
    lock = threading.Lock()

    def uniq():
        with lock:
            n[0] += 1
            return n[0]

    return [
        (40, "GET posts list", lambda: call("GET", f"{base}/api/posts?page_size=20")),
        (10, "GET post by id", lambda: call("GET", f"{base}/api/posts/{post_id}")),
        (30, "GET comments", lambda: call("GET", f"{base}/api/comments?post_id={post_id}")),
        (10, "POST post", lambda: call("POST", f"{base}/api/posts", w_tok,
                                       {"title": f"stress {uniq()}", "body": "b", "categories": ["stress"], "status": "published"})),
        (10, "POST comment", lambda: call("POST", f"{base}/api/comments", r_tok,
                                          {"post_id": post_id, "body": f"stress {uniq()}"})),
    ]


def run_stage(rps, duration, ops, workers):
    weights = [o[0] for o in ops]
    results = []  # (name, ok, latency)
    lock = threading.Lock()

    def one(scheduled):
        _, name, fn = random.choices(ops, weights=weights)[0]
        status, _ = fn()
        lat = time.perf_counter() - scheduled
        with lock:
            results.append((name, status, lat))

    total = int(rps * duration)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(total):
            due = t0 + i / rps
            delay = due - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            pool.submit(one, due)
    wall = time.perf_counter() - t0
    return results, wall


def pct(sorted_vals, p):
    return sorted_vals[min(len(sorted_vals) - 1, int(len(sorted_vals) * p))] if sorted_vals else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--admin-password", required=True)
    ap.add_argument("--start-rps", type=int, default=2)
    ap.add_argument("--max-rps", type=int, default=512)
    ap.add_argument("--duration", type=int, default=10)
    ap.add_argument("--max-error-rate", type=float, default=0.05)
    ap.add_argument("--workers", type=int, default=200)
    a = ap.parse_args()
    base = a.base.rstrip("/")

    print("setup...")
    w_tok, r_tok, post_id = setup(base, a.admin_password)
    ops = build_ops(base, w_tok, r_tok, post_id)
    print(f"target post {post_id}; ramping from {a.start_rps} rps, {a.duration}s per stage\n")
    print(f"{'rps':>6} {'sent':>6} {'err%':>6} {'p50ms':>7} {'p95ms':>7} {'p99ms':>7} {'achieved':>9}  top errors")

    rps = a.start_rps
    last_good = 0
    while rps <= a.max_rps:
        res, wall = run_stage(rps, a.duration, ops, a.workers)
        errs = [r for r in res if r[1] == 0 or r[1] >= 400]
        rate = len(errs) / max(1, len(res))
        lats = sorted(r[2] for r in res)
        counts = {}
        for name, st, _ in errs:
            counts[f"{name}:{st}"] = counts.get(f"{name}:{st}", 0) + 1
        top = ", ".join(f"{k}x{v}" for k, v in sorted(counts.items(), key=lambda x: -x[1])[:3])
        print(f"{rps:>6} {len(res):>6} {rate*100:>5.1f}% {pct(lats,.5)*1000:>7.0f} {pct(lats,.95)*1000:>7.0f} "
              f"{pct(lats,.99)*1000:>7.0f} {len(res)/wall:>9.1f}  {top}")
        if rate > a.max_error_rate:
            print(f"\nstopped: error rate {rate*100:.1f}% > {a.max_error_rate*100:.0f}% at {rps} rps; last good stage: {last_good} rps")
            return
        last_good = rps
        rps *= 2
    print(f"\nreached max {a.max_rps} rps without exceeding the error threshold")


if __name__ == "__main__":
    main()
