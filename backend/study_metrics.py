"""Read aggregate experiment data from PostgreSQL for the internal scrape."""

from itertools import product

import psycopg
from prometheus_client import CollectorRegistry, Gauge, generate_latest

from .expert import RUBRICS


DATASETS = ("true", "false")
REVIEW_STATES = ("pending_review", "published", "rejected", "withdrawn")
OUTCOMES = ("completed", "abstained", "data_problem")


def emit(registry, name, description, labels, rows, zeroes=()):
    gauge = Gauge(f"ccrqs_{name}", description, labels, registry=registry)
    values = {tuple(keys): 0 for keys in zeroes}
    for *keys, value in rows:
        if value is not None:
            values[tuple(keys)] = value
    for keys, value in values.items():
        gauge.labels(*keys).set(value)


def review_metrics(db, registry):
    rows = db.execute("""
        SELECT x.payload->>'synthetic', r.status, count(*),
               extract(epoch FROM (now() - min(r.imported_at))),
               count(*) FILTER (WHERE jsonb_typeof(r.payload->'structured_response') = 'object')
        FROM model_reviews r JOIN experiment_runs x
          ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
        GROUP BY 1, 2
    """).fetchall()
    emit(registry, "reviews_in_status", "Imported reviews by current publication status.",
         ("synthetic", "status"), ((synthetic, status, count) for synthetic, status, count, _, _ in rows),
         product(DATASETS, REVIEW_STATES))
    emit(registry, "pending_review_oldest_age_seconds", "Age of the oldest pending review.",
         ("synthetic",), ((synthetic, age) for synthetic, status, _, age, _ in rows if status == "pending_review"))
    emit(registry, "schema_valid_reviews", "Imported reviews with a validated structured response.",
         ("synthetic",), ((synthetic, sum(valid for flag, _, _, _, valid in rows if flag == synthetic))
                           for synthetic in DATASETS))


def evaluation_flow(db, registry):
    rows = db.execute("""
        WITH recent AS (
            SELECT x.payload->>'synthetic' AS synthetic, e.payload->>'status' AS outcome,
                   e.submitted_at, extract(epoch FROM (e.submitted_at - e.assigned_at)) AS seconds
            FROM expert_evaluations e JOIN model_reviews r USING (review_id)
            JOIN experiment_runs x ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
            WHERE e.submitted_at >= now() - interval '7 days'
        )
        SELECT synthetic, outcome, count(*) FILTER (WHERE submitted_at >= now() - interval '24 hours'),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds),
               percentile_cont(0.95) WITHIN GROUP (ORDER BY seconds)
        FROM recent GROUP BY synthetic, outcome
    """).fetchall()
    emit(registry, "evaluations_last_24h", "Submissions during the last 24 hours by outcome.",
         ("synthetic", "outcome"), ((synthetic, outcome, count) for synthetic, outcome, count, _, _ in rows),
         product(DATASETS, OUTCOMES))
    durations = ((synthetic, quantile, duration) for synthetic, outcome, _, median, p95 in rows
                 if outcome == "completed" for quantile, duration in (("0.5", median), ("0.95", p95)))
    emit(registry, "evaluation_turnaround_seconds", "Assignment-to-submission time, completed evaluations over 7 days.",
         ("synthetic", "quantile"), durations)


def evaluation_quality(db, registry):
    completed_scores = """
        SELECT e.review_id, e.rubric_version, x.payload->>'synthetic' AS synthetic,
               (e.payload->>'score')::integer AS score, r.status AS publication_status
        FROM expert_evaluations e JOIN model_reviews r USING (review_id)
        JOIN experiment_runs x ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
        WHERE e.submitted_at IS NOT NULL AND e.payload->>'status' = 'completed'
          AND e.payload->>'score' IN ('0', '1', '2', '3', '4')
    """
    scores = db.execute("WITH scores AS (" + completed_scores + """)
        SELECT synthetic, rubric_version, score, count(*)
        FROM scores GROUP BY 1, 2, 3
    """).fetchall()
    emit(registry, "h_scores", "Completed H evaluations by score and rubric version.",
         ("synthetic", "rubric_version", "score"), scores, product(DATASETS, RUBRICS, range(5)))
    groups = db.execute("WITH scores AS (" + completed_scores + """), groups AS (
        SELECT review_id, rubric_version, synthetic, publication_status, max(score) - min(score) AS spread
        FROM scores GROUP BY 1, 2, 3, 4 HAVING count(*) >= 3
    )
        SELECT synthetic, rubric_version, count(*),
               count(*) FILTER (WHERE spread >= 2),
               count(DISTINCT review_id) FILTER (WHERE publication_status = 'published')
        FROM groups GROUP BY GROUPING SETS ((synthetic, rubric_version), (synthetic))
    """).fetchall()
    emit(registry, "published_reviews_with_three_evaluations", "Published reviews with at least three H evaluations under one rubric.",
         ("synthetic",), ((synthetic, published) for synthetic, rubric, _, _, published in groups if rubric is None),
         product(DATASETS))
    emit(registry, "h_review_groups", "Review and rubric groups with at least three H scores, by spread.",
         ("synthetic", "rubric_version", "spread"),
         ((synthetic, rubric, label, count) for synthetic, rubric, total, large, _ in groups if rubric is not None
          for label, count in (("less_than_two", total - large), ("at_least_two", large))),
         product(DATASETS, RUBRICS, ("less_than_two", "at_least_two")))


def patch_quality(db, registry):
    rows = db.execute("""
        WITH checks AS (
            SELECT x.payload->>'synthetic' AS synthetic,
                   item->>'A' AS applicable, item->>'T' AS tests_passed,
                   CASE WHEN jsonb_typeof(item->'R') = 'number' THEN (item->>'R')::numeric END AS retention
            FROM model_reviews r JOIN experiment_runs x
              ON (x.producer_id, x.external_id) = (r.producer_id, r.run_external_id)
            CROSS JOIN LATERAL jsonb_array_elements(r.payload->'automatic_checks') AS checks(item)
            WHERE jsonb_typeof(r.payload->'structured_response'->'issues'->(
                CASE WHEN item->>'issue_index' IN ('0','1','2','3','4','5','6','7','8','9')
                THEN (item->>'issue_index')::integer END
            )->'proposed_patch') = 'string'
        )
        SELECT synthetic,
               count(*) FILTER (WHERE applicable IN ('0','1')),
               count(*) FILTER (WHERE applicable = '1'),
               count(*) FILTER (WHERE applicable = '1' AND tests_passed IN ('0','1')),
               count(*) FILTER (WHERE applicable = '1' AND tests_passed = '1'),
               avg(retention) FILTER (WHERE applicable = '1' AND retention BETWEEN 0 AND 1)
        FROM checks GROUP BY synthetic
    """).fetchall()
    emit(registry, "patch_checks", "Measured proposed-patch checks by stage and result.",
         ("synthetic", "stage", "result"),
         ((synthetic, stage, result, count) for synthetic, a, a_pass, t, t_pass, _ in rows
          for stage, result, count in (("A", "measured", a), ("A", "passed", a_pass),
                                      ("T", "measured", t), ("T", "passed", t_pass))),
         product(DATASETS, ("A", "T"), ("measured", "passed")))
    emit(registry, "patch_regression_retention_ratio", "Mean R for applicable proposed patches with a measured R.",
         ("synthetic",), ((synthetic, retention) for synthetic, _, _, _, _, retention in rows))


def study_metrics(database_url):
    registry = CollectorRegistry()
    try:
        with psycopg.connect(database_url, connect_timeout=2) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            db.execute("SET LOCAL statement_timeout = '1000ms'")
            review_metrics(db, registry)
            evaluation_flow(db, registry)
            evaluation_quality(db, registry)
            patch_quality(db, registry)
    except psycopg.Error:
        registry = CollectorRegistry()
        success = 0
    else:
        success = 1
    Gauge("ccrqs_study_metrics_up", "Whether the study snapshot was successfully collected.", registry=registry).set(success)
    return generate_latest(registry)
