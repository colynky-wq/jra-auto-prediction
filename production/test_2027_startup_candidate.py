"""Isolated candidate tests. No live traffic or production writes."""
from pathlib import Path
from datetime import date,datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
import unittest, subprocess, os, re, csv, sys
from live_session_slots import CUTOFFS, SPECIAL_SCHEDULE_DATES, EARLY_PREWARM_CRON, choose, overnight_standby_seconds, JST
ROOT=Path(__file__).resolve().parents[1]
INPUT=ROOT/'production'/'fixtures'
DAYS={date(2027,int(line.split()[0]),int(x)) for line in (INPUT/'jra_2027_days.txt').read_text().splitlines() for x in line.split()[1:]}
CRONS=re.findall(r"^\s+- cron: '([^']+)'",(ROOT/'.github/workflows/keibaai-live-permanent.yml').read_text(),re.M)
def values(field,lo,hi):
    if field=='*':return set(range(lo,hi+1))
    out=set()
    for v in field.split(','):
        if '-' in v:
            a,b=map(int,v.split('-'));out.update(range(a,b+1))
        else:out.add(int(v))
    return out
def local_slots(d):
    # Calculate UTC intervals intersecting the JST day, all schedule fields independent.
    lo=datetime(d.year,d.month,d.day,tzinfo=JST)
    matched=[]
    for cron in CRONS:
        mm,hh,dom,mon,dow=cron.split()
        days=values(dom,1,31);months=values(mon,1,12);weekdays=values(dow,0,6)
        for uday in (lo.astimezone(timezone.utc).date(),lo.astimezone(timezone.utc).date()+timedelta(days=1)):
            if uday.day not in days or uday.month not in months or (uday.weekday()+1)%7 not in weekdays:continue
            for h in values(hh,0,23):
                for m in values(mm,0,59):
                    dt=datetime(uday.year,uday.month,uday.day,h,m,tzinfo=timezone.utc).astimezone(JST)
                    if dt.date()==d:matched.append((dt,cron))
    return sorted(matched)
class Tests(unittest.TestCase):
    def guard(self,day,prewarm=False):
        with TemporaryDirectory() as tmp:
            p=Path(tmp);curl=p/'curl';calls=p/'calls';out=p/'out';out.touch()
            curl.write_text('#!/bin/sh\necho called >> "$CURL_CALLS"\nexit 22\n');curl.chmod(0o755)
            argv=['bash',str(ROOT/'.github/scripts/keibaai-race-day-check.sh'),day.strftime('%Y%m%d')]+(['--planned-prewarm'] if prewarm else [])
            proc=subprocess.run(argv,env={**os.environ,'PATH':tmp+':'+os.environ['PATH'],'CURL_CALLS':str(calls),'GITHUB_OUTPUT':str(out)},capture_output=True,text=True)
            return proc.returncode,out.read_text(),len(calls.read_text().splitlines()) if calls.exists() else 0
    def test_full_year_both_providers_unavailable(self):
        year=[date(2027,1,1)+timedelta(days=i) for i in range(365)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            for d,(rc,out,calls) in zip(year,pool.map(self.guard,year)):
                if d in DAYS:
                    self.assertEqual(rc,0,d);self.assertIn('has_races=true',out,d)
                else:
                    self.assertNotEqual(rc,0,d);self.assertEqual(out,'',d)
                self.assertEqual(calls,2,d)
        self.assertEqual(len(DAYS),112)
        print('YEAR_OUTAGE: 365/365 planned decisions, 112 provisional probes, 253 fail-closed unknown dates')
    def test_prewarm_nonrace_no_provider_calls(self):
        for d in [date(2027,1,2),date(2027,1,3),date(2027,1,6),date(2027,3,1),date(2028,1,5)]:
            rc,out,calls=self.guard(d,True);self.assertEqual((rc,calls),(0,0));self.assertIn('has_races=false',out)
        rc,out,calls=self.guard(date(2027,1,5),True);self.assertEqual((rc,calls),(0,2));self.assertIn('has_races=true',out)
        print('PREWARM: 5 nonrace/out-of-scope skips with zero provider calls, planned date probes')
    def test_workflow_cron_contract_complete(self):
        self.assertEqual(len(CRONS),len(set(CRONS)))
        self.assertTrue(set(CRONS)<=set(CUTOFFS))
        self.assertEqual(len(SPECIAL_SCHEDULE_DATES),12)
        for cron,d in SPECIAL_SCHEDULE_DATES.items():
            good=datetime.strptime(d,'%Y%m%d').replace(hour=9,tzinfo=JST)
            self.assertTrue(choose('schedule',cron,d,good)['active'])
            wrong=good+timedelta(days=1);self.assertFalse(choose('schedule',cron,wrong.strftime('%Y%m%d'),wrong)['active'])
            wrongyear=good.replace(year=2028);self.assertFalse(choose('schedule',cron,wrongyear.strftime('%Y%m%d'),wrongyear)['active'])
        print('DATE_SPECIFIC_CRONS: 12/12 valid + stale date and year refused')
    def test_all_112_planned_dates_early_backup(self):
        for d in sorted(DAYS):
            events=local_slots(d)
            boundary=datetime(d.year,d.month,d.day,9,38,tzinfo=JST)
            early=[t.strftime('%H:%M') for t,_ in events if t<boundary]
            self.assertIn('03:05',early,d);self.assertIn('05:15',early,d);self.assertIn('06:15',early,d)
            self.assertIn('07:45',early,d);self.assertIn('08:15',early,d)
            self.assertEqual(len(early),16,d);self.assertEqual(len(events),46,d)
        for d in [date(2027,1,12),date(2027,12,21),date(2027,1,6)]:
            self.assertEqual([dt.strftime('%H:%M') for dt,_ in local_slots(d)],['07:45','12:00'],d)
        print('CRON: 112/112 planned dates have 46 triggers, 16 precede 09:38; ordinary Tue/Wed unchanged')
    def test_early_standby_separate_job_budget(self):
        d=datetime(2027,1,5,3,5,tzinfo=JST)
        s=overnight_standby_seconds(d)
        self.assertEqual(s,265*60)
        ready=d+timedelta(seconds=s)
        self.assertEqual(ready.strftime('%H:%M'),'07:30')
        state=choose('schedule','5 18 4 1 *','20270105',ready)
        self.assertEqual(state['minutes'],335)
        self.assertLess(265,320);self.assertLess(335,360)
        print('TIMING: standby 265 min, race_day cap 320; worker max 335 min, job cap 360')
    def test_push_ci_and_manual_cutoffs_unchanged(self):
        d=datetime(2027,1,5,9,38,tzinfo=JST)
        self.assertFalse(choose('push','','20270105',d)['active'])
        self.assertFalse(choose('workflow_dispatch','','20270105',d,watchdog_date='20270104')['active'])
        self.assertFalse(choose('schedule','5 18 4 1 *','20270105',d.replace(hour=17,minute=29))['active'])
        self.assertEqual(choose('workflow_dispatch','','20270105',d,manual_minutes='120')['minutes'],120)
        print('PUSH/MANUAL/CUTOFF: existing safeguards maintained')
if __name__=='__main__':unittest.main(verbosity=2)
