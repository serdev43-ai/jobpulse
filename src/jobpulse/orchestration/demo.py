"""Demo snapshot as a Dagster asset: refreshed after the marts and the index, not on a schedule.

Writes frontend/public/demo/ (see jobpulse.serving.demo_export). Publishing the snapshot is a
separate, manual step (commit + the Pages workflow), so nothing leaves the laptop on its own.
"""

import dagster as dg

from jobpulse.config import get_settings
from jobpulse.embeddings.embedder import build_embedder
from jobpulse.orchestration.embeddings import EMBEDDINGS
from jobpulse.serving.demo_export import export_demo

DEMO_EXPORT = dg.AssetKey(["serving", "demo_export"])
MARTS = [
    dg.AssetKey(name)
    for name in (
        "mart_skill_demand_weekly",
        "mart_skill_cooccurrence",
        "mart_salary_bands",
        "mart_junior_share_weekly",
        "mart_ai_skill_trend",
    )
]


@dg.asset(
    key=DEMO_EXPORT,
    deps=[EMBEDDINGS, *MARTS],
    group_name="serving",
    kinds={"python", "json"},
    description="Static JSON snapshot for the GitHub Pages demo (frontend/public/demo).",
)
def demo_export(context: dg.AssetExecutionContext) -> dg.MaterializeResult[None]:
    s = get_settings()
    embedder = build_embedder(
        s.embed_provider, s.embed_model, s.embed_cache_dir, s.embed_batch_size
    )
    stats = export_demo(s, embedder)
    context.log.info(f"demo export: {stats}")
    return dg.MaterializeResult(
        metadata={"files": stats.files, "vacancies": stats.vacancies, "bytes": stats.bytes}
    )
