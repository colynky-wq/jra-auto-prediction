from __future__ import annotations

from pathlib import Path
import os

import lightgbm as lgb
import numpy as np
import pandas as pd
import requests

from horse_identity_runtime import assign_horse_keys
from jra_entry_source import JRAEntryAccessRestricted, JRAEntryUnavailable
from jra_win_odds_source import JRAAccessRestricted, fetch_jra_win_odds
from live_capture_policy import FORMAL_TIMING_MARKER
from jra_programme_schedule import require_current_entry
from win_odds_freshness import WinOddsFreshnessError, validate_win_odds_freshness
from win_odds_retry import WinOddsFetchError, retryable_win_odds_failure

import live_monitor_dry_run as base
from topk_runtime import predict_top2_top3


HERE = Path(__file__).resolve().parent
TOP2_MODEL_PATH = HERE / "lightgbm_top2_fixed_2025.txt"
TOP3_MODEL_PATH = HERE / "lightgbm_top3_fixed_2025.txt"
UNKNOWN_JOCKEY = "__UNKNOWN_JOCKEY__"
UNKNOWN_TRAINER = "__UNKNOWN_TRAINER__"
_INDEPENDENT_ATTEMPTED = set()
_JRA_FALLBACK_ATTEMPTED: set[tuple[str, str]] = set()
_JRA_FALLBACK_RESTRICTED: set[str] = set()
_JRA_ODDS_REQUEST_TIMEOUT = 8
_JRA_FALLBACK_MIN_SLACK_SECONDS = 20


def _read_fresh_win_odds(fetch, *, race=None, provider=None):
    requested = base.now_jst()
    received = None
    odds = payload = None
    status = "transport_or_validation_failed"
    try:
        odds, payload = fetch()
        received = base.now_jst()
        evidence = validate_win_odds_freshness(payload, received)
        if len(odds) < 2:
            raise WinOddsFetchError("insufficient live win odds")
        status = "freshness_verified"
        return odds, payload, evidence, requested, received
    except (WinOddsFreshnessError, WinOddsFetchError) as exc:
        status = str(exc)
        raise
    except Exception as exc:
        status = type(exc).__name__
        raise
    finally:
        if (race is not None and base.MODE == "live"
                and os.environ.get("KEIBAAI_CAPTURE_PRERACE", "").lower() in {"1", "true"}):
            try:
                from capture_integrity_runtime import best_effort, record_source_observation
                data = payload.get("data") if isinstance(payload, dict) else None
                source_timestamp = data.get("official_datetime") if isinstance(data, dict) else None
                best_effort(record_source_observation, HERE.parent, base.TARGET_DATE8, race,
                            requested, received or base.now_jst(), provider,
                            source_timestamp, None if odds is None else len(odds), status)
            except Exception as audit_error:
                print("CAPTURE_INTEGRITY_OBSERVATION_FAILED", type(audit_error).__name__)


def _try_jra_win_odds(race):
    date8, rid = base.TARGET_DATE8, race["race_id"]
    key = date8, rid
    if (base.MODE != "live"
            or race.get("_prediction_timing") != FORMAL_TIMING_MARKER
            or os.environ.get("KEIBAAI_ENABLE_JRA_WIN_ODDS_FALLBACK") != "1"
            or os.environ.get("KEIBAAI_ODDS_SOURCE", "netkeiba_api").strip() != "netkeiba_api"
            or key in _JRA_FALLBACK_ATTEMPTED or date8 in _JRA_FALLBACK_RESTRICTED):
        return None

    restriction = HERE.parent / "reports" / date8 / "JRAWinOddsFallbackAccessRestricted.json"
    if restriction.exists():
        return None

    post = base.race_post_datetime(date8, race["start_time"])

    def seconds_to_post():
        return (post - base.now_jst()).total_seconds()

    def can_start():
        return (base.WINDOW_LATE_MINUTES * 60 + _JRA_FALLBACK_MIN_SLACK_SECONDS
                <= seconds_to_post() <= base.WINDOW_EARLY_MINUTES * 60)

    if not can_start():
        return None

    def remember_restriction(exc):
        _JRA_FALLBACK_RESTRICTED.add(date8)
        print("JRA_WIN_ODDS_FALLBACK_ACCESS_RESTRICTED", rid, str(exc))
        if os.environ.get("KEIBAAI_PUBLISH_RACEDATA", "").lower() in {"1", "true"}:
            from prerace_snapshot_runtime import write_once_json
            try:
                restriction.parent.mkdir(parents=True, exist_ok=True)
                write_once_json(restriction, {
                    "raceDate": post.date().isoformat(),
                    "raceID": rid,
                    "atJST": base.now_jst().isoformat(),
                    "reason": str(exc),
                })
            except FileExistsError:
                pass
            except OSError as error:
                print("JRA_WIN_ODDS_FALLBACK_STATUS_NOT_SAVED", type(error).__name__)

    _JRA_FALLBACK_ATTEMPTED.add(key)
    try:
        entry_bundle = base.fetch_jra_entry_table(
            rid, date8, base.JST, observe_win_odds_navigation=True,
        )
    except JRAEntryAccessRestricted as exc:
        remember_restriction(exc)
        raise
    except JRAEntryUnavailable as exc:
        print("JRA_WIN_ODDS_FALLBACK_ENTRY_UNAVAILABLE", rid, str(exc))
        return None

    navigation = entry_bundle[0].attrs.get("jraWinOddsNavigation")
    if not navigation or not can_start():
        print("JRA_WIN_ODDS_FALLBACK_SKIPPED", rid,
              "navigation_unavailable" if not navigation else "capture_deadline")
        return None

    try:
        with requests.Session() as session:
            observation = _read_fresh_win_odds(lambda: fetch_jra_win_odds(
                rid, date8, session=session, clock=base.now_jst,
                navigation_cache={key: navigation}, request_timeout=_JRA_ODDS_REQUEST_TIMEOUT,
            ), race=race, provider="jra_official_web")
    except JRAAccessRestricted as exc:
        remember_restriction(exc)
        # Optional odds endpoint refusal remains scoped to that endpoint.
        # Its existing circuit breaker prevents another fallback request.
        return None
    except (WinOddsFetchError, WinOddsFreshnessError) as exc:
        print("JRA_WIN_ODDS_FALLBACK_UNAVAILABLE", rid, str(exc))
        return None

    if seconds_to_post() < base.WINDOW_LATE_MINUTES * 60:
        print("JRA_WIN_ODDS_FALLBACK_SKIPPED", rid, "received_after_capture_deadline")
        return None
    print("JRA_WIN_ODDS_FALLBACK_FRESH", rid, observation[2]["sourceUpdatedAtJST"])
    return observation, entry_bundle


def _select_live_win_odds(race):
    try:
        observation = _read_fresh_win_odds(
            lambda: base.fetch_win_odds(race["race_id"]), race=race,
            provider=os.environ.get("KEIBAAI_ODDS_SOURCE", "netkeiba_api").strip())
    except (WinOddsFreshnessError, WinOddsFetchError) as exc:
        # Transport/HTTP failures are distinct from stale origin timestamps.
        # Try the independent official source only through the existing
        # live-window, single-attempt and restriction guards. Never retry
        # netkeiba here or accept an unverified official observation.
        if (isinstance(exc, WinOddsFetchError)
                or str(exc) == "win_odds_source_stale_over_30m"):
            fallback = _try_jra_win_odds(race)
            if fallback is not None:
                return fallback
        raise
    return observation, None


def _match_history_name_or_current(
    current,
    candidates,
    *,
    role: str,
    horse_no: int,
):
    """Keep current JRA/NAR names even when production history has no match.

    JRA graded/special races can include locally trained horses and NAR jockeys.
    Their current names are legitimate even if the JRA history parquet has no
    rows for them.  The feature engine already shrinks zero-history categories
    to its prior, so dropping the entire race is both unnecessary and harmful.

    Some JRA entry layouts also leave the trainer field blank for local horses
    because the legacy parser only recognises Miho/Ritto affiliations.  Use a
    deterministic unknown category in that case; with zero historical rows it
    receives the same prior-only trainer features.
    """
    matched = base.match_history_name(current, candidates)
    if matched is not None:
        return matched

    raw = ""
    if current is not None and not pd.isna(current):
        raw = str(current).strip()
    if raw:
        print("LIVE_UNSEEN_HISTORY_NAME", role, horse_no, raw)
        return raw

    if role == "jockey":
        fallback = UNKNOWN_JOCKEY
    elif role == "trainer":
        fallback = UNKNOWN_TRAINER
    else:
        raise ValueError(f"unsupported name role: {role}")

    print("LIVE_MISSING_ENTRY_NAME", role, horse_no, fallback)
    return fallback


def predict_live_race_topk(
    race: dict,
    hist: pd.DataFrame,
    target_date: pd.Timestamp,
) -> pd.DataFrame:
    """Parallel read-only live prediction with Win + Top2 + Top3 probabilities."""
    # The provisional official programme is checked against the actual entry below.
    if race.get('_schedule_source') != 'jra_programme_provisional':
        race = base.fetch_meta(race)
    rid = race["race_id"]

    if race.get("surface") == "障" or "障害" in str(race.get("race_name", "")):
        raise RuntimeError("obstacle race is out of scope")
    if race.get("surface") not in {"芝", "ダ"} or not race.get("distance"):
        raise RuntimeError(f"course could not be resolved: {race}")

    try:
        observation, entry_bundle = _select_live_win_odds(race)
    except Exception as exc:
        # Explicit research opt-in, limited to the existing default provider.
        # A JRA odds access refusal must never trigger additional JRA requests.
        key = (base.TARGET_DATE8, rid)
        if (retryable_win_odds_failure(exc)
                and os.environ.get("KEIBAAI_ODDS_SOURCE", "netkeiba_api") == "netkeiba_api"
                and os.environ.get("KEIBAAI_CAPTURE_ODDS_INDEPENDENT_SHADOW") == "1"
                and os.environ.get("KEIBAAI_PUBLISH_RACEDATA", "").lower() in {"1", "true"}
                and base.MODE == "live" and key not in _INDEPENDENT_ATTEMPTED):
            _INDEPENDENT_ATTEMPTED.add(key)
            try:
                from no_current_odds_independent import record_best_effort
                status = record_best_effort(HERE.parent, race, hist, target_date)
                print("NO_CURRENT_ODDS_INDEPENDENT_STATUS", rid, status)
            except JRAEntryAccessRestricted:
                raise
            except Exception as research_error:
                print("NO_CURRENT_ODDS_INDEPENDENT_ERROR", rid, repr(research_error))
        raise

    return predict_observation(race, hist, target_date, observation, entry_bundle)


def predict_observation(race, hist, target_date, observation, entry_bundle):
    """Run the unchanged models on one supplied win observation."""
    rid = race["race_id"]
    odds, win_odds_payload, win_odds_freshness, odds_requested, odds_received = observation
    if entry_bundle is None:
        entry_bundle = base.fetch_jra_entry_table(rid, base.TARGET_DATE8, base.JST)
    entries, entry_time, entry_url = entry_bundle
    require_current_entry(race, base.TARGET_DATE8, entries.attrs.get('jraScheduleEvidence'))
    print("JRA official entry parsed:", len(entries), "fetched_at:", entry_time)
    print("JRA entry URL:", entry_url)
    research_entry_evidence = entries.attrs.get('allBetEntryEvidence')

    # JRA's official current entry table is authoritative for scratches.
    # Some odds feeds can temporarily retain a withdrawn horse (for example
    # with a sentinel price), which must not block the prediction for the
    # remaining active runners.
    official_active = set(entries["馬番"].astype(int))
    odds_numbers = set(odds["馬番"].astype(int))
    ignored_odds = sorted(odds_numbers - official_active)
    if ignored_odds:
        print("Ignoring odds for non-active JRA entrants:", ignored_odds)

    odds = odds.loc[odds["馬番"].astype(int).isin(official_active)].copy()
    odds = odds.sort_values("馬番").reset_index(drop=True)
    active = set(odds["馬番"].astype(int))
    entries = entries.loc[entries["馬番"].astype(int).isin(active)].copy()
    entries = entries.sort_values("馬番").reset_index(drop=True)

    if len(entries) != len(odds) or active != official_active:
        missing_odds = sorted(official_active - active)
        raise RuntimeError(
            f"active entry/odds mismatch: entries={len(official_active)} "
            f"odds={len(odds)} missing_odds={missing_odds}"
        )

    hist_jockeys = sorted(set(hist["騎手"].dropna().astype(str)))
    hist_trainers = sorted(set(hist["調教師"].dropna().astype(str)))
    entries["騎手"] = [
        _match_history_name_or_current(
            current,
            hist_jockeys,
            role="jockey",
            horse_no=int(horse_no),
        )
        for horse_no, current in zip(entries["馬番"], entries["騎手_JRA"])
    ]
    entries["調教師"] = [
        _match_history_name_or_current(
            current,
            hist_trainers,
            role="trainer",
            horse_no=int(horse_no),
        )
        for horse_no, current in zip(entries["馬番"], entries["調教師_JRA"])
    ]

    if entries["騎手"].isna().any() or entries["調教師"].isna().any():
        raise RuntimeError("internal jockey/trainer fallback failed")

    entries["馬キー"] = assign_horse_keys(entries, hist, target_date)

    current = entries.merge(odds, on="馬番", how="inner", validate="one_to_one")
    current["人気"] = current["単勝オッズ"].rank(ascending=True, method="min")

    cur = pd.DataFrame(index=np.arange(len(current)))
    cur["レースID"] = rid
    cur["日付"] = target_date
    for col in [
        "馬番", "馬名", "馬キー", "年齢", "斤量", "騎手", "調教師",
        "人気", "単勝オッズ", "馬体重", "増減",
    ]:
        cur[col] = current[col].to_numpy()

    cur["着順"] = np.nan
    cur["出典"] = "GitHubライブ監視Top2Top3ドライラン"
    cur["芝ダ"] = race["surface"]
    cur["距離"] = int(race["distance"])
    cur["クラス"] = race["class"]
    cur["障害"] = False
    cur["タイム秒"] = np.nan
    cur["上がり3F"] = np.nan
    cur["初角"] = np.nan
    cur["頭数"] = len(cur)

    work = pd.concat([hist, cur], ignore_index=True)
    work["日付"] = pd.to_datetime(work["日付"], errors="coerce")
    work = work.sort_values(["日付", "レースID", "馬番"]).reset_index(drop=True)

    before_n = len(work)
    work = base.add_rating(work)
    if len(work) != before_n:
        raise RuntimeError("add_rating changed row count")
    work = base.add_features(work)
    if len(work) != before_n:
        raise RuntimeError("add_features changed row count")

    pred = (
        work.loc[
            (work["日付"].dt.normalize() == target_date.normalize())
            & (work["レースID"].astype(str) == rid)
        ]
        .copy()
        .sort_values("馬番")
        .reset_index(drop=True)
    )

    if len(pred) != len(cur):
        raise RuntimeError("prediction row count mismatch")
    if pred[base.ALLF].isna().any().any():
        raise RuntimeError("37 features contain missing values")

    X = pred[base.ALLF].astype(np.float32)
    if not np.isfinite(X.to_numpy()).all():
        raise RuntimeError("37 features contain inf/-inf")

    # Existing fixed win model: same calculation as live_monitor_dry_run.py.
    win_model = lgb.Booster(model_file=str(base.MODEL_PATH))
    if list(win_model.feature_name()) != list(base.ALLF):
        raise RuntimeError("win model feature order mismatch")

    win_tree = win_model.predict(X, raw_score=True, validate_features=True)
    market_logit = pred["市場ロジット"].to_numpy(dtype=float)
    final_logit = market_logit + win_tree
    win_raw = 1.0 / (1.0 + np.exp(-np.clip(final_logit, -50, 50)))
    ai_win = win_raw / win_raw.sum()

    market_win = pred["市場確率"].to_numpy(dtype=float)
    ratio = ai_win / market_win
    ev = ai_win * pred["単勝オッズ"].to_numpy(dtype=float) * 100.0

    topk = predict_top2_top3(
        X,
        market_win,
        TOP2_MODEL_PATH,
        TOP3_MODEL_PATH,
    )

    out = pd.DataFrame(
        {
            "馬番": pred["馬番"].astype(int),
            "馬名": pred["馬名"].astype(str),
            "年齢": pred["年齢"].astype(int),
            "馬キー": pred["馬キー"].astype(str),
            "騎手": pred["騎手"].astype(str),
            "斤量": pred["斤量"].astype(float),
            "人気": pred["人気"].astype(float),
            "馬体重": pred["馬体重"].astype(float),
            "増減": pred["増減"].astype(float),
            "単勝オッズ": pred["単勝オッズ"].astype(float),
            "市場勝率(%)": market_win * 100.0,
            "AI勝率(%)": ai_win * 100.0,
            "市場2着内率(%)": topk["market_top2"] * 100.0,
            "AI2着内率(%)": topk["ai_top2"] * 100.0,
            "市場3着内率(%)": topk["market_top3"] * 100.0,
            "AI3着内率(%)": topk["ai_top3"] * 100.0,
            "AI÷市場": ratio,
            "期待払戻指数": ev,
        }
    )
    out["研究候補"] = (out["AI÷市場"] >= 1.20) & (out["期待払戻指数"] >= 100)
    out.attrs['allBetEntryEvidence'] = research_entry_evidence
    out.attrs['winOddsSource'] = {'payload':win_odds_payload,
        'requestStartedAtJST':odds_requested.isoformat(),
        'receivedAtJST':odds_received.isoformat(),
        'freshnessEvidence':win_odds_freshness}
    # Preserve the same pre-race, per-entrant feature matrix for the optional
    # no-current-odds research challenger. This never changes the formal output.
    no_market_fields = [name for name in base.ALLF if name != "市場ロジット"]
    out.attrs["noCurrentOddsFeatures"] = {
        "featureNames": no_market_fields,
        "horseNumbers": pred["馬番"].astype(int).tolist(),
        "rows": pred[no_market_fields].astype(float).to_numpy().tolist(),
    }
    out.attrs["longshotTop3Context"] = {
        "surface": race["surface"], "distance": int(race["distance"]), "class": race["class"],
    }

    p1 = ai_win
    p2 = topk["ai_top2"]
    p3 = topk["ai_top3"]
    violation = (p1 > p2 + 1e-10) | (p2 > p3 + 1e-10)
    out["確率整合性OK"] = ~violation

    print()
    print("-" * 140)
    print(
        rid,
        race["venue"],
        f"{race['race_no']}R",
        race["race_name"],
        f"{race['surface']}{race['distance']}m",
        race["class"],
    )
    print(
        out.to_string(
            index=False,
            formatters={
                "単勝オッズ": "{:.1f}".format,
                "市場勝率(%)": "{:.3f}".format,
                "AI勝率(%)": "{:.3f}".format,
                "市場2着内率(%)": "{:.3f}".format,
                "AI2着内率(%)": "{:.3f}".format,
                "市場3着内率(%)": "{:.3f}".format,
                "AI3着内率(%)": "{:.3f}".format,
                "AI÷市場": "{:.4f}".format,
                "期待払戻指数": "{:.3f}".format,
            },
        )
    )

    print(
        "probability sums:",
        f"win={ai_win.sum():.12f}",
        f"top2={p2.sum():.12f}",
        f"top3={p3.sum():.12f}",
    )
    print("P(win) <= P(top2) <= P(top3) violations:", int(violation.sum()), "/", len(out))
    if violation.any():
        print(
            out.loc[
                violation,
                ["馬番", "馬名", "AI勝率(%)", "AI2着内率(%)", "AI3着内率(%)"],
            ].to_string(index=False)
        )

    cand = out.loc[out["研究候補"], ["馬番", "馬名", "AI÷市場", "期待払戻指数"]]
    print("research candidates:", cand.to_dict("records"))
    print("RaceData.json modified: NO")
    print("prediction files modified: NO")
    print("existing win model modified: NO")
    print("-" * 140)
    return out


def main() -> None:
    for path in (base.HISTORY_PATH, base.MODEL_PATH, TOP2_MODEL_PATH, TOP3_MODEL_PATH):
        if not path.exists():
            base.fail(f"Missing required file: {path}")

    print("Top2/Top3 parallel runtime enabled: READ ONLY")
    print("Existing live_monitor_dry_run.py remains unchanged.")
    base.predict_live_race = predict_live_race_topk
    base.main()


if __name__ == "__main__":
    main()
