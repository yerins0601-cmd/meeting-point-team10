import math
import statistics
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
import pandas as pd

KAKAO_URL = "https://dapi.kakao.com/v2/local/search/keyword.json"
ODSAY_URL = "https://api.odsay.com/v1/api/searchPubTransPathT"
SAMPLE_COORDS = {
    "강남역": (37.4979, 127.0276), "홍대입구역": (37.5572, 126.9245),
    "서울역": (37.5547, 126.9707), "잠실역": (37.5133, 127.1001),
    "서울대입구역": (37.4812, 126.9527), "신촌": (37.5551, 126.9369),
    "이태원": (37.5345, 126.9946), "합정역": (37.5495, 126.9139),
    "종로3가역": (37.5714, 126.9918), "건대입구역": (37.5404, 127.0692),
    "사당역": (37.4766, 126.9816), "왕십리역": (37.5612, 127.0371),
}
_geo_cache = {}
_time_cache = {}

# ODsay 사용량 계측: 이 웹앱 서버가 실제로 발송하려고 시도한 요청만 집계한다.
# ODsay 계정 전체의 공식 사용량을 조회하는 API가 아니며 서버 재시작 시 초기화된다.
_usage_lock = threading.RLock()
_usage_day = None
_usage_requests = 0
_usage_official_at_sync = None
_usage_requests_at_sync = 0
_usage_synced_at = None
_KST = ZoneInfo("Asia/Seoul")


def _rollover_usage_day():
    """_usage_lock을 소유한 상태에서만 호출."""
    global _usage_day, _usage_requests, _usage_official_at_sync
    global _usage_requests_at_sync, _usage_synced_at
    today = datetime.now(_KST).date().isoformat()
    if today != _usage_day:
        _usage_day = today
        _usage_requests = 0
        _usage_official_at_sync = None
        _usage_requests_at_sync = 0
        _usage_synced_at = None


def record_odsay_request():
    """캐시 미적중으로 실제 HTTP 요청을 시작할 때만 호출한다."""
    global _usage_requests
    with _usage_lock:
        _rollover_usage_day()
        _usage_requests += 1


def set_odsay_official_usage(official_count):
    """개발자가 ODsay 관리 페이지에서 본 '오늘 호출수'를 수동 반영."""
    global _usage_official_at_sync, _usage_requests_at_sync, _usage_synced_at
    official_count = int(official_count)
    if official_count < 0:
        raise ValueError("ODsay 호출수는 0 이상이어야 합니다.")
    with _usage_lock:
        _rollover_usage_day()
        _usage_official_at_sync = official_count
        _usage_requests_at_sync = _usage_requests
        _usage_synced_at = datetime.now(_KST).strftime("%H:%M:%S")


def get_odsay_usage_snapshot():
    """현재 프로세스의 로컬 측정치 및 수동 동기화 후 예상 계정 호출수."""
    with _usage_lock:
        _rollover_usage_day()
        estimate = None
        if _usage_official_at_sync is not None:
            estimate = (_usage_official_at_sync
                        + max(0, _usage_requests - _usage_requests_at_sync))
        return {
            "day": _usage_day,
            "app_attempts": _usage_requests,
            "official_at_sync": _usage_official_at_sync,
            "estimated_account_calls": estimate,
            "synced_at": _usage_synced_at,
        }

def get_coord(place, kakao_key="", demo=False):
    place = place.strip()
    if not place:
        raise ValueError("빈 장소명은 사용할 수 없습니다.")
    if demo:
        if place not in SAMPLE_COORDS:
            raise ValueError(f"시연 모드 미지원 장소: {place}")
        return SAMPLE_COORDS[place]
    if not kakao_key:
        raise ValueError("실제 API 모드에는 Kakao 키가 필요합니다.")
    key = (kakao_key, place)
    if key not in _geo_cache:
        r = requests.get(KAKAO_URL, headers={"Authorization": f"KakaoAK {kakao_key}"},
                         params={"query": place, "size": 1}, timeout=10)
        r.raise_for_status()
        docs = r.json().get("documents", [])
        if not docs:
            raise ValueError(f"장소 검색 결과가 없습니다: {place}")
        _geo_cache[key] = (float(docs[0]["y"]), float(docs[0]["x"]))
    return _geo_cache[key]

def haversine_km(a, b):
    r = 6371
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2-lat1)/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 2*r*math.asin(min(1, math.sqrt(h)))

def estimate_minutes(a, b):
    distance = haversine_km(a, b)
    if distance < 0.05:
        return 0
    if distance < 1:
        return max(1, round(distance/4.5*60))
    return round(10 + distance*1.3/25*60)

def transit_minutes(a, b, odsay_key="", demo=False):
    if demo:
        return estimate_minutes(a, b)
    if not odsay_key:
        raise ValueError("실제 API 모드에는 ODsay 키가 필요합니다.")
    if haversine_km(a, b) < 0.05:
        return 0
    key = (odsay_key, a, b)
    if key in _time_cache:
        return _time_cache[key]
    # 카카오 검색, 무료 모드, 캐시 적중, 동일 지점에는 호출수를 더하지 않는다.
    # 오류 응답이 나와도 전송 시도는 집계한다 (공식 청구 건수와 다를 수 있음).
    record_odsay_request()
    r = requests.get(ODSAY_URL, params={"apiKey": odsay_key, "SX": a[1], "SY": a[0],
                    "EX": b[1], "EY": b[0], "OPT": 0}, timeout=20)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(f"ODsay 오류: {data['error']}")
    paths = data.get("result", {}).get("path", [])
    times = [int(p["info"]["totalTime"]) for p in paths if "totalTime" in p.get("info", {})]
    if not times:
        raise ValueError("ODsay에서 대중교통 경로를 찾지 못했습니다.")
    _time_cache[key] = min(times)
    return _time_cache[key]

def build_time_matrix(people, candidates, kakao_key="", odsay_key="", demo=False, coord_overrides=None):
    """원본 이동 시간 행렬. 지도 클릭으로 지정한 좌표만 검색 대신 사용한다.

    coord_overrides = {"people": {"팀원A": (위도, 경도)},
                       "candidates": {"신촌": (위도, 경도)}}
    API 호출 및 점수 계산 방식은 기존과 동일하다.
    """
    if not people or len(candidates) < 2 or len(set(candidates)) != len(candidates):
        raise ValueError("출발지와 서로 다른 후보 장소 2개 이상이 필요합니다.")
    overrides = coord_overrides or {}
    picked_people = overrides.get("people", {})
    picked_candidates = overrides.get("candidates", {})

    def resolved(place_name, picked):
        if picked is None:
            return get_coord(place_name, kakao_key, demo)
        if len(picked) != 2:
            raise ValueError(f"잘못된 좌표: {place_name}")
        lat, lon = map(float, picked)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"좌표 범위를 확인하세요: {place_name}")
        return (lat, lon)

    coords = {p: resolved(loc, picked_people.get(p)) for p, loc in people.items()}
    cand_coords = {c: resolved(c, picked_candidates.get(c)) for c in candidates}
    matrix = {c: {p: transit_minutes(coords[p], cand_coords[c], odsay_key, demo)
                  for p in people} for c in candidates}
    return matrix, coords, cand_coords

def score_candidates(matrix, alpha=1.0, beta=1.0):
    if alpha < 0 or beta < 0 or (alpha == 0 and beta == 0):
        raise ValueError("가중치는 음수가 아니어야 하며, 동시에 0일 수 없습니다.")
    rows = []
    for place, per_person in matrix.items():
        times = list(per_person.values())
        if not times:
            raise ValueError("인원별 이동 시간이 비어 있습니다.")
        total, dev = sum(times), max(times)-min(times)
        rows.append({"장소": place, "1인당 이동 시간": ", ".join(f"{p}: {t}분" for p,t in per_person.items()),
                     "총합(분)": total, "편차(분)": dev, "최대(분)": max(times),
                     "최종 점수": round(alpha*total+beta*dev, 1)})
    df = pd.DataFrame(rows).sort_values(["최종 점수", "총합(분)", "편차(분)", "장소"],
                                        kind="stable").reset_index(drop=True)
    df.insert(0, "순위", [f"{i+1}위" for i in range(len(df))])
    df["상태"] = ["추천" if i == 0 else "차선책" if i == 1 else "비추천" for i in range(len(df))]
    return df

def recommend_reason(df):
    best = df.iloc[0]
    return (f"총 이동 시간 {best['총합(분)']}분, 최대 이동 시간 차이 {best['편차(분)']}분. "
            "설정한 가중치에서 종합 점수가 가장 낮습니다.")
