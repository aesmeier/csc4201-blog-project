#!/usr/bin/env python3
"""Mint a test JWT for AUTH_MODE=dev (HS256).

  python tools/make_token.py --role poster --username alice
  export TOKEN=$(python tools/make_token.py --role commenter --username bob)
  curl -H "Authorization: Bearer $TOKEN" http://<IP>/api/comments/mine

The secret must match DEV_JWT_SECRET on the services (see README).
"""
import argparse
import os
import time
import uuid

import jwt


def make_token(role="commenter", username="tester", sub=None, secret=None, hours=8) -> str:
    secret = secret or os.getenv("DEV_JWT_SECRET", "dev-secret-change-me")
    now = int(time.time())
    # Stable id per username so the same name always maps to the same user
    sub = sub or str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{username}.blog.test"))
    claims = {"sub": sub, "username": username, "role": role, "iat": now, "exp": now + hours * 3600}
    return jwt.encode(claims, secret, algorithm="HS256")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--role", default="commenter", choices=["commenter", "poster", "admin"])
    ap.add_argument("--username", default="tester")
    ap.add_argument("--sub", default=None)
    ap.add_argument("--secret", default=None)
    ap.add_argument("--hours", type=int, default=8)
    a = ap.parse_args()
    print(make_token(a.role, a.username, a.sub, a.secret, a.hours))
