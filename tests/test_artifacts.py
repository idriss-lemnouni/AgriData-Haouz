"""Offline checks of the published artifacts: they run without Docker, Kafka or Spark."""
import csv
import gzip
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_config_points_to_existing_zone():
    cfg = load("config.json")
    assert cfg["epsg"] == 32629
    assert cfg["pas_grille_m"] == 500
    assert (ROOT / cfg["zone_polygone"]).is_file()


def test_parcel_reference_has_100_unique_numbered_parcels():
    parcels = load("application/static/data/parcelles_z6.geojson")["features"]
    nums = [f["properties"]["num_parcelle"] for f in parcels]
    assert len(nums) == 100
    assert nums == [f"Z6-{i:04d}" for i in range(1, 101)]
    assert all(f["properties"]["dans_province"] for f in parcels)


def test_selected_kriging_variant_is_rank_one_and_admissible():
    rows = list(csv.DictReader((ROOT / "data/processed/model_comparison.csv").open(encoding="utf-8")))
    assert len(rows) == 12
    best = [r for r in rows if r["rang"] == "1"]
    assert len(best) == 1 and best[0]["admissible"] == "True"
    selected = load("data/metadata/modeles.json")["selected"]
    assert (selected["name"], selected["method"]) == (best[0]["Model"], best[0]["method"])
    admissible = [r for r in rows if r["admissible"] == "True"]
    assert float(best[0]["RMSE_blocks"]) == min(float(r["RMSE_blocks"]) for r in admissible)
    for r in admissible:
        assert 0.7 <= float(r["RMS_standardized_error"]) <= 1.3
        assert 0.7 <= float(r["RMS_standardized_error_blocks"]) <= 1.3


def test_http_acceptance_record_is_complete():
    v = load("data/gold/verification_routes.json")
    assert v["routes_couvertes"] == v["routes_flask"] == 29
    assert v["reussis"] == v["controles"] == 102
    assert v["erreurs_500"] == 0


def test_broker_failure_lost_nothing():
    r = load("data/gold/demo_panne.json")["resume"]
    assert r["messages_acquittes"] == 180000
    assert r["manquants"] == r["doublons"] == r["inversions_ordre_par_cle"] == r["echecs_envoi"] == 0


def test_quality_checks_match_injected_defects():
    q = load("data/gold/qualite.json")
    assert q["rejets_schema"] == 0
    for kind in ("doublon", "retard", "retard_long", "hors_plage", "pic", "panne"):
        assert q[kind]["precision"] == 1.0
        assert q[kind]["rappel"] >= 0.9998


def test_bronze_extracts_are_readable_gzip():
    files = sorted((ROOT / "data/bronze/ndvi").glob("s2_*.csv.gz"))
    assert len(files) == 95
    with gzip.open(files[0], "rt", encoding="utf-8") as f:
        header = f.readline()
    assert "," in header


def test_readme_numbers_match_gold_files():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    m = load("data/gold/demo_mesures.json")
    assert f"{m['m1_debit']['production_msg_s']:,}" in text
    assert f"{m['m1_debit']['consommation_msg_s']:,}" in text
    assert re.search(r"5,448 variogram models", text)
    assert m["volumes"]["timescale_lignes"]["variogrammes"] == 5448
    assert f"{m['volumes']['enregistrements_ingeres']:,}" in text


def test_no_secrets_committed():
    pattern = re.compile(r"(gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{32,})")
    for path in list(ROOT.glob("**/*.py")) + list(ROOT.glob("**/*.yml")) + list(ROOT.glob("**/*.json")):
        if ".venv" in path.parts or "data" in path.parts:
            continue
        assert not pattern.search(path.read_text(encoding="utf-8", errors="ignore")), path
