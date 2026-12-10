import ast
from pathlib import Path
from unittest.mock import patch

import station_catalog as c
from engine import build_time_matrix, score_candidates, get_odsay_usage_snapshot
from map_utils import make_result_map


def test_central_station_ansan_shows_lines():
    sample = c.entry('중앙', '안산선', 37.31594, 126.83857)
    assert sample['label'] == '중앙역 (4호선·수인분당선 · 경기 안산시)'


def test_station_markdown_parsing():
    text = '''역명 | 노선 | 위도 | 경도 | 최초 관측 | 최종 관측
    --- | --- | --- | --- | --- | ---
    중앙 | 안산선 | 37.31594 | 126.83857 | 20150101 | 20260630
    강남 | 2호선 | 37.49799 | 127.02791 | 20150101 | 20260630
    '''
    rows = c.parse_station_markdown(text)
    assert len(rows) == 2
    assert rows[0]['name'] == '중앙역'
    assert '4호선·수인분당선' in rows[0]['label']


def test_local_search_with_sample_online():
    rows = [c.entry('중앙', '안산선', 37.31594, 126.83857),
            c.entry('중앙보훈병원', '9호선', 37.52919, 127.14874)]
    with patch.object(c, 'load_catalog', return_value=rows):
        matches = c.search_local('중앙역')
    assert matches[0]['name'] == '중앙역'
    assert len(matches) >= 1


def test_same_station_name_disambiguation():
    rows = [c.entry('양평', '5호선', 37.52549, 126.88629, '서울 영등포구'),
            c.entry('양평', '중앙선', 37.49293, 127.49183, '경기 양평군')]
    with patch.object(c, 'load_catalog', return_value=rows):
        matches = c.search_local('양평')
    assert len(matches) == 2
    assert matches[0]['label'] != matches[1]['label']


def test_existing_engine_unchanged_and_demo_arbitrary_coords():
    people = {'팀원A': '중앙역 (4호선)', '팀원B': '강남역 (2호선)'}
    candidates = ['사당역 (2호선)', '홍대입구역 (2호선)']
    coords = {'people': {'팀원A': (37.31594, 126.83857),
                         '팀원B': (37.49799, 127.02791)},
              'candidates': {'사당역 (2호선)': (37.4766, 126.9816),
                             '홍대입구역 (2호선)': (37.55764, 126.92668)}}
    with patch('engine.requests.get', side_effect=AssertionError('API 호출 금지')):
        matrix, origins, dests = build_time_matrix(people, candidates,
                                                    demo=True, coord_overrides=coords)
    rank = score_candidates(matrix, alpha=1.0, beta=1.0)
    assert len(rank) == 2
    assert all(v >= 0 for row in matrix.values() for v in row.values())
    assert '최종 점수' in rank
    m = make_result_map(people, origins, dests, str(rank.iloc[0]['장소']))
    html = m.get_root().render()
    assert 'OpenStreetMap' in html
    assert '직선' in html


def test_app_layout_and_meter_available():
    code = Path(__file__).with_name('app.py').read_text(encoding='utf8')
    ast.parse(code)
    assert 'API 사용량 보기' in code
    assert 'st_folium' in code
    # 1123 개편: 이모지 대신 벡터 아이콘(:material/…:) + 잘리지 않는 버튼 문구
    assert '"검색"' in code and '"지도에서 고르기"' in code
    assert ':material/search:' in code and ':material/map:' in code
    assert '🔎' not in code and '🗺️' not in code
    assert '후보 장소로 추가' in code
    assert 'confirm_station' in code
    # 검색 결과를 고르면 바로 확정/추가된다
    assert 'on_change=confirm_station' in code
    assert 'on_change=add_searched_candidate' in code
    assert 'show_api_usage\", use_container_width' not in code


def test_offline_fallback_includes_central_station():
    import requests
    c.load_catalog.cache_clear()
    with patch.object(c.requests, 'get', side_effect=requests.RequestException('network unavailable')):
        rows = c.load_catalog()
    hits = [x for x in rows if x['name'] == '중앙역']
    assert hits
    assert '4호선' in hits[0]['label']
    c.load_catalog.cache_clear()


def test_subway_graph_beats_straight_line_on_known_routes():
    """1124(2): 노선도 계산이 한 노선으로 가는 먼 구간을 직선 추정보다 현실적으로 짧게 본다."""
    import transit_graph as tg
    from engine import estimate_minutes
    sadang, nowon = (37.4766, 126.9816), (37.6551, 127.0615)
    seoul, suwon = (37.5547, 126.9707), (37.26563, 127.00008)
    assert tg.available()
    g1 = tg.travel_minutes(sadang, nowon, fallback=estimate_minutes)
    g2 = tg.travel_minutes(seoul, suwon, fallback=estimate_minutes)
    assert 40 <= g1 <= 60 and g1 < estimate_minutes(sadang, nowon)   # 4호선 한 번에
    assert 50 <= g2 <= 75 and g2 < estimate_minutes(seoul, suwon)     # 1호선 한 번에
    # 지하철에서 먼 곳(바다 위)은 직선 추정으로 대체
    far = (37.0, 126.0)
    assert tg.travel_minutes(far, sadang, fallback=estimate_minutes) == estimate_minutes(far, sadang)


def test_bundled_station_list_works_offline():
    """1124: 내장 station_coords.csv만으로 수백 개 역 검색 (네트워크 차단 상태)."""
    import requests
    c.load_catalog.cache_clear()
    with patch.object(c.requests, 'get', side_effect=requests.RequestException('network unavailable')):
        rows = c.load_catalog()
        hits = c.search_local('고속터미널')
    c.load_catalog.cache_clear()
    assert len(rows) >= 500
    assert hits and hits[0]['name'] == '고속터미널역'


def test_markdown_rows_with_leading_pipe_are_parsed():
    text = '| 역명 | 노선 | 위도 | 경도 | 최초 관측 | 최종 관측 |\n|---|---|---|---|---|---|\n| 강남 | 2호선 | 37.49799 | 127.02791 | 20150101 | 20260630 |'
    rows = c.parse_station_markdown(text)
    assert len(rows) == 1 and rows[0]['name'] == '강남역'


def test_search_no_network_when_in_local_catalog():
    matches = [c.entry('중앙', '안산선', 37.31594, 126.83857)]
    with patch.object(c, 'search_local', return_value=matches), patch.object(c, 'search_other_place') as remote:
        hits = c.search_places('중앙역')
    assert hits == matches
    remote.assert_not_called()
