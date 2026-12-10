"""Pair the historical model artifact with the finish-position study on identical tickets."""
import argparse
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
from zipfile import ZipFile

import numpy as np
import pandas as pd

from research_finish_position import ROOT, history_fields, probabilities, record, summarize

ARTIFACT_SHA = "cce7b6540b5cf3818c716070a3136c4d09c71ff0cc3f8a70ab6c1459066b8add"


def verified_pilots(root, replay_ids):
    from jra_wide_pilot import CAPTURE_NAME, RESEARCH_FOLDER, SETTLED_NAME, settle, validate_capture
    reports = root / "reports"
    paths = list(reports.glob("*/" + CAPTURE_NAME))
    paths.extend(reports.glob("*/" + RESEARCH_FOLDER + "/*/" + CAPTURE_NAME))
    records = []
    for path in paths:
        date8 = path.relative_to(reports).parts[0]
        day = datetime.strptime(date8, "%Y%m%d").date().isoformat()
        saved = validate_capture(json.loads(path.read_text()), day)
        records.append((saved["recordedAtJST"], path, day, date8, saved))
    pilots, first = [], {}
    for _, path, day, date8, saved in sorted(records):
        race_id = None if path.parent == reports / date8 else path.parent.name
        outcome = settle(root, date8, datetime.now(timezone.utc), race_id=race_id)
        published = path.with_name(SETTLED_NAME)
        if published.is_file() and json.loads(published.read_text()) != outcome:
            raise ValueError("published pilot settlement differs from independently recomputed tickets")
        rid = saved["prediction"]["raceID"]
        source = str(path.relative_to(root))
        previous = first.setdefault((day, rid), source)
        pilots.append(dict(day=day, raceID=rid, inReplay80=int(rid) in replay_ids,
                           source=source, duplicateOf=previous if previous != source else None,
                           quoteStatus=saved["quoteStatus"], quoteAgeSeconds=saved["quoteAgeSeconds"],
                           settlement=outcome))
    return pilots


def compare(root, archive, output):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARTIFACT_SHA:
        raise ValueError("expected original run 48107663885, artifact 16189842248")
    config = json.loads((output/"position_results.json").read_text())
    hist = root/"production/production_history.parquet"
    with ZipFile(archive) as z:
        metadata = json.loads(z.read("longshot_wide_coherent/research.json"))
        if config["historySha256"] != metadata["provenance"]["sourceHistorySha256"]:
            raise ValueError("history version mismatch")
        table = pd.read_csv(z.open("longshot_wide_coherent/pair_probabilities_2026.csv"), dtype={"raceID": str})
        tickets = pd.read_csv(z.open("longshot_wide_portfolio_t10/tickets_t10.csv"))
        price_report = json.loads(z.read("longshot_wide_portfolio_t10/research.json"))
    if table.duplicated(["raceID", "a", "b"]).any() or not table.a.lt(table.b).all():
        raise ValueError("duplicate or unordered pair")
    rows, _, _ = history_fields(hist, filters=[("日付", ">=", pd.Timestamp("2026-01-01"))])
    indexed = {rid: (day, numbers, odds, ranks) for rid, day, numbers, odds, ranks, _ in rows}
    scores, bins = [], {}
    keep = ["market", "temperature", "v2Joint", "v7Joint", "coherentV2", "coherentV7"]
    for rid, g in table.groupby("raceID"):
        if rid not in indexed:
            continue
        day, numbers, odds, ranks = indexed[rid]
        if not g.date.eq(day).all():
            raise ValueError("race date mismatch")
        ix = pd.Index(numbers)
        a, b = ix.get_indexer(g.a), ix.get_indexer(g.b)
        if min(a.min(), b.min()) < 0:
            raise ValueError("runner missing")
        y = ((ranks[a] <= 3) & (ranks[b] <= 3)).astype(float)
        if not np.array_equal(y, g.hit.to_numpy()):
            raise ValueError("official finish differs")
        preds = {model: g[model].to_numpy() for model in keep}
        for model, power in config["coefficients"].items():
            _, pair = probabilities(odds, power)
            preds[model] = pair[a, b]
        if not np.allclose(preds["marketPL"], preds["market"], atol=1e-8, rtol=0):
            raise ValueError("market price identity differs")
        cohorts = ["common", "Tokyo" if rid[4:6] == "05" else "outsideTokyo"]
        for model, prob in preds.items():
            for cohort in cohorts:
                record(scores, bins, cohort, day, rid, model, "longshotWide", prob, y)
    df = pd.DataFrame(scores, columns="cohort date rid model event brier ll n prob hits choice".split())
    if tickets.duplicated(["raceID", "model", "policy", "a", "b"]).any():
        raise ValueError("duplicate ticket")
    stats = []
    ref_ids = set(tickets.raceID)
    for (model, policy), g in tickets.groupby(["model", "policy"]):
        sizes = g.groupby("raceID").size()
        if set(sizes.index) != ref_ids or not sizes.eq(3).all() or g.payout.isna().any():
            raise ValueError("payout comparison requires three settled tickets on every paired race")
        if not (g.hit == g.payout.gt(0)).all():
            raise ValueError("payout / hit mismatch")
        gross, spent = int(g.payout.sum()), 100 * len(g)
        stats.append(dict(model=model, policy=policy, races=len(sizes), days=g.date.nunique(),
                          hitRaces=int(g.groupby("raceID").hit.any().sum()), returnYen=gross,
                          stakeYen=spent, returnPct=100*gross/spent))
    summary = dict(artifactID=16189842248, artifactSHA256=ARTIFACT_SHA,
                   artifactRaces=table.raceID.nunique(), artifactPairs=len(table),
                   commonRaces=df.rid.nunique(), excludedFromArtifact=table.raceID.nunique()-df.rid.nunique(),
                   metrics=summarize(df, "market"), t10Tickets=stats, standaloneArchiveWide=price_report["officialWide"],
                   prospectiveOfficialPilots=verified_pilots(root, ref_ids))
    (output/"paired_wide_results.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    compare(args.root, args.archive, args.output)
