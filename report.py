"""Read local metrics without a model call."""
import argparse
import json
from telemetry import Meter

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--limit",type=int,default=5)
    group.add_argument("--compare",type=int,nargs=2,metavar=("BASE","NEW"))
    args=parser.parse_args()
    meter=Meter()
    try:
        data=meter.benchmark(*args.compare) if args.compare else meter.read(args.limit)
    except Exception as exc:
        parser.error(str(exc))
    print(json.dumps(data,indent=2))
