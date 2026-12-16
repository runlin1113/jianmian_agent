"""Bounded, content-free telemetry and operator endpoints."""
from __future__ import annotations

import secrets
import threading
import time
from collections import Counter

from fastapi import Request
from fastapi.responses import JSONResponse


class RuntimeMetrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.started = time.time()
        self.requests = Counter()
        self.duration_ms = 0.0

    def observe(self, status, elapsed):
        with self.lock:
            self.requests[status // 100] += 1
            self.duration_ms += elapsed * 1000

    def snapshot(self):
        with self.lock:
            count = sum(self.requests.values())
            return {"requests": count, "serverErrors": self.requests[5],
                    "clientErrors": self.requests[4],
                    "meanDurationMs": round(self.duration_ms / max(1, count), 2),
                    "uptimeSeconds": int(time.time() - self.started)}


class MetricsMiddleware:
    def __init__(self, app, metrics):
        self.app, self.metrics = app, metrics

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start, status = time.monotonic(), 500
        async def tracked(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
        try:
            await self.app(scope, receive, tracked)
        finally:
            self.metrics.observe(status, time.monotonic() - start)


class DrainMiddleware:
    """Reject state-changing API calls once graceful shutdown begins."""
    def __init__(self, app, state):
        self.app, self.state = app, state

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and self.state.draining
                and scope.get("path", "").startswith("/api/")
                and scope.get("method") not in {"GET", "HEAD", "OPTIONS"}):
            body = '{"code":"server_draining","message":"服务正在关闭，请稍后重试"}'.encode()
            await send({"type":"http.response.start","status":503,
                        "headers":[(b"content-type",b"application/json"),(b"content-length",str(len(body)).encode())]})
            await send({"type":"http.response.body","body":body})
            return
        await self.app(scope, receive, send)


def install_operations(app, services, settings):
    metrics = RuntimeMetrics()
    app.add_middleware(MetricsMiddleware, metrics=metrics)
    app.state.draining = False
    app.add_middleware(DrainMiddleware, state=app.state)

    @app.get("/healthz", include_in_schema=False)
    async def live():
        return {"status": "alive"}

    @app.get("/readyz", include_in_schema=False)
    async def ready():
        try:
            stats = services.container.store.stats()
            services.container.budget.used("__global__")
            ok = not app.state.draining and stats["active"] < settings.max_runs
        except Exception:
            stats, ok = {"active": 0, "total": 0}, False
        return JSONResponse({"ready": ok}, status_code=200 if ok else 503)

    @app.get("/ops/metrics", include_in_schema=False)
    async def report(request: Request):
        presented = request.headers.get("authorization", "")
        if not settings.metrics_token or not secrets.compare_digest(presented, f"Bearer {settings.metrics_token}"):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        used = services.container.budget.used("__global__")
        stats = services.container.store.stats()
        alerts = []
        if used >= settings.global_daily_tokens * 0.8:
            alerts.append("budget_near_limit")
        if stats["active"] >= settings.max_runs * 0.8:
            alerts.append("run_capacity_near_limit")
        return {**metrics.snapshot(), "runs": stats, "globalTokens": used,
                "modelCallsActive": services.container.model_gate.active, "alerts": alerts}
