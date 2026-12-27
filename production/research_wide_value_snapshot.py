"""Read verified pilot records for one day and create a new research-only price ledger."""
import argparse
from datetime import date
from pathlib import Path

import pandas as pd

from research_longshot_value import quote_ledger


def write_snapshot(roots,day,path):
    rows = quote_ledger(roots,date.fromisoformat(day).isoformat())
    pd.DataFrame(rows).to_csv(path,mode="x",index=False,float_format="%.10f")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot",type=Path,nargs="+",required=True)
    parser.add_argument("--day",required=True)
    parser.add_argument("--file",type=Path,required=True)
    args = parser.parse_args()
    write_snapshot(args.pilot,args.day,args.file)
