"""Turn real sample responses into small, PII-free, redistribution-safe test fixtures.

    uv run python scripts/make_source_fixtures.py <dir-with-raw-samples>

Keeps 3 items per source, redacts PII and truncates descriptions to 300 characters (we never
commit full vacancy texts — see docs/sources.md).
"""

from __future__ import annotations

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from jobpulse.clean.pii import redact

MAX_DESC = 300
OUT = Path("tests/fixtures/sources")


def _short(text: str | None) -> str:
    return redact(text or "")[:MAX_DESC]


def rss(src: Path, dst: Path, n: int = 3, pick: str | None = None) -> None:
    tree = ET.parse(src)  # noqa: S314 - local file we downloaded ourselves
    channel = tree.getroot().find("channel")
    assert channel is not None
    items = channel.findall("item")
    if pick:
        items = [i for i in items if re.search(pick, i.findtext("title") or "", re.I)] + items
    keep = items[:n]
    for it in channel.findall("item"):
        channel.remove(it)
    for it in keep:
        desc = it.find("description")
        if desc is not None:
            desc.text = _short(desc.text)
        channel.append(it)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dst, encoding="utf-8", xml_declaration=True)


def trim_job(job: dict[str, object], desc_keys: tuple[str, ...]) -> dict[str, object]:
    out = dict(job)
    for k in desc_keys:
        if isinstance(out.get(k), str):
            out[k] = _short(str(out[k]))
    for k in ("company_logo", "logo", "companyLogo"):
        out.pop(k, None)
    return out


def main(raw_dir: str) -> None:
    raw = Path(raw_dir)
    rss(raw / "dou_de.xml", OUT / "dou/feed_data_engineer.xml")
    rss(raw / "djinni.xml", OUT / "djinni/feed_data_engineer.xml", pick=r"data engineer")

    him = json.loads((raw / "him_search.json").read_text())
    him["jobs"] = [trim_job(j, ("description", "excerpt")) for j in him["jobs"][:3]]
    (OUT / "himalayas/search_page1.json").write_text(json.dumps(him, ensure_ascii=False, indent=1))

    arb = json.loads((raw / "arbeitnow.json").read_text())
    remote = [j for j in arb["data"] if j.get("remote")][:2] + [
        j for j in arb["data"] if not j.get("remote")
    ][:1]
    arb["data"] = [trim_job(j, ("description",)) for j in remote]
    arb["links"]["next"] = None
    (OUT / "arbeitnow/page1.json").write_text(json.dumps(arb, ensure_ascii=False, indent=1))

    ro = json.loads((raw / "remoteok.json").read_text())
    ro = [ro[0]] + [trim_job(j, ("description",)) for j in ro[1:4]]
    (OUT / "remoteok/api.json").write_text(json.dumps(ro, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
