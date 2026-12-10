"""Offline commercial-district ranking. No guessed scores or external API calls."""
import csv
import math
from pathlib import Path
from functools import lru_cache

from transit_graph import _hav as haversine_km

DATA_PATH = Path(__file__).with_name("station_commercial.csv")
AVG_EXTRA = 5.0
PERSON_EXTRA = 10
WEIGHTS = {"food_score": .40, "weekend_score": .25, "leisure_score": .15,
           "ratio_score": .10, "diversity_score": .10}
METRO_WEIGHTS = {"food_score": .60, "leisure_score": .25, "diversity_score": .15}


def station_key(lat, lon):
    return (round(float(lat), 6), round(float(lon), 6))


@lru_cache(maxsize=4)
def _read(path, modification):
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                key = station_key(row["lat"], row["lon"])
                metro = row.get("data_method") == "metro_points"
                weights = METRO_WEIGHTS if metro else WEIGHTS
                fields = ("food_count", "leisure_count", "diversity", *weights) if metro else ("food_count", "leisure_count", "diversity", "weekend_index", "weekend_ratio", *weights)
                nums = {k: float(row[k]) for k in fields}
                if not all(math.isfinite(v) and v >= 0 for v in nums.values()):
                    continue
                if any(nums[k] > 100 for k in weights):
                    continue
                if metro:
                    for k in ("cafe_count", "activity_count", "shop_count", "all_store_count", "weekend_index", "weekend_ratio"):
                        v = row.get(k, "")
                        if v not in (None, ""):
                            num = float(v)
                            if math.isfinite(num) and num >= 0: nums[k] = num
                    for k in ("weekend_index","weekend_ratio"):
                        nums.setdefault(k,None)
                nums["commercial_score"] = round(sum(nums[k]*w for k,w in weights.items()), 1)
                out[key] = {**row, **nums}
            except (KeyError, ValueError, TypeError):
                continue
    return out


def load_metrics(path=None):
    p = Path(path) if path else DATA_PATH
    if not p.is_file():
        return {}
    return _read(str(p), p.stat().st_mtime_ns)


def select_fun_candidates(catalog, matrix, metrics, top_k=3, min_gap_km=1.5):
    """Search every station, guard travel burden relative to the balanced baseline,
    then rank covered eligible candidates by commercial score. matrix keys are
    catalog indices, values are per-person estimated minutes.
    """
    if not metrics:
        raise ValueError("상권 데이터가 아직 준비되지 않았어요. README_상권데이터.md를 확인하거나 기존 추천 기준을 선택해 주세요.")
    if not matrix or not all(matrix.values()):
        raise ValueError("출발지 이동 시간 정보를 확인해 주세요.")
    def travel(i):
        ts = list(matrix[i].values())
        return sum(ts) + max(ts) - min(ts), sum(ts), max(ts)-min(ts)
    base_i = min(matrix, key=lambda i: (*travel(i), i))
    base = matrix[base_i]
    base_avg = sum(base.values())/len(base)
    eligible = []
    for i, hit in enumerate(catalog):
        point = station_key(hit["lat"], hit["lon"])
        m = metrics.get(point)
        if m is None or i not in matrix:
            continue
        ts = matrix[i]
        if set(ts) != set(base) or sum(ts.values())/len(ts) > base_avg + AVG_EXTRA:
            continue
        if any(ts[p] > base[p] + PERSON_EXTRA for p in base):
            continue
        eligible.append((-m["commercial_score"], *travel(i), str(hit["name"]), i, point, m))
    eligible.sort(key=lambda x: x[:6])
    picked, labels = [], set()
    for _, _score, _total, _dev, _name, i, point, m in eligible:
        if any(haversine_km(point, p["coords"]) < min_gap_km for p in picked):
            continue
        hit = catalog[i]
        line = hit.get("line", "")
        label = f"{hit['name']} ({line})" if line and line != "노선 미확인" else hit["name"]
        if label in labels:
            label += f" #{i}"
        labels.add(label)
        picked.append({"label":label, "coords":point, "station":hit["name"], "commercial":m,
                       "source":"공공 상권 데이터", "times":matrix[i]})
        if len(picked) == top_k:
            break
    if not picked:
        raise ValueError("이동 부담 제한 안에 상권 데이터가 있는 역이 없어요. '균형' 기준으로 다시 찾아보세요.")
    return picked, {"name":catalog[base_i]["name"], "average":base_avg, "times":base,
                    "scanned_count":len(matrix), "covered_count":sum(station_key(h['lat'],h['lon']) in metrics for h in catalog),
                    "eligible_count":len(eligible)}
