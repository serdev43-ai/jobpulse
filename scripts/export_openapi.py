"""Write the API's OpenAPI schema to openapi.json (committed; a test keeps it current).

    uv run python scripts/export_openapi.py            # or `make openapi`

The frontend generates its typed client from this file, so a change to the API shows up as a
diff here and a type error in the UI, not as a runtime surprise.
"""

from __future__ import annotations

import json
from pathlib import Path

from jobpulse.api.app import create_app
from jobpulse.config import Settings

OUT = Path(__file__).resolve().parents[1] / "openapi.json"


def schema() -> str:
    app = create_app(Settings(_env_file=None))  # type: ignore[call-arg]
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"


if __name__ == "__main__":
    OUT.write_text(schema(), encoding="utf-8")
    print(f"wrote {OUT}")
