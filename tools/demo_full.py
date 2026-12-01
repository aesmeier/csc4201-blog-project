#!/usr/bin/env python3
"""End-to-end check of the whole backend using real accounts and real tokens:
Auth -> Post/Comment -> events -> Notification.

  python tools/demo_full.py http://<INGRESS_IP> --admin-password <ADMIN_PASSWORD>

Needs the Auth service seeded with an admin (ADMIN_PASSWORD) and Post/Comment/Notification
running with AUTH_MODE=jwks. No third-party packages required.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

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
    passed, failed = (passed + 1, failed) if ok else (passed, failed + 1)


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
    ap.add_argument("base", nargs="?", default=None)
    ap.add_argument("--auth-url")
    ap.add_argument("--post-url")
    ap.add_argument("--comment-url")
    ap.add_argument("--notification-url")
    ap.add_argument("--admin-password", required=True)
    a = ap.parse_args()
    d = "http://localhost"
    AUTH = (a.auth_url or a.base or f"{d}:8003").rstrip("/")
    POST = (a.post_url or a.base or f"{d}:8001").rstrip("/")
    COMMENT = (a.comment_url or a.base or f"{d}:8002").rstrip("/")
    NOTIFY = (a.notification_url or a.base or f"{d}:8004").rstrip("/")
    tag = str(int(time.time()))[-7:]
    writer, reader = f"writer{tag}", f"reader{tag}"
    pw = "correct-horse-1"

    print("\n== Health ==")
    for name, url, path in [("auth", AUTH, "/api/auth/healthz"), ("post", POST, "/api/posts/healthz"),
                            ("comment", COMMENT, "/api/comments/healthz"),
                            ("notification", NOTIFY, "/api/notifications/healthz")]:
        s, _ = call("GET", url + path)
        check(f"{name} healthy", s == 200)

    print("\n== Auth: registration and login ==")
    s, u1 = call("POST", f"{AUTH}/api/auth/register", None, {"username": writer, "email": f"{writer}@example.com", "password": pw})
    check("register -> 201, role commenter", s == 201 and u1["role"] == "commenter", f"(got {s})")
    s, u2 = call("POST", f"{AUTH}/api/auth/register", None, {"username": reader, "email": f"{reader}@example.com", "password": pw})
    check("register second user", s == 201)
    s, _ = call("POST", f"{AUTH}/api/auth/register", None, {"username": writer.upper(), "email": "x@example.com", "password": pw})
    check("duplicate username (any case) -> 409", s == 409, f"(got {s})")
    s, _ = call("POST", f"{AUTH}/api/auth/register", None, {"username": f"n{tag}", "email": f"{writer}@example.com", "password": pw})
    check("duplicate email -> 409", s == 409, f"(got {s})")
    s, _ = call("POST", f"{AUTH}/api/auth/register", None, {"username": "ab", "email": "bad", "password": "short"})
    check("invalid input -> 422", s == 422, f"(got {s})")
    s, _ = call("POST", f"{AUTH}/api/auth/login", None, {"username": writer, "password": "wrong-password"})
    check("wrong password -> 401", s == 401, f"(got {s})")
    s, _ = call("POST", f"{AUTH}/api/auth/login", None, {"username": "nobody" + tag, "password": pw})
    check("unknown user -> 401", s == 401, f"(got {s})")
    s, lg = call("POST", f"{AUTH}/api/auth/login", None, {"username": writer, "password": pw})
    check("login -> token", s == 200 and lg["token_type"] == "Bearer" and lg["expires_in"] == 3600)
    w_tok_commenter = lg["access_token"]
    s, lg = call("POST", f"{AUTH}/api/auth/login", None, {"username": reader, "password": pw})
    r_tok = lg["access_token"]
    s, me = call("GET", f"{AUTH}/api/auth/me", w_tok_commenter)
    check("/me returns the caller", s == 200 and me["username"] == writer)
    s, _ = call("GET", f"{AUTH}/api/auth/me")
    check("/me without token -> 401", s == 401)
    s, pub = call("GET", f"{AUTH}/api/auth/users/{u1['id']}")
    check("public profile has no email", s == 200 and "email" not in pub)
    s, jw = call("GET", f"{AUTH}/api/auth/.well-known/jwks.json")
    check("JWKS has an RS256 key with a kid", s == 200 and jw["keys"][0]["alg"] == "RS256" and jw["keys"][0]["kid"])

    print("\n== Auth: admin ==")
    s, _ = call("GET", f"{AUTH}/api/auth/users", r_tok)
    check("non-admin cannot list users -> 403", s == 403, f"(got {s})")
    s, ad = call("POST", f"{AUTH}/api/auth/login", None, {"username": "admin", "password": a.admin_password})
    check("seeded admin can log in", s == 200 and ad["user"]["role"] == "admin", f"(got {s})")
    admin = ad["access_token"]
    s, lst = call("GET", f"{AUTH}/api/auth/users?page_size=100", admin)
    check("admin lists users", s == 200 and lst["total"] >= 3)
    s, _ = call("PATCH", f"{AUTH}/api/auth/users/{u1['id']}/role", r_tok, {"role": "poster"})
    check("non-admin cannot change roles -> 403", s == 403, f"(got {s})")
    s, _ = call("PATCH", f"{AUTH}/api/auth/users/{u1['id']}/role", admin, {"role": "king"})
    check("invalid role -> 422", s == 422, f"(got {s})")
    s, up = call("PATCH", f"{AUTH}/api/auth/users/{u1['id']}/role", admin, {"role": "poster"})
    check("admin promotes writer to poster", s == 200 and up["role"] == "poster")
    s, _ = call("POST", f"{POST}/api/posts", w_tok_commenter, {"title": "t", "body": "b"})
    check("old token keeps old role until expiry -> 403", s == 403, f"(got {s})")
    s, lg = call("POST", f"{AUTH}/api/auth/login", None, {"username": writer, "password": pw})
    w_tok = lg["access_token"]
    s, _ = call("POST", f"{POST}/api/posts", w_tok, {"title": f"auth check {tag}", "body": "b"})
    check("new token has the poster role -> 201", s == 201, f"(got {s})")
    s, _ = call("PATCH", f"{AUTH}/api/auth/users/{ad['user']['id']}/role", admin, {"role": "poster"})
    check("admin cannot demote self -> 409", s == 409, f"(got {s})")
    s, _ = call("DELETE", f"{AUTH}/api/auth/users/{ad['user']['id']}", admin)
    check("admin cannot delete self -> 409", s == 409, f"(got {s})")

    print("\n== Notifications: subscriptions ==")
    cat = f"cat{tag}"
    s, sub_a = call("POST", f"{NOTIFY}/api/notifications/subscriptions", r_tok, {"target_type": "author", "target_id": u1["id"]})
    check("subscribe to author -> 201", s == 201, f"(got {s})")
    s, sub_c = call("POST", f"{NOTIFY}/api/notifications/subscriptions", r_tok, {"target_type": "category", "target_id": cat.upper()})
    check("subscribe to category (lowercased) -> 201", s == 201 and sub_c["target_id"] == cat, f"(got {s})")
    s, _ = call("POST", f"{NOTIFY}/api/notifications/subscriptions", r_tok, {"target_type": "author", "target_id": u1["id"]})
    check("duplicate subscription -> 409", s == 409, f"(got {s})")
    s, _ = call("POST", f"{NOTIFY}/api/notifications/subscriptions", r_tok, {"target_type": "tag", "target_id": "x"})
    check("invalid target type -> 422", s == 422, f"(got {s})")
    s, _ = call("GET", f"{NOTIFY}/api/notifications/subscriptions")
    check("subscriptions need a token -> 401", s == 401, f"(got {s})")
    s, subs = call("GET", f"{NOTIFY}/api/notifications/subscriptions", r_tok)
    check("list subscriptions", s == 200 and len(subs["items"]) == 2)

    print("\n== Notifications: new post (PostPublished event) ==")
    s, post = call("POST", f"{POST}/api/posts", w_tok, {"title": f"Hello subscribers {tag}", "body": "first!", "categories": [cat], "status": "published"})
    check("writer publishes a post", s == 201)
    got = wait_for(lambda: call("GET", f"{NOTIFY}/api/notifications?unread=true", r_tok)[1]["total"] >= 1)
    check("subscriber got a notification via the event", bool(got))
    s, inbox = call("GET", f"{NOTIFY}/api/notifications", r_tok)
    new_posts = [n for n in inbox["items"] if n["type"] == "NEW_POST" and n["link"] == f"/posts/{post['id']}"]
    check("exactly one NEW_POST despite author + category subscriptions", len(new_posts) == 1, f"(got {len(new_posts)})")
    check("message names the author and post", writer in new_posts[0]["message"] and "Hello subscribers" in new_posts[0]["message"])
    s, cnt = call("GET", f"{NOTIFY}/api/notifications/unread-count", r_tok)
    check("unread count", s == 200 and cnt["unread"] == 1, f"({cnt})")
    s, w_inbox = call("GET", f"{NOTIFY}/api/notifications", w_tok)
    check("author is not notified about own post", w_inbox["total"] == 0)
    s, _ = call("POST", f"{NOTIFY}/api/notifications/{new_posts[0]['id']}/read", w_tok)
    check("cannot mark someone else's notification -> 404", s == 404, f"(got {s})")
    s, _ = call("POST", f"{NOTIFY}/api/notifications/{new_posts[0]['id']}/read", r_tok)
    check("mark read -> 204", s == 204, f"(got {s})")
    s, cnt = call("GET", f"{NOTIFY}/api/notifications/unread-count", r_tok)
    check("unread count drops to 0", cnt["unread"] == 0)

    print("\n== Notifications: comments and replies (CommentAccepted event) ==")
    s, c1 = call("POST", f"{COMMENT}/api/comments", r_tok, {"post_id": post["id"], "body": "Nice one"})
    check("reader comments (202)", s == 202, f"(got {s})")
    got = wait_for(lambda: [n for n in call("GET", f"{NOTIFY}/api/notifications", w_tok)[1]["items"] if n["type"] == "NEW_COMMENT"])
    check("post author notified of the comment", bool(got) and reader in got[0]["message"])
    s, r_inbox = call("GET", f"{NOTIFY}/api/notifications?unread=true", r_tok)
    check("commenter not notified of own comment", r_inbox["total"] == 0)
    wait_for(lambda: call("GET", f"{COMMENT}/api/comments/{c1['id']}", r_tok)[1]["status"] == "VISIBLE")
    s, rep = call("POST", f"{COMMENT}/api/comments", w_tok, {"post_id": post["id"], "parent_id": c1["id"], "body": "Thanks!"})
    check("writer replies (202)", s == 202, f"(got {s})")
    got = wait_for(lambda: [n for n in call("GET", f"{NOTIFY}/api/notifications", r_tok)[1]["items"] if n["type"] == "NEW_REPLY"])
    check("parent comment author notified of the reply", bool(got) and writer in got[0]["message"])
    s, w_inbox = call("GET", f"{NOTIFY}/api/notifications", w_tok)
    check("replying on own post sends the author no extra notice", len([n for n in w_inbox["items"] if n["type"] == "NEW_COMMENT"]) == 1)

    print("\n== Notifications: preferences and read-all ==")
    s, pref = call("GET", f"{NOTIFY}/api/notifications/preferences", w_tok)
    check("default preferences are all true", s == 200 and all(pref.values()))
    s, pref = call("PUT", f"{NOTIFY}/api/notifications/preferences", w_tok, {"email_enabled": False, "notify_new_comments": False, "notify_replies": True})
    check("update preferences", s == 200 and pref["notify_new_comments"] is False)
    s, c2 = call("POST", f"{COMMENT}/api/comments", r_tok, {"post_id": post["id"], "body": "Second comment"})
    wait_for(lambda: call("GET", f"{COMMENT}/api/comments/{c2['id']}", r_tok)[1]["status"] == "VISIBLE")
    time.sleep(2)
    s, w_inbox = call("GET", f"{NOTIFY}/api/notifications", w_tok)
    check("disabled comment notifications are not created", len([n for n in w_inbox["items"] if n["type"] == "NEW_COMMENT"]) == 1)
    s, _ = call("POST", f"{NOTIFY}/api/notifications/read-all", w_tok)
    check("read-all -> 204", s == 204)
    s, cnt = call("GET", f"{NOTIFY}/api/notifications/unread-count", w_tok)
    check("nothing unread after read-all", cnt["unread"] == 0)

    print("\n== Cleanup and deleting users ==")
    s, _ = call("DELETE", f"{NOTIFY}/api/notifications/subscriptions/{sub_a['id']}", w_tok)
    check("cannot delete someone else's subscription -> 404", s == 404, f"(got {s})")
    s, _ = call("DELETE", f"{NOTIFY}/api/notifications/subscriptions/{sub_a['id']}", r_tok)
    check("delete own subscription -> 204", s == 204, f"(got {s})")
    s, _ = call("DELETE", f"{AUTH}/api/auth/users/{u2['id']}", admin)
    check("admin deletes a user -> 204", s == 204, f"(got {s})")
    s, _ = call("POST", f"{AUTH}/api/auth/login", None, {"username": reader, "password": pw})
    check("deleted user cannot log in -> 401", s == 401, f"(got {s})")

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
