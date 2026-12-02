"""KBase performance smoke — 30-second load against the FastAPI control plane.

Goal: catch obvious regressions in hot-path latency. NOT a soak / capacity test.

Tasks weighted by realistic call ratios:
  - GET /health        — should be sub-millisecond, our liveness baseline
  - POST /auth/login   — exercises bcrypt + JWT signing (highest cost)
  - GET /users/me      — exercises JWT verification
"""
from __future__ import annotations

import random
import uuid

from locust import HttpUser, between, task


class AnonymousUser(HttpUser):
    """Anonymous traffic: hits public health + auth endpoints."""

    wait_time = between(0.1, 0.5)

    @task(5)
    def health(self):
        self.client.get("/health", name="GET /health")

    @task(1)
    def register_then_login(self):
        email = f"perf_{uuid.uuid4().hex[:8]}@test.com"
        password = "Password123!"
        self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Perf User"},
            name="POST /auth/register",
        )
        self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            name="POST /auth/login",
        )


class AuthenticatedUser(HttpUser):
    """A user that registers once on start, then exercises authenticated paths."""

    wait_time = between(0.1, 0.5)
    weight = 2  # more authenticated traffic than anonymous

    def on_start(self):
        email = f"perf_auth_{uuid.uuid4().hex[:8]}@test.com"
        password = "Password123!"
        self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Perf Auth"},
            name="POST /auth/register",
        )
        r = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            name="POST /auth/login",
        )
        token = r.json().get("access_token") if r.ok else None
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    @task(10)
    def get_me(self):
        self.client.get("/api/v1/users/me", headers=self.headers, name="GET /users/me")

    @task(3)
    def list_orgs(self):
        self.client.get("/api/v1/orgs", headers=self.headers, name="GET /orgs")
