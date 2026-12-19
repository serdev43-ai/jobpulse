"""dbt models, seeds and tests as Dagster assets (dagster-dbt, manifest-based).

dbt sources map onto the Python assets that write them, so lineage runs
raw_<source>_jobs → core_vacancies → vacancy_extractions → stg → int → marts.
dbt tests become asset checks. Marts are unpartitioned (rebuilt in ~1 s, ADR 0005) and update
eagerly whenever an upstream partition changes.
"""

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import dagster as dg
from dagster_dbt import (
    DagsterDbtTranslator,
    DagsterDbtTranslatorSettings,
    DbtCliResource,
    DbtProject,
    dbt_assets,
)

DBT_DIR = Path(__file__).resolve().parents[3] / "dbt" / "jobpulse"
DBT_PROJECT = DbtProject(project_dir=DBT_DIR, profiles_dir=DBT_DIR)
# `dagster dev` re-parses the project on start; images and CI run `dbt parse` beforehand.
DBT_PROJECT.prepare_if_dev()

SOURCE_ASSETS = {
    "vacancies": dg.AssetKey("core_vacancies"),
    "extractions": dg.AssetKey("vacancy_extractions"),
    "extraction_skills": dg.AssetKey("core_extraction_skills"),
    "skill_unmapped": dg.AssetKey("core_skill_unmapped"),
    "llm_calls": dg.AssetKey("core_llm_calls"),
}


# eager() waits until no upstream partition is missing. Marts read every partition but must
# not wait for days the feeds no longer list (they will never be materialized), so the
# "missing deps" clause is dropped for these unpartitioned models.
MART_CONDITION = (
    dg.AutomationCondition.eager()
    .without(~dg.AutomationCondition.any_deps_missing())
    .with_label("eager_ignoring_missing_partitions")
)


class JobpulseDbtTranslator(DagsterDbtTranslator):
    def get_asset_key(self, dbt_resource_props: Mapping[str, Any]) -> dg.AssetKey:
        if dbt_resource_props["resource_type"] == "source":
            return SOURCE_ASSETS.get(
                dbt_resource_props["name"], super().get_asset_key(dbt_resource_props)
            )
        return dg.AssetKey(dbt_resource_props["name"])

    def get_group_name(self, dbt_resource_props: Mapping[str, Any]) -> str | None:
        return "marts"

    def get_automation_condition(
        self, dbt_resource_props: Mapping[str, Any]
    ) -> dg.AutomationCondition[Any] | None:
        return MART_CONDITION


@dbt_assets(
    manifest=DBT_PROJECT.manifest_path,
    project=DBT_PROJECT,
    dagster_dbt_translator=JobpulseDbtTranslator(
        settings=DagsterDbtTranslatorSettings(enable_asset_checks=True)
    ),
    name="jobpulse_dbt",
)
def jobpulse_dbt_assets(context: dg.AssetExecutionContext, dbt: DbtCliResource) -> Iterator[Any]:
    yield from dbt.cli(["build"], context=context).stream()
