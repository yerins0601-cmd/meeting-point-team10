"""V8 회귀 테스트: Streamlit 런타임이 없는 환경에서도 상태/계산 회귀를 확인."""
import runpy
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).parent


class FakeContext:
    def __init__(self, st): self.st = st
    def __enter__(self): return self.st
    def __exit__(self, *a): return False
    def __getattr__(self, name): return getattr(self.st, name)


class Stopped(Exception): pass
class Rerun(Exception): pass


class FakeStreamlit(types.ModuleType):
    def __init__(self):
        super().__init__('streamlit')
        self.session_state = {}
        self.secrets = {}
        self.sidebar = FakeContext(self)
        self.column_config = types.SimpleNamespace(NumberColumn=lambda **kw: kw)
        self.click = None
        self.messages = []
        self.rendered_people = []
        self.result_widgets = []
    def __getattr__(self, name):
        def f(*a, **k):
            self.messages.append((name, a, k))
        return f
    def columns(self, counts, **kwargs):
        return [FakeContext(self) for _ in (range(counts) if isinstance(counts, int) else counts)]
    def container(self, **kwargs): return FakeContext(self)
    def expander(self, *args, **kwargs): return FakeContext(self)
    def spinner(self, *args, **kwargs): return FakeContext(self)
    def markdown(self, body, **kwargs):
        if 'class="mp-person-h"' in body: self.rendered_people.append(body)
        if 'class="mp-top-card' in body: self.result_widgets.append(body)
        self.messages.append(('markdown', body, kwargs))
    def button(self, label, key=None, on_click=None, args=(), **kwargs):
        if (key or label) == self.click:
            if on_click: on_click(*args)
            return True
        return False
    def number_input(self, label, key=None, value=None, min_value=0, **kwargs):
        if key is None: return value if value is not None else min_value
        return self.session_state.setdefault(key, value if value is not None else min_value)
    def slider(self, label, _min, _max, key=None, **kwargs):
        return self.session_state.setdefault(key, _min)
    def toggle(self, label, key=None, **kwargs):
        return self.session_state.setdefault(key, False)
    def text_input(self, label, key=None, **kwargs):
        return self.session_state.setdefault(key, '')
    def checkbox(self, label, key=None, **kwargs):
        return self.session_state.setdefault(key, False) if key else False
    def selectbox(self, label, choices, key=None, **kwargs):
        return self.session_state.setdefault(key, None)
    def stop(self): raise Stopped
    def rerun(self): raise Rerun
    def error(self, message): self.messages.append(('error', message))
    def warning(self, message): self.messages.append(('warning', message))
    def info(self, message): self.messages.append(('info', message))


@pytest.fixture
def app(monkeypatch):
    st = FakeStreamlit()
    monkeypatch.setitem(sys.modules, 'streamlit', st)
    folium = types.ModuleType('streamlit_folium')
    folium.st_folium = lambda *a, **kw: {}
    monkeypatch.setitem(sys.modules, 'streamlit_folium', folium)
    monkeypatch.syspath_prepend(str(HERE))
    import station_catalog
    monkeypatch.setattr(station_catalog, 'load_catalog', lambda: [])
    def run():
        st.rendered_people = []
        st.result_widgets = []
        try: return runpy.run_path(str(HERE / 'app.py'))
        except (Stopped, Rerun): return None
    functions = run()
    return st, run, functions


def selected(st, n):
    for i in range(n):
        st.session_state[f'confirmed_station_{i}'] = {
            'name': f'출발지{i}', 'display': f'출발지{i}역 · 2호선',
            'coords': (37.5 + i*0.01, 127.0 + i*0.01),
            'source': '테스트',
        }
        st.session_state['picked_coords']['people'][f'팀원{chr(65+i)}'] = (37.5 + i*0.01, 127.0+i*0.01)


def two_candidates(st):
    st.session_state['candidate_entries'] = [
        {'label': '사당역', 'coords': (37.476,126.981), 'source':'검색'},
        {'label': '서울역', 'coords': (37.555,126.972), 'source':'검색'},
    ]


def test_four_people_calculate_back_change_only_c(app):
    st, run, funcs = app
    selected(st, 4)
    two_candidates(st)
    original_coords = st.session_state['confirmed_station_3']['coords']
    st.click = 'calculate_recommendation'
    run()
    assert st.session_state['page'] == 'results'
    assert st.session_state['saved_person_count'] == 4
    assert len(st.session_state['result']['people']) == 4
    st.click = None
    run()
    # 1124(2): 비교 카드 대신 큰 카드 위의 후보 선택 버튼 (후보 2곳)
    focus_widgets = [m for m in st.messages if m[0] == 'segmented_control' and m[2].get('key') == 'focus_place']
    assert focus_widgets and len(focus_widgets[-1][2]['options']) == 2
    assert any('최적' in m[1] for m in st.messages if m[0] == 'markdown')
    previous_key = st.session_state['person_count_widget_key']
    # 결과 화면에서는 위젯이 마운트 해제되어 사라지는 상황을 재현.
    st.session_state.pop(previous_key, None)
    st.click = 'back_to_all_inputs'
    run()
    st.click = None
    run()
    assert st.session_state['page'] == 'input'
    assert st.session_state['saved_person_count'] == 4
    assert st.session_state['person_count_widget_key'] != previous_key
    assert st.session_state[st.session_state['person_count_widget_key']] == 4
    assert len(st.rendered_people) == 4
    assert st.session_state['confirmed_station_3']['coords'] == original_coords
    assert len(st.session_state['candidate_entries']) == 2
    st.click = 'change_station_2'
    run()
    st.click = None
    run()
    assert st.session_state['saved_person_count'] == 4
    assert st.session_state['confirmed_station_2'] is None
    assert st.session_state['confirmed_station_3']['coords'] == original_coords
    assert st.session_state['confirmed_station_0'] is not None


def test_count_2_through_8_explicit_changes(app):
    st, run, funcs = app
    for n in range(2,9):
        key = st.session_state['person_count_widget_key']
        st.session_state[key] = n
        funcs['change_person_count']()
        run()
        assert st.session_state['saved_person_count'] == n
        assert len(st.rendered_people) == n


def test_count_decrease_clears_only_removed_entries(app):
    st, run, funcs = app
    selected(st, 4)
    st.session_state['saved_person_count'] = 4
    key=st.session_state['person_count_widget_key']
    st.session_state[key]=3
    funcs['change_person_count']()
    assert st.session_state['confirmed_station_0'] is not None
    assert st.session_state['confirmed_station_2'] is not None
    assert st.session_state['confirmed_station_3'] is None
    assert st.session_state['saved_person_count'] == 3


def test_automatic_district_top_three_without_http(app, monkeypatch):
    st, run, funcs = app
    selected(st, 4)
    st.session_state['candidate_entries'] = []
    from engine import requests
    monkeypatch.setattr(requests, 'get', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('network')))
    st.click = 'calculate_recommendation'
    run()
    assert st.session_state['page'] == 'results'
    assert st.session_state['result']['auto'] is True
    assert len(st.session_state['result']['matrix']) == 3
    assert len(st.session_state['result']['auto_candidates']) == 3


def test_direct_candidates_use_same_scoring_engine(app):
    st, run, funcs = app
    selected(st, 2)
    # 2명 명시 설정
    st.session_state['saved_person_count']=2
    st.session_state[st.session_state['person_count_widget_key']]=2
    two_candidates(st)
    st.click='calculate_recommendation'
    run()
    result=st.session_state['result']
    assert result['auto'] is False
    assert set(result['matrix']) == {'사당역', '서울역'}
    assert len(result['people']) == 2


def test_reset_after_result_clears_stored_places_and_keeps_apps_operational(app):
    st, run, funcs = app
    selected(st, 4)
    two_candidates(st)
    funcs['save_calculation_inputs'](4)
    st.session_state['page']='results'
    funcs['reset_all_inputs']()
    assert st.session_state['page']=='input'
    assert st.session_state['saved_person_count']==4
    assert st.session_state['candidate_entries']==[]
    assert 'last_calculation_inputs' not in st.session_state
    assert all(st.session_state[f'confirmed_station_{i}'] is None for i in range(8))


def test_existing_search_map_candidate_panel_available(app):
    st, run, funcs = app
    code = (HERE/'app.py').read_text(encoding='utf8')
    for feat in ['do_station_search','confirm_station','start_station_change','open_picker',
                 'do_candidate_search','add_searched_candidate','add_map_candidate_click',
                 'remove_candidate','clear_candidate_list','get_odsay_usage_snapshot',
                 'set_odsay_official_usage','make_result_map','make_picker_map',
                 'suggest_district_candidates','score_candidates','show_weight_experiment',
                 'DEV_PANEL_PASSWORD','st_folium','전체 입력 초기화']:
        assert feat in code, feat
    st.click = 'open_api_usage_button'
    run()
    assert st.session_state['show_api_usage'] is True
    st.click = None
    run()
    st.click = 'hide_api_usage'
    run()
    assert st.session_state['show_api_usage'] is False


def test_desktop_and_mobile_styles():
    css = (HERE/'ui_styles.css').read_text(encoding='utf8')
    assert '@media(max-width:730px)' in css
    assert ':focus-visible' in css
    assert 'min-height:44px' in css
    assert 'Pretendard' in css and 'Noto Sans KR' in css
    assert 'prefers-reduced-motion' in css


def test_weight_presets_drive_existing_sliders(app):
    st, run, funcs = app
    st.session_state['weight_preset'] = 'fair'
    funcs['apply_weight_preset']()
    assert (st.session_state['alpha_slider'], st.session_state['beta_slider']) == (0.5, 3.0)
    st.session_state['beta_slider'] = 1.7
    funcs['sync_preset_from_sliders']()
    assert st.session_state['weight_preset'] is None
    st.session_state['alpha_slider'], st.session_state['beta_slider'] = 1.0, 1.0
    funcs['sync_preset_from_sliders']()
    assert st.session_state['weight_preset'] == 'balanced'


def test_fun_preset_without_data(app, monkeypatch):
    import commercial
    st, run, funcs = app
    monkeypatch.setattr(commercial, 'load_metrics', lambda: {})
    st.session_state['weight_preset']='fun'
    funcs['apply_weight_preset']()
    assert st.session_state['commercial_mode'] is True
    assert (st.session_state['alpha_slider'],st.session_state['beta_slider']) == (1.0,1.0)
    selected(st, 4)
    st.click='calculate_recommendation'
    run()
    assert st.session_state['page']=='input'
    assert any(m[0]=='error' and '상권 데이터' in m[1] for m in st.messages)


def test_missing_origin_message_near_button(app):
    st, run, funcs = app
    selected(st, 2)
    st.click = 'calculate_recommendation'
    run()
    assert st.session_state['invalid_people'] == [2, 3]
    st.click = None
    run()
    bodies = [m[1] for m in st.messages if m[0] == 'markdown']
    assert any('팀원 C, 팀원 D' in b and 'mp-field-msg err' in b for b in bodies)


def test_names_show_in_results_share_and_missing_message(app):
    st, run, funcs = app
    selected(st, 3)
    st.session_state['person_name_0'] = '지수'
    st.click = 'calculate_recommendation'
    run()  # 4명 중 D 미입력
    st.click = None
    st.session_state['person_name_3'] = '민호'
    run()
    bodies = [m[1] for m in st.messages if m[0] == 'markdown']
    assert any('민호의 출발지를 아직' in b for b in bodies)
    st.session_state['saved_person_count'] = 3
    st.session_state[st.session_state['person_count_widget_key']] = 3
    two_candidates(st)
    st.click = 'calculate_recommendation'
    run()
    st.click = None
    st.messages.clear()
    run()
    share = [m[1][0] for m in st.messages if m[0] == 'code'][0]
    assert '지수 (출발지0역)' in share and '팀원 B (출발지1역)' in share
    assert 'https://map.kakao.com/link/to/' in share
    bars = [m[1] for m in st.messages if m[0] == 'markdown' and 'class="mp-bars"' in m[1]][0]
    assert '지수' in bars


def _three_candidates(st):
    st.session_state['candidate_entries'] = [
        {'label': '사당역', 'coords': (37.4766, 126.9816), 'source': '검색'},
        {'label': '서울역', 'coords': (37.5547, 126.9707), 'source': '검색'},
        {'label': '잠실역', 'coords': (37.51326, 127.10016), 'source': '검색'},
    ]


def test_choosing_second_candidate_changes_whole_result(app):
    st, run, funcs = app
    selected(st, 4)
    _three_candidates(st)
    st.click = 'calculate_recommendation'
    run()
    st.click = None
    run()
    ranked = [str(p) for p in funcs['score_candidates'](st.session_state['result']['matrix'], 1.0, 1.0)['장소']]
    assert st.session_state['focus_place'] == ranked[0]          # 기본은 1위
    st.session_state['focus_place'] = ranked[1]                    # 2위를 고름
    st.messages.clear()
    run()
    bodies = [m[1] for m in st.messages if m[0] == 'markdown']
    hero = [b for b in bodies if 'class="mp-result"' in b][0]
    assert '내가 고른 장소 · 추천 2위' in hero and ranked[1] in hero
    share = [m[1][0] for m in st.messages if m[0] == 'code'][0]
    assert share.startswith(f'[우리 어디서 만날까?] 약속 장소: {ranked[1]} (추천 2위)')
    assert f'2위 {ranked[1]}' in share and '← 선택' in share
    links = [m for m in st.messages if m[0] == 'link_button']
    from urllib.parse import quote
    assert any(quote(funcs['place_query'](ranked[1])) in m[1][1] for m in links)
    # 순위 자체는 그대로
    assert [str(p) for p in funcs['score_candidates'](st.session_state['result']['matrix'], 1.0, 1.0)['장소']] == ranked


def test_free_mode_uses_subway_graph_by_default(app):
    st, run, funcs = app
    selected(st, 2)
    st.session_state['saved_person_count'] = 2
    st.session_state[st.session_state['person_count_widget_key']] = 2
    two_candidates(st)
    st.click = 'calculate_recommendation'
    run()
    assert st.session_state['result']['mode'] == 'graph'
    assert st.session_state['result']['demo'] is True


def test_odsay_failure_falls_back_to_free_graph(app, monkeypatch):
    st, run, funcs = app
    selected(st, 2)
    st.session_state['saved_person_count'] = 2
    st.session_state[st.session_state['person_count_widget_key']] = 2
    two_candidates(st)
    st.secrets = {'ODSAY_API_KEY': 'dummy-key'}
    st.session_state['demo_switch'] = False
    import engine
    monkeypatch.setattr(engine, 'transit_minutes', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('ODsay 오류: 한도 초과')))
    st.click = 'calculate_recommendation'
    run()
    result = st.session_state['result']
    assert st.session_state['page'] == 'results'
    assert result['mode'] == 'graph' and '무료 노선도 계산으로 대신' in result['fallback_note']


def test_free_map_links(app):
    st, run, funcs = app
    links = funcs['map_links']('사당역 (2호선·4호선 · 서울 동작구)', (37.4766, 126.9816))
    from urllib.parse import quote
    assert links['kakao_route'] == f"https://map.kakao.com/link/to/{quote('사당역')},37.476600,126.981600"
    assert links['naver_place'].endswith(quote('사당역'))
    assert funcs['place_query']('서울 서초구 · 고속터미널역 (대표역)') == '고속터미널역'


def test_auto_candidates_from_full_station_list(monkeypatch):
    """내장 역 목록 전체에서 서로 1.5km 이상 떨어진 3곳을 고른다 (HTTP 없음)."""
    st = FakeStreamlit()
    monkeypatch.setitem(sys.modules, 'streamlit', st)
    folium = types.ModuleType('streamlit_folium')
    folium.st_folium = lambda *a, **kw: {}
    monkeypatch.setitem(sys.modules, 'streamlit_folium', folium)
    monkeypatch.syspath_prepend(str(HERE))
    import station_catalog
    station_catalog.load_catalog.cache_clear()
    rows = station_catalog.load_catalog()
    assert len(rows) >= 500
    monkeypatch.setattr(station_catalog, 'load_catalog', lambda: rows)
    try:
        funcs = runpy.run_path(str(HERE / 'app.py'))
    except (Stopped, Rerun):
        funcs = None
    from engine import requests as eng_requests, haversine_km
    monkeypatch.setattr(eng_requests, 'get', lambda *a, **k: (_ for _ in ()).throw(AssertionError('network')))
    origins = {'팀원A': (37.49799, 127.02791), '팀원B': (37.55764, 126.92668), '팀원C': (37.51326, 127.10016)}
    picks = funcs['suggest_station_candidates'](origins, 1.0, 1.0, top_k=3)
    assert len(picks) == 3 and len({p['label'] for p in picks}) == 3
    for i in range(3):
        for j in range(i + 1, 3):
            assert haversine_km(picks[i]['coords'], picks[j]['coords']) >= 1.5


def test_result_share_text_and_person_bars(app):
    st, run, funcs = app
    selected(st, 3)
    st.session_state['saved_person_count'] = 3
    st.session_state[st.session_state['person_count_widget_key']] = 3
    two_candidates(st)
    st.click = 'calculate_recommendation'
    run()
    st.click = None
    st.messages.clear()
    run()
    codes = [m[1][0] for m in st.messages if m[0] == 'code']
    assert codes and codes[0].startswith('[우리 어디서 만날까?]')
    assert '팀원 A (출발지0역)' in codes[0]
    bars = [m[1] for m in st.messages if m[0] == 'markdown' and 'class="mp-bars"' in m[1]]
    assert len(bars) == 1 and bars[0].count('class="mp-bar-row"') == 3


def test_station_search_confirm_and_change_preserves_other_people(app, monkeypatch):
    st, run, funcs = app
    from station_catalog import entry
    import station_catalog
    central = entry('중앙','안산선',37.31594,126.83857)
    monkeypatch.setattr(station_catalog, 'search_places', lambda query: [central])
    st.session_state['station_query_0'] = '중앙역'
    # runpy'd do_station_search uses imported search_places; supply hits directly after search
    funcs['do_station_search'](0)
    # Local fallback/network dependent in other implementations; supply the known hit deterministically
    st.session_state['station_results_0'] = [central]
    st.session_state['station_selected_0'] = 0
    funcs['confirm_station'](0)
    assert st.session_state['confirmed_station_0']['name'] == central['label']
    assert '4호선' in st.session_state['confirmed_station_0']['display']
    assert st.session_state['picked_coords']['people']['팀원A'] == (37.31594,126.83857)
    selected(st, 4)
    old_b = st.session_state['confirmed_station_1'].copy()
    funcs['start_station_change'](0)
    assert st.session_state['confirmed_station_0'] is None
    assert st.session_state['confirmed_station_1'] == old_b


def test_candidate_add_remove_clear_and_duplicate(app):
    st, run, funcs = app
    funcs['add_candidate']('사당역', (37.4766,126.9816), '검색')
    assert len(st.session_state['candidate_entries']) == 1
    funcs['add_candidate']('사당역', (37.4766,126.9816), '검색')
    assert len(st.session_state['candidate_entries']) == 1
    funcs['add_candidate']('강남역', (37.498,127.028), '검색')
    assert len(st.session_state['candidate_entries']) == 2
    funcs['remove_candidate'](0)
    assert len(st.session_state['candidate_entries']) == 1
    funcs['clear_candidate_list']()
    assert len(st.session_state['candidate_entries']) == 0


def test_api_mode_path_without_calling_live_service(app, monkeypatch):
    st, run, funcs = app
    selected(st, 4)
    two_candidates(st)
    st.session_state['demo_switch'] = False
    st.secrets = {'KAKAO_REST_KEY':'dummy-key', 'ODSAY_API_KEY':'dummy-key'}
    import engine
    seen = []
    def fake_transit(a,b,odsay_key='',demo=False):
        seen.append((a,b,odsay_key,demo))
        return 25
    monkeypatch.setattr(engine, 'transit_minutes', fake_transit)
    st.click = 'calculate_recommendation'
    run()
    assert st.session_state['page'] == 'results'
    assert st.session_state['result']['demo'] is False
    assert len(seen) == 8  # 4 people × 2 manual candidates
    assert all(key == 'dummy-key' and not demo for _,_,key,demo in seen)


def test_settings_remain_when_returning_from_results(app):
    st, run, funcs = app
    selected(st, 4)
    two_candidates(st)
    st.session_state['alpha_slider']=1.8
    st.session_state['beta_slider']=2.0
    st.click='calculate_recommendation'
    run()
    st.click='back_to_all_inputs'
    run()
    st.click=None
    run()
    assert st.session_state['alpha_slider']==1.8
    assert st.session_state['beta_slider']==2.0
    assert st.session_state['saved_person_count']==4
