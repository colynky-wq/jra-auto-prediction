"""Official current-entry row classification; no network and no odds inference."""
from collections import Counter
import re
import operator
import unicodedata

# Short forms must be standalone labels, never substrings of horse names or
# comments. Only CURRENT cells are passed here; history cells are out of scope.
_LABEL = re.compile(r"(?:^|[\s（(【\[])(出走取り消し|出走取消し|出走取消|競走除外|発走除外|取消し|取消|除外)(?=$|[\s）)】\]])")


class EntryRosterError(ValueError):
    """No safe active declaration can be established."""


class EntryOddsMismatch(RuntimeError):
    """The official active declaration and observed odds do not agree."""


def withdrawal_status(text):
    text = unicodedata.normalize("NFKC", text)
    m = _LABEL.search(text)
    if not m:
        return None
    return "除外" if "除外" in m[1] else "取消"


def _number(text):
    text = unicodedata.normalize("NFKC", text).strip()
    if re.fullmatch(r"[0-9]{1,2}", text) and 1 <= int(text) <= 18:
        return int(text)
    return None


def current_entry_rows(table):
    """Yield (number, info cell, sex cell, withdrawal status) from the first table.

    Uses direct current cells and respects a frame-cell rowspan. Do not parse
    nested past-performance tables as current entrants, or infer missing numbers.
    """
    if table is None:
        raise EntryRosterError("official entry table missing")
    seen = set()
    remaining_frame_rows = 0
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = tr.find_all("td", recursive=False)
        offset = 0 if remaining_frame_rows else 1
        current = " ".join(c.get_text(" ", strip=True) for c in cells[:offset + 3])
        status = withdrawal_status(current)
        if len(cells) <= offset:
            if status is not None or (remaining_frame_rows and cells):
                raise EntryRosterError("incomplete withdrawal/shared-frame row")
            continue
        number = _number(cells[offset].get_text(" ", strip=True))
        if number is None:
            if status is not None or remaining_frame_rows:
                raise EntryRosterError("withdrawal or shared-frame row lacks entrant number")
            continue
        if len(cells) < offset + 3 and status is None:
            raise EntryRosterError("active entrant has incomplete current cells")
        if number in seen:
            raise EntryRosterError("duplicate official entrant number")
        seen.add(number)
        if remaining_frame_rows:
            remaining_frame_rows -= 1
        else:
            span = str(cells[0].get("rowspan", "1"))
            if not span.isdigit() or not 1 <= int(span) <= 18:
                raise EntryRosterError("invalid frame rowspan")
            remaining_frame_rows = int(span) - 1
        info = cells[offset + 1] if len(cells) > offset + 1 else None
        sex = cells[offset + 2] if len(cells) > offset + 2 else None
        yield number, info, sex, status
    if remaining_frame_rows:
        raise EntryRosterError("unclosed shared frame")
    if not seen:
        raise EntryRosterError("no declared entrants")


def roster_evidence(rows):
    """Return JSON-safe, lossless number/status declaration (no guessed names)."""
    rows = list(rows)
    numbers = [n for n, _, _, _ in rows]
    if not numbers or len(numbers) != len(set(numbers)):
        raise EntryRosterError("invalid official declaration")
    if any(status not in {None, "取消", "除外"} for _, _, _, status in rows):
        raise EntryRosterError("invalid withdrawal status")
    return {"declaredNumbers": sorted(numbers),
            "activeNumbers": sorted(n for n, _, _, status in rows if status is None),
            "withdrawn": sorted(({"number": n, "status": status} for n, _, _, status in rows
                                 if status is not None), key=lambda r: r["number"])}


def validate_roster(roster):
    declared, active = roster["declaredNumbers"], roster["activeNumbers"]
    withdrawn = roster["withdrawn"]
    removed = [r["number"] for r in withdrawn]
    if (not all(isinstance(seq, list) for seq in (declared, active, withdrawn))
            or any(type(n) is not int or not 1 <= n <= 18 for n in declared + active + removed)
            or not declared or len(declared) != len(set(declared))
            or len(active) != len(set(active)) or len(removed) != len(set(removed))
            or set(active) & set(removed) or set(active) | set(removed) != set(declared)
            or any(r["status"] not in {"取消", "除外"} for r in withdrawn)):
        raise EntryRosterError("invalid declared/active/withdrawn partition")
    return roster


def compare_odds(roster, parsed_active_numbers, odds_numbers):
    """Do not silently remove an unexplained extra horse or missing active odds."""
    validate_roster(roster)
    active = set(roster["activeNumbers"])
    declared = set(roster["declaredNumbers"])
    withdrawn = declared - active
    parsed = list(parsed_active_numbers)
    odds = list(odds_numbers)
    if any(type(n) is not int or not 1 <= n <= 18 for n in parsed + odds):
        raise EntryRosterError("invalid entrant number")
    missing = sorted(active - set(odds))
    confirmed_cancel = sorted(withdrawn & set(odds))
    unknown = sorted(set(odds) - declared)
    duplicates = sorted(n for n, count in Counter(odds).items() if count > 1)
    status = ("active_parser_mismatch" if len(parsed) != len(set(parsed)) or set(parsed) != active
              else "no_active_field" if len(active) < 2
              else "duplicate_odds_entries" if duplicates
              else "active_odds_missing" if missing
              else "unconfirmed_extra_odds" if unknown
              else "matched_with_withdrawals" if withdrawn
              else "matched")
    return {"status": status, "missingActiveOdds": missing,
            "confirmedWithdrawalsInOdds": confirmed_cancel,
            "unexplainedOddsNumbers": unknown, "duplicateOddsNumbers": duplicates,
            "parsedActiveNumbers": sorted(parsed), "oddsNumbers": sorted(odds)}


def reconcile_frames(entries, odds, *, audit=None):
    """Validate actual parsed active rows and odds before model use.

    A legacy/test frame without a declaration cannot prove a withdrawal, so
    any unexpected number is held rather than silently dropped.
    """
    def strict_numbers(series):
        try:
            if any(isinstance(n, bool) or type(n).__name__ == "bool_" for n in series):
                raise ValueError("boolean entrant number")
            return [operator.index(n) for n in series]
        except TypeError as exc:
            raise EntryRosterError("invalid non-integer entrant number") from exc
    numbers = strict_numbers(entries["馬番"])
    incoming = strict_numbers(odds["馬番"])
    roster = entries.attrs.get("jraEntryRoster")
    if roster is None:
        roster = {"declaredNumbers": sorted(set(numbers)), "activeNumbers": sorted(set(numbers)), "withdrawn": []}
    report = compare_odds(roster, numbers, incoming)
    if audit is not None:
        audit(roster, report)
    if report["status"] not in {"matched", "matched_with_withdrawals"}:
        raise EntryOddsMismatch(report["status"])
    if report["confirmedWithdrawalsInOdds"]:
        print("IGNORING_EXPLICIT_WITHDRAWN_ODDS", report["confirmedWithdrawalsInOdds"])
    active = set(roster["activeNumbers"])
    result = odds.loc[odds["馬番"].astype(int).isin(active)].copy()
    return (entries.sort_values("馬番").reset_index(drop=True),
            result.sort_values("馬番").reset_index(drop=True))


def build_active_frame(table, race_id):
    """Parse active model attributes; source-marked withdrawals bypass fields."""
    import pandas as pd
    import numpy as np
    current_rows = list(current_entry_rows(table))
    declaration = roster_evidence(current_rows)
    rows = []

    for uma, info_td, sex_td, withdrawal in current_rows:
        # Cancelled runners may legitimately have no age, weight or odds.
        # Their number/status remains in the separate declaration; never make
        # them a model input or infer missing active rows to be withdrawals.
        if withdrawal is not None:
            continue
        info_text = re.sub(
            r"\s+",
            " ",
            info_td.get_text(" ", strip=True),
        )

        links = [
            a.get_text(" ", strip=True)
            for a in info_td.find_all("a")
            if a.get_text(" ", strip=True)
        ]

        horse_name = links[0] if links else ""

        if not horse_name:
            m_name = re.match(
                r"^(.*?)\s*\d+(?:\.\d+)?\s*\(\s*\d+番人気",
                info_text,
            )
            if m_name:
                horse_name = m_name.group(1).strip()

        if not horse_name:
            raise EntryRosterError(f"active entrant name missing: {uma}")

        # Debutants have a published weight with no previous-race difference.
        weight_text = unicodedata.normalize("NFKC", info_text).replace("−", "-")
        m_weight = re.search(
            r"(?<![\d.])(\d{3})\s*kg\s*\(\s*([+-]?\d+|初出走)\s*\)",
            weight_text,
        )
        body_weight = int(m_weight.group(1)) if m_weight else np.nan
        diff = int(m_weight.group(2)) if m_weight and m_weight.group(2) != "初出走" else np.nan

        trainer_full = None

        # Current JRA pages expose trainers in p.trainer. Local/NAR trainers
        # are labelled 本会外 and are not links, so previous-anchor lookup
        # can accidentally return the horse-name link.
        trainer_node = info_td.select_one("p.trainer")
        if trainer_node is not None:
            division_node = trainer_node.select_one(".division")
            if division_node is not None:
                division_node.extract()
            trainer_full = trainer_node.get_text(" ", strip=True) or None
        else:
            # Historical-layout fallback kept for replay pages.
            affiliation_node = info_td.find(
                string=re.compile(r"\(\s*(美浦|栗東|本会外)\s*\)")
            )
            if affiliation_node is not None:
                trainer_a = affiliation_node.find_previous("a")
                if trainer_a is not None and info_td in trainer_a.parents:
                    trainer_full = trainer_a.get_text(" ", strip=True)

        sex_text = re.sub(
            r"\s+",
            " ",
            sex_td.get_text(" ", strip=True),
        )

        m_age = re.search(
            r"(牡|牝|せん|セン|セ)\s*(\d+)",
            sex_text,
        )
        if not m_age:
            raise RuntimeError(
                f"性齢解析失敗 馬番{uma}: {sex_text}"
            )
        age = int(m_age.group(2))

        m_kg = re.search(
            r"(\d+(?:\.\d+)?)\s*kg",
            sex_text,
        )
        if not m_kg:
            raise RuntimeError(
                f"斤量解析失敗 馬番{uma}: {sex_text}"
            )
        carried_weight = float(m_kg.group(1))

        jockey_links = [
            a.get_text(" ", strip=True)
            for a in sex_td.find_all("a")
            if a.get_text(" ", strip=True)
        ]

        if jockey_links:
            jockey_full = jockey_links[-1]
        else:
            jockey_full = re.sub(
                r"^.*?\d+(?:\.\d+)?\s*kg",
                "",
                sex_text,
            ).strip()

        rows.append(
            {
                "レースID": str(race_id).zfill(12),
                "馬番": uma,
                "馬名": horse_name,
                "年齢": age,
                "斤量": carried_weight,
                "騎手_JRA": jockey_full,
                "調教師_JRA": trainer_full,
                "馬体重": body_weight,
                "増減": diff,
            }
        )

    columns = ["レースID", "馬番", "馬名", "年齢", "斤量", "騎手_JRA",
               "調教師_JRA", "馬体重", "増減"]
    d = pd.DataFrame(rows, columns=columns).sort_values("馬番").reset_index(drop=True)
    if d["馬番"].tolist() != declaration["activeNumbers"]:
        raise EntryRosterError("parsed active roster differs from official declaration")
    d.attrs["jraEntryRoster"] = declaration
    return d



def snapshot_runners(table, entries, date8, resolve):
    """Preserve entire declared roster with active model rows bound to source."""
    current_rows=list(current_entry_rows(table))
    declaration=roster_evidence(current_rows)
    provided={}
    for n,name in entries[['馬番','馬名']].itertuples(index=False,name=None):
        n=int(n)
        if n in provided:raise ValueError('duplicate parsed entrant')
        provided[n]=name
    active=set(declaration['activeNumbers'])
    declared=set(declaration['declaredNumbers'])
    # New parser supplies active rows; accept older full-declaration callers
    # only when all omissions are EXPLICITLY withdrawn in the same source.
    if not active <= set(provided) <= declared:
        raise ValueError('active entrant set incomplete')
    if entries.attrs.get('jraEntryRoster') not in (None,declaration):
        raise ValueError('parsed declaration differs from source')
    runners=[]
    for n,info,sex,status in current_rows:
        age_match=re.search(r'(?:牡|牝|せん|セン|セ)\s*(\d+)',sex.get_text(' ',strip=True) if sex is not None else '')
        age=int(age_match[1]) if age_match else None
        name=provided.get(n)
        if status is None:
            if age is None:raise ValueError('active entrant age missing in official source')
            if not isinstance(name,str) or not name.strip():raise ValueError('active entrant name missing')
            if '年齢' in entries and entries.loc[entries['馬番'].astype(int)==n,'年齢'].iloc[0]!=age:
                raise ValueError('parsed entrant age differs from source')
        elif name is None:
            # Missing identifying fields are allowed only for a source-marked
            # withdrawal. Number and status remain independently preserved.
            name=None
        key=resolve(name,age,date8) if isinstance(name,str) and name.strip() and age is not None else None
        runner={'number':n,'name':name,'age':age,'horseKey':key,'withdrawn':status is not None}
        if status is not None:runner['withdrawalStatus']=status
        runners.append(runner)
    return runners
