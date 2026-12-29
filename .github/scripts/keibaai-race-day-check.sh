#!/usr/bin/env bash
set -euo pipefail

date8="${1:-}"
mode="${2:-}"
if [[ -n "$mode" && "$mode" != "--planned-prewarm" ]]; then exit 2; fi
if [[ ! "$date8" =~ ^[0-9]{8}$ ]] || ! date -d "${date8:0:4}-${date8:4:2}-${date8:6:2}" '+%Y%m%d' > /dev/null 2>&1; then
  echo '::error::開催確認の日付が不正です。'
  exit 2
fi

netkeiba_file=$(mktemp)
jra_file=$(mktemp)
trap 'rm -f "$netkeiba_file" "$jra_file"' EXIT

emit_result() {
  local has_races="$1"
  echo "target_date=${date8}" >> "$GITHUB_OUTPUT"
  echo "has_races=${has_races}" >> "$GITHUB_OUTPUT"
}

# JRA's published 2026 schedule includes weekday holiday meetings and the
# November 30 reorganized Tokyo meeting announced November 23.
# Sources: https://www.jra.go.jp/keiba/program/2026/pdf/kaisainittei.pdf
#          https://www.jra.go.jp/news/202611/112301.html
is_2026_weekday_race_date() {
  case "$date8" in
    20260112|20260921|20261012|20261123|20261130) return 0 ;;
    *) return 1 ;;
  esac
}

# The official published 2027 schedule (112 distinct days; not proof of actual
# races). Unexpected positive live provider results still take precedence.
# Source: https://www.jra.go.jp/keiba/program/2027/pdf/nittei.pdf
# Review against the latest JRA notices after any cancellation/rescheduling.
is_2027_race_date() {
  case "$date8" in
    20270104|20270105|20270109|20270110|20270111|20270116|20270117|20270123|20270124|20270130|20270131) return 0 ;;
    20270206|20270207|20270213|20270214|20270220|20270221|20270227|20270228) return 0 ;;
    20270306|20270307|20270308|20270313|20270314|20270320|20270321|20270322|20270327|20270328) return 0 ;;
    20270403|20270404|20270410|20270411|20270417|20270418|20270424|20270425) return 0 ;;
    20270501|20270502|20270508|20270509|20270515|20270516|20270522|20270523|20270529|20270530) return 0 ;;
    20270605|20270606|20270612|20270613|20270619|20270620|20270626|20270627) return 0 ;;
    20270703|20270704|20270710|20270711|20270717|20270718|20270724|20270725|20270731) return 0 ;;
    20270801|20270807|20270808|20270814|20270815|20270821|20270822|20270828|20270829) return 0 ;;
    20270904|20270905|20270911|20270912|20270918|20270919|20270920|20270925|20270926) return 0 ;;
    20271002|20271003|20271009|20271010|20271011|20271016|20271017|20271023|20271024|20271030|20271031) return 0 ;;
    20271101|20271106|20271107|20271113|20271114|20271120|20271121|20271127|20271128|20271129) return 0 ;;
    20271204|20271205|20271211|20271212|20271218|20271219|20271225|20271226|20271228) return 0 ;;
    *) return 1 ;;
  esac
}

# If live calendar providers are blocked, permit a provisional live schedule
# probe only on a published JRA race day. The live monitor still fetches the
# actual schedule and can publish only within its unchanged formal T-10 window.
allow_scheduled_day_probe() {
  local reason="$1"
  local weekday
  weekday=$(date -d "${date8:0:4}-${date8:4:2}-${date8:6:2}" '+%u')
  if { [ "${date8:0:4}" = "2027" ] && is_2027_race_date; } ||
     { [ "${date8:0:4}" = "2026" ] && { [ "$weekday" -ge 6 ] || is_2026_weekday_race_date; }; }; then
    emit_result true
    echo "::warning::${date8}の開催判定は未確認（${reason}）。公表済み開催日候補のため実レース一覧を確認する本番監視だけを許可します。開催・保存成功の証拠にはしません。"
    return 0
  fi
  return 1
}

# The published 2026 JRA schedule and announced reorganization have no
# ordinary weekday meetings outside the dates above. This avoids turning a known non-race
# weekday into a failed production run when both live calendar endpoints
# reject the runner. Other years remain fail-closed until their official
# annual schedule is explicitly added.
confirm_2026_non_race_weekday() {
  local weekday
  weekday=$(date -d "${date8:0:4}-${date8:4:2}-${date8:6:2}" '+%u')
  if [ "${date8:0:4}" = "2026" ] && [ "$weekday" -le 5 ] && ! is_2026_weekday_race_date; then
    emit_result false
    echo "No JRA meeting scheduled on weekday ${date8} in the published 2026 annual schedule."
    return 0
  fi
  return 1
}

handle_ambiguous_calendar() {
  local reason="$1"
  if allow_scheduled_day_probe "$reason"; then return 0; fi
  if confirm_2026_non_race_weekday; then return 0; fi
  if [ "${date8:0:4}" = "2027" ] && ! is_2027_race_date; then
    emit_result false
    echo "::warning::${date8}は公表年間日割上の非開催日です。両配信元が不確実なため監視を開始しません（${reason}）。実際の開催なしの証明ではありません。"
    return 0
  fi
  echo "::error::${date8}の開催確認が不確実です。開催なしとは扱わず停止します（${reason}）。"
  return 1
}

# Only the newly added 03:05 preparation trigger uses this optimization.
# It is never an assertion of actual non-racing. Existing 07:45/12:00/manual
# sources remain unchanged and can detect unplanned/rescheduled meetings.
if [ "$mode" = "--planned-prewarm" ] && { [ "${date8:0:4}" != "2027" ] || ! is_2027_race_date; }; then
  emit_result false
  echo "Outside published 2027 dates; added prewarm skips without network."
  exit 0
fi

# Primary source: same race-list source used by the live monitor. A positive
# race-ID parse is enough to start. Zero IDs are cross-checked against JRA.
if curl -fsSL --retry 2 --retry-all-errors --connect-timeout 5 --max-time 20 \
  -A 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36' \
  "https://race.netkeiba.com/top/race_list_sub.html?kaisai_date=${date8}" -o "$netkeiba_file"; then
  if LC_ALL=C grep -q '[^[:space:]]' "$netkeiba_file"; then
    ids=$(grep -oE 'race_id=[0-9]{12}' "$netkeiba_file" || true)
    count=$(printf '%s\n' "$ids" | sed '/^$/d' | sort -u | wc -l | tr -d ' ')
    if [ "${count:-0}" -gt 0 ]; then
      emit_result true
      echo "JRA race day detected via netkeiba: ${date8}, races=${count}"
      exit 0
    fi
    echo "::warning::${date8}のnetkeibaページからレースIDを抽出できませんでした。JRA公式で再確認します。"
  else
    echo "::warning::${date8}のnetkeiba開催一覧が空でした。JRA公式で再確認します。"
  fi
else
  echo "::warning::${date8}のnetkeiba開催確認に失敗しました。JRA公式へフォールバックします。"
fi

year="${date8:0:4}"
month="${date8:4:2}"
day="${date8:6:2}"
jra_url="https://www.jra.go.jp/keiba/calendar${year}/${year}/${month}/${month}${day}.html"
set +e
jra_code=$(curl -sSL --retry 2 --retry-all-errors --connect-timeout 5 --max-time 20 \
  -A 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36' \
  -o "$jra_file" -w '%{http_code}' "$jra_url")
jra_status=$?
set -e

if [ "$jra_status" -ne 0 ]; then
  handle_ambiguous_calendar "JRA通信失敗" && exit 0
  exit 1
fi

if [ "$jra_code" = '200' ]; then
  if grep -q '競馬番組' "$jra_file" && grep -Eq '1レース|1R' "$jra_file"; then
    emit_result true
    echo "JRA race day detected via official JRA fallback: ${date8}"
    exit 0
  fi
  handle_ambiguous_calendar "JRA番組解析が不確実" && exit 0
  exit 1
fi

if [ "$jra_code" = '404' ]; then
  # A missing daily programme URL alone cannot override an announced race
  # day. Require the actual live race list before recording any prediction.
  handle_ambiguous_calendar "JRA HTTP 404" && exit 0
  exit 1
fi

handle_ambiguous_calendar "JRA HTTP ${jra_code}" && exit 0
exit 1
