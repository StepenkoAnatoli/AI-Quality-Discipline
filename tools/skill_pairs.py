"""Score offline, keyed control/single/combined runs from a development set."""
import json
import sys


def score(rows):
    conditions = ("control","single","combined")
    cases = {}
    for r in rows:
        if any(type(r[k]) is not bool for k in ("expected","active","passed")):
            raise ValueError("Boolean observations required")
        if r["arm"] not in conditions or not r["id"] or not r["model"]:
            raise ValueError("Unknown condition")
        case = cases.setdefault((r["id"],r["model"]),{})
        if r["arm"] in case:
            raise ValueError("Duplicate observation")
        case[r["arm"]] = r
    if not cases:
        raise ValueError("No observations")
    for group in cases.values():
        if set(group)!=set(conditions) or len({r["expected"] for r in group.values()})!=1:
            raise ValueError("Unpaired observations")
        if group["control"]["active"]:
            raise ValueError("Contaminated control")
    result = {}
    for arm in conditions:
        pairs = [(g["control"],g[arm]) for g in cases.values()]
        result[arm] = dict(n=len(pairs),
            gains=sum(b["passed"] and not a["passed"] for a,b in pairs),
            losses=sum(a["passed"] and not b["passed"] for a,b in pairs),
            passed=sum(b["passed"] for a,b in pairs))
        if arm!="control":
            result[arm].update(
                missed=sum(b["expected"] and not b["active"] for a,b in pairs),
                needless=sum(not b["expected"] and b["active"] for a,b in pairs))
    return result


if __name__=="__main__":
    print(json.dumps(score(json.load(sys.stdin)),indent=2))
