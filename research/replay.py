"""Offline reproduction of archived reports. No downloads, server or model keys."""
from pathlib import Path
import argparse
import csv
import json
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output", type=Path, help="optional destination for regenerated HTML and CSV")
args = parser.parse_args()
if args.output:
    args.output.mkdir(parents=True, exist_ok=True)

def run(folder, script):
    return subprocess.run([sys.executable, "-E", "-X", "utf8", script],
                          cwd=folder, capture_output=True, encoding="utf-8", check=True).stdout

def load(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))

with tempfile.TemporaryDirectory() as td:
    for num, count in [(1, 20), (2, 18), (3, 18)]:
        name = f"round{num}"
        src = ROOT / name
        dest = Path(td) / name
        dest.mkdir()
        for ext in ["*.py", "*.json", "*.out"]:
            for p in src.glob(ext):
                if p.name not in {"tokenizer.json","rankcache.json","judgecache.json"}:
                    shutil.copyfile(p, dest / p.name)
        if num > 1:
            run(dest, "cases.py")
            events = load(dest / "events.json")
            assert events == load(src / "events.json") and len(events)==90
            assert sum(map(len, events.values()))==540
            assert events == load(ROOT / "round2/events.json")
        else:
            assert "pass 10" in run(dest, "replay.py")
            run(dest, "timeline.py")
        run(dest, "report.py")
        with (dest/"results.csv").open(encoding="utf-8-sig",newline="") as f:
            table = list(csv.reader(f))
        assert len(table)==count+1, (name,len(table))
        assert (dest/"report.html").stat().st_size > 1000
        if args.output:
            for suffix in ["report.html","results.csv"]:
                shutil.copyfile(dest/suffix,args.output/(name+"-"+suffix))
        print(f"{name}: {count} archived answers, report OK")
