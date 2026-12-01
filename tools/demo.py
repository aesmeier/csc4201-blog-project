#!/usr/bin/env python3
"""End-to-end check of the Post and Comment services (and the comment saga).

  python tools/demo.py http://<INGRESS_IP> --secret <DEV_JWT_SECRET>

Locally (services on different ports):
  python tools/demo.py --post-url http://localhost:8001 --comment-url http://localhost:8002

Needs: pip install pyjwt
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from make_token import make_token

passed = failed = 0


def call(method, url, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw else None)


def check(label, ok, extra=""):
    global passed, failed
    print(f"  [{'PASS' if ok else 'FAIL'}] {label} {extra}")
    if ok:
        passed += 1
    else:
        failed += 1


def wait_for(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        result = fn()
        if result:
            return result
        time.sleep(0.5)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default=None, help="gateway URL for both services")
    ap.add_argument("--post-url")
    ap.add_argument("--comment-url")
    ap.add_argument("--secret", default=None)
    a = ap.parse_args()
    post_url = (a.post_url or a.base or "http://localhost:8001").rstrip("/")
    comment_url = (a.comment_url or a.base or "http://localhost:8002").rstrip("/")

    alice = make_token("poster", "alice", secret=a.secret)
    bob = make_token("commenter", "bob", secret=a.secret)
    carol = make_token("poster", "carol", secret=a.secret)
    admin = make_token("admin", "root", secret=a.secret)
    tag = str(int(time.time()))  # keeps reruns from colliding

    print("\n== Health ==")
    s, _ = call("GET", f"{post_url}/api/posts/healthz")
    check("post service healthy", s == 200)
    s, _ = call("GET", f"{comment_url}/api/comments/healthz")
    check("comment service healthy", s == 200)

    print("\n== Authorization ==")
    s, _ = call("POST", f"{post_url}/api/posts", None, {"title": "x", "body": "y"})
    check("create post without token -> 401", s == 401, f"(got {s})")
    s, _ = call("POST", f"{post_url}/api/posts", bob, {"title": "x", "body": "y"})
    check("commenter cannot create post -> 403", s == 403, f"(got {s})")
    s, _ = call("POST", f"{post_url}/api/posts", alice, {"title": "", "body": "y"})
    check("empty title -> 422", s == 422, f"(got {s})")

    print("\n== Posts ==")
    s, p1 = call("POST", f"{post_url}/api/posts", alice, {
        "title": f"Intro to microservices {tag}",
        "body": f"Services communicate over REST and events. Kubernetes runs them. marker{tag}",
        "categories": ["Architecture", "kubernetes"], "status": "published"})
    check("poster creates published post -> 201", s == 201, f"(got {s})")
    pid = p1["id"]
    s, p2 = call("POST", f"{post_url}/api/posts", alice, {
        "title": f"Deploying to GKE {tag}", "body": "Autopilot clusters and CI pipelines.",
        "categories": ["kubernetes", "devops"], "status": "published"})
    check("second published post", s == 201)
    s, draft = call("POST", f"{post_url}/api/posts", alice,
                    {"title": f"Secret draft {tag}", "body": "not ready", "categories": ["draft"]})
    check("draft created (default status)", s == 201 and draft["status"] == "draft")

    s, got = call("GET", f"{post_url}/api/posts/{pid}")
    check("anyone can read a published post", s == 200 and got["author"]["username"] == "alice")
    s, _ = call("GET", f"{post_url}/api/posts/{draft['id']}")
    check("anonymous cannot see a draft -> 404", s == 404, f"(got {s})")
    s, _ = call("GET", f"{post_url}/api/posts/{draft['id']}", bob)
    check("other user cannot see a draft -> 404", s == 404, f"(got {s})")
    s, _ = call("GET", f"{post_url}/api/posts/{draft['id']}", alice)
    check("author can see own draft", s == 200)

    s, lst = call("GET", f"{post_url}/api/posts?category=kubernetes")
    check("filter by category", s == 200 and {i["id"] for i in lst["items"]} >= {pid, p2["id"]})
    s, lst = call("GET", f"{post_url}/api/posts?q=marker{tag}&sort=relevance")
    check("keyword search finds the post", s == 200 and lst["total"] == 1 and lst["items"][0]["id"] == pid)
    s, lst = call("GET", f"{post_url}/api/posts?author={p1['author']['id']}")
    check("filter by author", s == 200 and lst["total"] >= 2)
    s, lst = call("GET", f"{post_url}/api/posts?from=2020-01-01&to=2099-12-31")
    check("filter by date range", s == 200 and lst["total"] >= 2)
    check("drafts hidden from public list", all(i["id"] != draft["id"] for i in lst["items"]))
    s, _ = call("GET", f"{post_url}/api/posts?sort=relevance")
    check("relevance without q -> 422", s == 422, f"(got {s})")
    s, rel = call("GET", f"{post_url}/api/posts/{pid}/related")
    check("related posts share a category", s == 200 and any(i["id"] == p2["id"] for i in rel["items"]))
    s, cats = call("GET", f"{post_url}/api/categories")
    check("categories with counts", s == 200 and any(c["name"] == "kubernetes" for c in cats["items"]))

    s, upd = call("PUT", f"{post_url}/api/posts/{pid}", alice, {
        "title": f"Intro to microservices (edited) {tag}", "body": f"edited marker{tag}",
        "categories": ["architecture", "kubernetes"], "comments_enabled": True})
    check("author edits post", s == 200 and "edited" in upd["title"])
    s, _ = call("PUT", f"{post_url}/api/posts/{pid}", carol, {"title": "hijack", "body": "x"})
    check("other poster cannot edit -> 403", s == 403, f"(got {s})")
    s, _ = call("POST", f"{post_url}/api/posts/{pid}/publish", alice)
    check("publishing twice -> 409", s == 409, f"(got {s})")
    s, pub = call("POST", f"{post_url}/api/posts/{draft['id']}/publish", alice)
    check("publish a draft", s == 200 and pub["status"] == "published")
    s, mine = call("GET", f"{post_url}/api/posts/mine", alice)
    check("my posts", s == 200 and mine["total"] >= 3)

    print("\n== Comment saga: accepted ==")
    s, c1 = call("POST", f"{comment_url}/api/comments", bob, {"post_id": pid, "body": "Great post!"})
    check("submit -> 202 PENDING", s == 202 and c1["status"] == "PENDING", f"(got {s})")
    s, lst = call("GET", f"{comment_url}/api/comments?post_id={pid}", bob)
    check("author sees own pending comment", s == 200 and any(i["id"] == c1["id"] for i in lst["items"]))
    s, lst = call("GET", f"{comment_url}/api/comments?post_id={pid}")
    check("anonymous does not see pending", s == 200 and all(i["id"] != c1["id"] for i in lst["items"]))
    final = wait_for(lambda: (lambda r: r[1] if r[1]["status"] != "PENDING" else None)(
        call("GET", f"{comment_url}/api/comments/{c1['id']}", bob)))
    check("comment became VISIBLE via events", final is not None and final["status"] == "VISIBLE",
          f"(status {final and final['status']})")

    s, r1 = call("POST", f"{comment_url}/api/comments", alice,
                 {"post_id": pid, "parent_id": c1["id"], "body": "Thanks Bob"})
    check("reply accepted for processing", s == 202)
    wait_for(lambda: call("GET", f"{comment_url}/api/comments/{r1['id']}", alice)[1]["status"] == "VISIBLE")
    s, lst = call("GET", f"{comment_url}/api/comments?post_id={pid}")
    top = next((i for i in lst["items"] if i["id"] == c1["id"]), None)
    check("thread shows reply under parent", top is not None and any(r["id"] == r1["id"] for r in top["replies"]))
    s, _ = call("POST", f"{comment_url}/api/comments", bob,
                {"post_id": pid, "parent_id": r1["id"], "body": "nested"})
    check("reply to a reply -> 422 (one level only)", s == 422, f"(got {s})")
    s, _ = call("POST", f"{comment_url}/api/comments", None, {"post_id": pid, "body": "anon"})
    check("comment without token -> 401", s == 401, f"(got {s})")
    s, ed = call("PUT", f"{comment_url}/api/comments/{c1['id']}", bob, {"body": "Great post! (edited)"})
    check("author edits comment", s == 200 and "edited" in ed["body"])
    s, _ = call("PUT", f"{comment_url}/api/comments/{c1['id']}", alice, {"body": "nope"})
    check("non-author cannot edit -> 403", s == 403, f"(got {s})")

    print("\n== Comment saga: rejected (compensation) ==")
    s, closed = call("POST", f"{post_url}/api/posts", alice, {
        "title": f"Comments off {tag}", "body": "no comments here", "status": "published",
        "comments_enabled": False})
    s, c2 = call("POST", f"{comment_url}/api/comments", bob, {"post_id": closed["id"], "body": "hello?"})
    final = wait_for(lambda: (lambda r: r[1] if r[1]["status"] != "PENDING" else None)(
        call("GET", f"{comment_url}/api/comments/{c2['id']}", bob)))
    check("comments disabled -> REJECTED", final is not None and final["status"] == "REJECTED"
          and final["reason"] == "COMMENTS_DISABLED", f"({final and (final['status'], final['reason'])})")
    s, c3 = call("POST", f"{comment_url}/api/comments", bob,
                 {"post_id": "11111111-1111-1111-1111-111111111111", "body": "ghost post"})
    final = wait_for(lambda: (lambda r: r[1] if r[1]["status"] != "PENDING" else None)(
        call("GET", f"{comment_url}/api/comments/{c3['id']}", bob)))
    check("missing post -> REJECTED POST_NOT_FOUND", final is not None
          and final["reason"] == "POST_NOT_FOUND", f"({final and final['reason']})")
    s, mine = call("GET", f"{comment_url}/api/comments/mine?status=REJECTED", bob)
    check("rejected comments listed under /mine", s == 200 and mine["total"] >= 2)

    print("\n== Deleting ==")
    s, _ = call("DELETE", f"{comment_url}/api/comments/{c1['id']}", bob)
    check("author deletes comment -> 204", s == 204, f"(got {s})")
    s, lst = call("GET", f"{comment_url}/api/comments?post_id={pid}")
    top = next((i for i in lst["items"] if i["id"] == c1["id"]), None)
    check("deleted parent kept as placeholder with its reply",
          top is not None and top["body"] == "[deleted]" and len(top["replies"]) == 1)
    s, _ = call("DELETE", f"{post_url}/api/posts/{pid}", carol)
    check("other poster cannot delete post -> 403", s == 403, f"(got {s})")
    s, _ = call("DELETE", f"{post_url}/api/posts/{pid}", admin)
    check("admin deletes post -> 204", s == 204, f"(got {s})")
    s, _ = call("GET", f"{post_url}/api/posts/{pid}")
    check("deleted post is gone -> 404", s == 404)
    gone = wait_for(lambda: call("GET", f"{comment_url}/api/comments?post_id={pid}")[1]["total"] == 0)
    check("PostDeleted event removed its comments", bool(gone))

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
