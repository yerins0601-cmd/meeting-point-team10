"""무료 수도권 철도역/장소 검색 도우미.

- 공개 역사 좌표 자료를 앱 서버 실행 중 캐시해서 역 이름을 로컬에서 검색한다.
- 일반 장소 또는 자료 밖 역은 Nominatim을 '검색 버튼 클릭 시'에만 조회한다.
- ODsay/Kakao API를 호출하지 않는다.

공개 역명/좌표 자료: https://github.com/daehyub71/seoul-subway-insight/blob/main/docs/STATION_COORDS.md
원래 자료: 서울시 역사마스터 (2026년 6월 기준). 운영 노선은 최신 지도와 다를 수 있음.
"""
import csv
import re
import threading
import time
from functools import lru_cache
from pathlib import Path

import requests

# 1124: 역 목록을 앱 폴더에 내장 (station_coords.csv, 위 공개 자료를 변환). 첫 검색이 빠르고 오프라인에서도 동작.
BUNDLED_CSV = Path(__file__).with_name("station_coords.csv")
STATION_DOC_URL = (
    "https://raw.githubusercontent.com/daehyub71/seoul-subway-insight/"
    "main/docs/STATION_COORDS.md"
)
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
UA = "MeetingPointTeam10/2.0 (https://github.com/yerins0601-cmd/meeting-point-team10)"

# 온라인 역 마스터를 읽을 수 없는 경우에도 대표 역 검색·개발 시연이 가능하도록 둔 소형 목록.
# (역명, 노선, 위도, 경도, 지역)
FALLBACK_STATIONS = [
    ("중앙", "4호선·수인분당선", 37.31594, 126.83857, "경기 안산시"),
    ("강남", "2호선·신분당선", 37.49799, 127.02791, "서울 강남구"),
    ("홍대입구", "2호선·경의중앙선·공항철도", 37.55764, 126.92668, "서울 마포구"),
    ("서울", "1호선·4호선·경의중앙선·공항철도", 37.5547, 126.9707, "서울 중구"),
    ("잠실", "2호선·8호선", 37.51326, 127.10016, "서울 송파구"),
    ("사당", "2호선·4호선", 37.4766, 126.9816, "서울 동작구"),
    ("신촌", "2호선", 37.5551, 126.9369, "서울 서대문구"),
    ("이태원", "6호선", 37.53449, 126.99430, "서울 용산구"),
    ("서울대입구", "2호선", 37.4812, 126.9527, "서울 관악구"),
    ("합정", "2호선·6호선", 37.54946, 126.91381, "서울 마포구"),
    ("건대입구", "2호선·7호선", 37.54037, 127.06919, "서울 광진구"),
    ("왕십리", "2호선·5호선·경의중앙선·수인분당선", 37.5612, 127.0371, "서울 성동구"),
    ("종로3가", "1호선·3호선·5호선", 37.57160, 126.99179, "서울 종로구"),
    ("신도림", "1호선·2호선", 37.50889, 126.89129, "서울 구로구"),
    ("양평", "5호선", 37.52549, 126.88629, "서울 영등포구"),
    ("양평", "경의중앙선", 37.49293, 127.49183, "경기 양평군"),
    ("안산", "4호선·수인분당선", 37.32703, 126.78883, "경기 안산시"),
    ("고잔", "4호선·수인분당선", 37.31678, 126.82314, "경기 안산시"),
    ("한대앞", "4호선·수인분당선", 37.30969, 126.85344, "경기 안산시"),
    ("상록수", "4호선", 37.30283, 126.86649, "경기 안산시"),
    ("초지", "4호선·수인분당선·서해선", 37.32065, 126.80591, "경기 안산시"),
    ("정왕", "4호선·수인분당선", 37.35173, 126.74299, "경기 시흥시"),
    ("수원", "1호선·수인분당선", 37.26563, 127.00008, "경기 수원시"),
    ("부평", "1호선·인천1호선", 37.48962, 126.72436, "인천 부평구"),
    ("인천", "1호선·수인분당선", 37.47608, 126.6168, "인천 중구"),
    ("판교", "신분당선·경강선", 37.39476, 127.11122, "경기 성남시"),
    ("정자", "신분당선·수인분당선", 37.36599, 127.10807, "경기 성남시"),
    ("광명", "KTX", 37.41618, 126.88447, "경기 광명시"),
    ("부천시청", "7호선", 37.50475, 126.76371, "경기 부천시"),
]

_LINE_ALIASES = {
    "안산선": "4호선", "과천선": "4호선", "일산선": "3호선",
    "수인선": "수인분당선", "분당선": "수인분당선", "경의선": "경의중앙선",
    "중앙선": "경의중앙선", "경인선": "1호선", "경부선": "1호선",
    "9호선2~3단계": "9호선", "공항철도 1호선": "공항철도",
}
_REGION_OVERRIDES = {
    "중앙": "경기 안산시", "고잔": "경기 안산시", "한대앞": "경기 안산시",
    "초지": "경기 안산시", "안산": "경기 안산시", "신도림": "서울 구로구",
    "강남": "서울 강남구", "홍대입구": "서울 마포구", "잠실": "서울 송파구",
}


def clean_station_name(name):
    """역/공백 후행만 정리한다. '중앙보훈병원' 등을 자르지 않는다."""
    name = str(name).strip()
    if name.endswith("역"):
        return name[:-1]
    return name


def show_lines(raw):
    """옛 운영 노선 표기를 가능한 범위에서 현행 노선명으로 바꾼다."""
    items = []
    for raw_part in str(raw).split("·"):
        line = _LINE_ALIASES.get(raw_part.strip(), raw_part.strip())
        for part in line.split("·"):
            if part and part not in items:
                items.append(part)
    return "·".join(items) or "노선 미확인"


def entry(name, line, lat, lon, region="", source="철도역 좌표 목록"):
    station = clean_station_name(name)
    display = f"{station}역"
    if station == "중앙" and 37.2 < float(lat) < 37.4:
        line = "4호선·수인분당선"
        region = "경기 안산시"
    else:
        line = show_lines(line)
    region = region or _REGION_OVERRIDES.get(station, "")
    suffix = f" · {region}" if region else ""
    return {
        "name": display,
        "label": f"{display} ({line}{suffix})",
        "line": line,
        "region": region,
        "lat": float(lat), "lon": float(lon),
        "source": source,
    }


def parse_station_markdown(md):
    """공개 역 좌표표의 (역명|노선|위도|경도|...) 행만 읽는다."""
    rows = []
    for raw_line in md.splitlines():
        # '| 강남 | 2호선 | …' 처럼 앞뒤에 | 가 붙은 표 행도 읽는다 (예전에는 첫 칸이 빈 문자열이라 전부 버려졌음)
        cells = [part.strip() for part in raw_line.strip().strip("|").split("|")]
        if len(cells) < 6:  # 표는 6열 이상
            continue
        name, line = cells[:2]
        if name in {"역명", "---", ""} or line in {"노선", "---", ""}:
            continue
        try:
            lat, lon = float(cells[2]), float(cells[3])
        except (ValueError, TypeError):
            continue
        if 33 <= lat <= 39 and 124 <= lon <= 132:
            rows.append(entry(name, line, lat, lon))
    return rows


def load_bundled_stations():
    """앱 폴더에 함께 넣은 역 좌표 목록 (서울시 역사마스터 기반 공개 자료, 537역). 인터넷 불필요."""
    if not BUNDLED_CSV.exists():
        return []
    rows = []
    with BUNDLED_CSV.open(encoding="utf-8", newline="") as f:
        for rec in csv.DictReader(f):
            try:
                rows.append(entry(rec["name"], rec["line"], float(rec["lat"]), float(rec["lon"]),
                                  source="내장 수도권 역 목록"))
            except (KeyError, ValueError):
                continue
    return rows


@lru_cache(maxsize=1)
def load_catalog():
    """내장 역 목록을 먼저 쓰고, 없을 때만 원격 마스터를, 그것도 안 되면 기본 역을 사용한다."""
    fallback = [entry(*record, source="기본 오프라인 역 목록") for record in FALLBACK_STATIONS]
    online = load_bundled_stations()
    if not online:
        try:
            r = requests.get(STATION_DOC_URL, headers={"User-Agent": UA}, timeout=8)
            r.raise_for_status()
            online = parse_station_markdown(r.text)
        except requests.RequestException:
            online = []
    # 검증된 주요 역을 추가/보정한다 (원격 자료에 없는 노선도 보완).
    merged = {}
    for hit in online + fallback:
        key = (hit["name"], round(hit["lat"], 2), round(hit["lon"], 2))
        merged[key] = hit
    # 온라인 표 좌표가 소수점 오차로 근접한 중복을 만들지 않도록 인접역명/좌표로 재정리
    unique = {}
    for hit in merged.values():
        key = (hit["name"], round(hit["lat"], 2), round(hit["lon"], 2))
        # 기본 역 정보를 우선하도록 online 이후 fallback 순으로 추가한 상태
        unique[key] = hit
    return sorted(unique.values(), key=lambda h: (h["name"], h["label"]))


def search_local(keyword, limit=30):
    query = re.sub(r"\s+", "", clean_station_name(keyword))
    if not query:
        return []
    matched = []
    for hit in load_catalog():
        name = clean_station_name(hit["name"])
        compact = name.replace(" ", "")
        if query in compact or query in hit["line"].replace(" ", ""):
            rank = (0 if compact == query else 1 if compact.startswith(query) else 2)
            matched.append((rank, len(compact), hit))
    return [item[2] for item in sorted(matched, key=lambda item: item[:2])[:limit]]


_NOMINATIM_LOCK = threading.RLock()
_NOMINATIM_LAST = 0.0


@lru_cache(maxsize=256)
def search_other_place(keyword):
    """결과가 없을 때만 명시적 검색에 의해 Nominatim 요청. 자동완성 X."""
    global _NOMINATIM_LAST
    keyword = keyword.strip()
    if len(keyword) < 2:
        return []
    with _NOMINATIM_LOCK:
        remaining = 1.1 - (time.monotonic() - _NOMINATIM_LAST)
        if remaining > 0:
            time.sleep(remaining)
        _NOMINATIM_LAST = time.monotonic()
        resp = requests.get(
            NOMINATIM_URL,
            params={"q": f"{keyword}, 대한민국", "format": "jsonv2", "limit": 6,
                    "countrycodes": "kr", "accept-language": "ko"},
            headers={"User-Agent": UA}, timeout=12,
        )
        resp.raise_for_status()
    found = []
    for record in resp.json():
        try:
            lat, lon = float(record["lat"]), float(record["lon"])
        except (KeyError, ValueError, TypeError):
            continue
        if 33 <= lat <= 39 and 124 <= lon <= 132:
            full = record.get("display_name", "").strip()
            name = full.split(",")[0].strip() or keyword
            found.append({
                "name": name, "label": f"{name} (일반 장소 · {full})",
                "line": "노선 미확인", "region": "", "lat": lat, "lon": lon,
                "source": "OpenStreetMap 장소 검색",
            })
    return found


def search_places(keyword, allow_fallback=True):
    """역을 우선 검색하고 역 목록에 없을 때만 일반 장소 검색."""
    keyword = str(keyword).strip()
    if len(keyword) < 2:
        raise ValueError("검색어를 두 글자 이상 입력해 주세요. 예: 중앙역")
    matches = search_local(keyword)
    if matches:
        return matches
    return search_other_place(keyword) if allow_fallback else []
