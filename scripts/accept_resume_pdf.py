"""Privacy-safe acceptance check for a supplied resume PDF.

Reports parser outcome and candidate counts only; never prints extracted text or PII.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from jianmian.api.app import create_app  # noqa: E402
from jianmian.application.container import build_container  # noqa: E402
from jianmian.application.services import Services  # noqa: E402
from jianmian.config import Settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    if not args.pdf.is_file() or args.pdf.suffix.lower() != ".pdf":
        parser.error("provide an existing PDF file")
    with tempfile.TemporaryDirectory(prefix="jianmian-pdf-acceptance-") as temp:
        settings = Settings(
            env="test", debug=True, model_provider="mock", session_secret="acceptance-secret-" + "x" * 32,
            job_db_path=str(Path(temp) / "jobs.sqlite3"), daily_token_budget=100_000,
            global_daily_tokens=100_000, rate_limit_per_minute=1000, rate_limit_burst=1000,
        )
        services = Services.build(build_container(settings))
        try:
            with TestClient(create_app(services=services, settings=settings)) as client:
                config = client.get("/api/config").json()
                response = client.post(
                    "/api/imports",
                    files={"file": (args.pdf.name, args.pdf.read_bytes(), "application/pdf")},
                    headers={"x-jm-csrf": config["csrfToken"]},
                )
                if response.status_code == 200:
                    draft = response.json()
                    print({"status": "parsed", "engine": draft["meta"]["engine"],
                           "pages": draft["meta"]["pageCount"], "candidates": len(draft["candidates"])})
                    return 0
                error = response.json().get("error", {})
                print({"status": response.status_code, "code": error.get("code"),
                       "manual_text_fallback": "粘贴" in error.get("message", "")})
                return 0 if response.status_code == 422 and error.get("code") == "parse_failed" else 1
        finally:
            services.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
