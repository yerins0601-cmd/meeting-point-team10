"""무료 노선도 기반 이동 시간 계산 (API 키·인터넷 불필요).

subway_graph.json: OpenStreetMap 수도권 전철 노선에서 역 순서만 뽑은 연결표 (© OpenStreetMap contributors, ODbL)
  - 역 사이 시간: 정차 + 거리 기반 (2호선 순환 약 88분에 맞춤)
이동 시간 = 출발지→역 걷기 + 첫 대기 + 열차(역 사이 시간 합) + 환승마다 고정 시간 + 역→도착지 걷기
지하철역에서 너무 먼 곳은 기존 직선거리 추정(engine.estimate_minutes)으로 대체한다.

실제 시간표(급행 배차, 막차, 환승 통로 길이, 지연)는 반영하지 않는 추정치다.
"""
import heapq
import json
import math
from functools import lru_cache
from pathlib import Path

GRAPH_PATH = Path(__file__).with_name("subway_graph.json")

WAIT_MIN = 4.0          # 처음 탈 때 평균 대기
TRANSFER_MIN = 5.0      # 노선을 갈아탈 때 (걷기 + 대기)
WALK_KMH = 4.5
WALK_DETOUR = 1.25      # 걷는 길은 직선보다 25% 돌아간다고 가정
ACCESS_KM = 1.2         # 이 거리 안의 역들을 출발/도착 후보로
ACCESS_MAX_KM = 3.0     # 가장 가까운 역이 이보다 멀면 노선도 계산 포기 → 직선 추정
ACCESS_TOP = 4


def _hav(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(min(1, math.sqrt(h)))


def walk_minutes(km):
    return km * WALK_DETOUR / WALK_KMH * 60


@lru_cache(maxsize=1)
def load_graph():
    """{'stations': {id: (name, lat, lon)}, 'adj': {(sid, line): [((sid2, line), min)]}, 'lines_at': {sid: set}}"""
    if not GRAPH_PATH.exists():
        return None
    raw = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
    stations = {sid: (name, lat, lon) for sid, name, lat, lon in raw["stations"]}
    adj, lines_at = {}, {}
    for a, b, line, minutes in raw["edges"]:
        adj.setdefault((a, line), []).append(((b, line), float(minutes)))
        lines_at.setdefault(a, set()).add(line)
        lines_at.setdefault(b, set()).add(line)
    return {"stations": stations, "adj": adj, "lines_at": lines_at}


def available():
    g = load_graph()
    return bool(g and g["adj"])


@lru_cache(maxsize=1)
def _station_array():
    g = load_graph()
    if not g:
        return ()
    return tuple((sid, lat, lon) for sid, (_n, lat, lon) in g["stations"].items() if sid in g["lines_at"])


@lru_cache(maxsize=4096)
def _access_cached(lat, lon):
    pts = _station_array()
    if not pts:
        return ()
    coslat = math.cos(math.radians(lat))
    # 빠른 평면 근사로 후보를 좁힌 뒤 정확한 거리로 다시 잰다
    rough = sorted(
        ((((plat - lat) * 111.0) ** 2 + ((plon - lon) * 111.0 * coslat) ** 2, sid, plat, plon) for sid, plat, plon in pts)
    )[:12]
    near = sorted((_hav((lat, lon), (plat, plon)), sid) for _d2, sid, plat, plon in rough)
    if not near or near[0][0] > ACCESS_MAX_KM:
        return ()
    picked = [(sid, walk_minutes(d)) for d, sid in near[:ACCESS_TOP] if d <= ACCESS_KM]
    return tuple(picked or [(near[0][1], walk_minutes(near[0][0]))])


def access_stations(point, graph=None):
    """point 주변에서 타고 내릴 역 [(sid, 걷는 분)]. 너무 멀면 빈 목록."""
    return list(_access_cached(round(float(point[0]), 6), round(float(point[1]), 6)))


def minutes_from(point):
    """출발 지점에서 모든 역까지 최소 소요(분) {sid: 분}. 노선도 밖이면 None."""
    g = load_graph()
    starts = access_stations(point, g)
    if not g or not starts:
        return None
    best_state = {}
    heap = []
    for sid, walk in starts:
        for line in g["lines_at"].get(sid, ()):
            cost = walk + WAIT_MIN
            if cost < best_state.get((sid, line), 1e18):
                best_state[(sid, line)] = cost
                heapq.heappush(heap, (cost, sid, line))
    arrive = {}
    while heap:
        cost, sid, line = heapq.heappop(heap)
        if cost > best_state.get((sid, line), 1e18):
            continue
        if cost < arrive.get(sid, 1e18):
            arrive[sid] = cost
        for (nsid, nline), m in g["adj"].get((sid, line), ()):
            nc = cost + m
            if nc < best_state.get((nsid, nline), 1e18):
                best_state[(nsid, nline)] = nc
                heapq.heappush(heap, (nc, nsid, nline))
        for other in g["lines_at"].get(sid, ()):
            if other == line:
                continue
            nc = cost + TRANSFER_MIN
            if nc < best_state.get((sid, other), 1e18):
                best_state[(sid, other)] = nc
                heapq.heappush(heap, (nc, sid, other))
    return arrive


def travel_minutes(origin, dest, arrive=None, fallback=None):
    """origin→dest 예상 분 (정수). arrive는 minutes_from(origin) 결과를 재사용할 때 넘긴다."""
    straight = _hav(origin, dest)
    if straight < 0.05:
        return 0
    walk_only = walk_minutes(straight)
    if arrive is None:
        arrive = minutes_from(origin)
    exits = access_stations(dest) if arrive is not None else []
    if arrive is None or not exits:
        return fallback(origin, dest) if fallback else round(walk_only)
    ride = min((arrive[sid] + walk for sid, walk in exits if sid in arrive), default=None)
    if ride is None:
        return fallback(origin, dest) if fallback else round(walk_only)
    return max(1, round(min(ride, walk_only)))


def build_matrix(people_coords, cand_coords, fallback=None):
    """{후보: {팀원: 분}} — 팀원마다 한 번만 최단거리 계산."""
    matrix = {c: {} for c in cand_coords}
    for person, origin in people_coords.items():
        arrive = minutes_from(origin)
        for cand, dest in cand_coords.items():
            matrix[cand][person] = travel_minutes(origin, dest, arrive, fallback)
    return matrix
