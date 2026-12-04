-- Augur ledger, schema 10: the numeric anchor's live row (M24).
--
-- A shadow tick may write one more reference row on a numeric or discrete
-- question Augur forecast: ``anchor``, the CDF built from the series the
-- question resolves on, as of the question's open, with no model call
-- (PLAN.md, ``m24-registration`` item 5). It is never posted, never read by
-- Augur, ``stat`` or ``blend``, and never the floor's candidate. SQLite cannot
-- change a CHECK in place, so ``reference_forecasts`` is rebuilt with every
-- row copied unchanged; its append-only triggers are recreated when the
-- ledger opens.

DROP TRIGGER IF EXISTS reference_forecasts_no_update;
DROP TRIGGER IF EXISTS reference_forecasts_no_delete;

CREATE TABLE reference_forecasts_v10 (
    reference_id  TEXT PRIMARY KEY,
    question_id   INTEGER NOT NULL,
    post_id       INTEGER NOT NULL,
    question_type TEXT NOT NULL,
    forecaster    TEXT NOT NULL
        CHECK (forecaster IN (
            'community', 'template', 'market', 'stat', 'blend', 'reader', 'reader-base',
            'anchor'
        )),
    detail        TEXT NOT NULL,
    probability   REAL CHECK (probability IS NULL OR (probability >= 0 AND probability <= 1)),
    values_json   TEXT NOT NULL,
    as_of         TEXT NOT NULL,
    source        TEXT NOT NULL,
    recorded_at   TEXT NOT NULL
);

INSERT INTO reference_forecasts_v10 SELECT * FROM reference_forecasts;

DROP TABLE reference_forecasts;

ALTER TABLE reference_forecasts_v10 RENAME TO reference_forecasts;
