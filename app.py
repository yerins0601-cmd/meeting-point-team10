"""우리 어디서 만날까? · 1123 UI/UX 개편 (v8 기반).

v8의 검색·지도·구별 대표역·계산/ODsay 사용량 기능과 세션 상태 구조는 그대로 두고
화면 구성과 입력 흐름만 다시 설계했다.

- 검색어 입력 후 Enter로 바로 검색, 검색 결과를 고르면 바로 확정 (확정 버튼 단계 제거)
- 팀원마다 고유색 배지 (입력 카드 · 지도 마커 · 결과 그래프에서 같은 색)
- α/β 대신 '이동 효율 / 균형 / 공정성' 기준 선택 (세부 슬라이더는 사이드바에 유지)
- 결과: 추천 장소 + 핵심 수치, 팀원별 이동 시간 막대, 지도, 순위 비교, 단톡방 공유 문구

1124 (모두 무료, API 키 없음):
- 팀원 이름 입력 (결과·지도·공유 문구에 표시, persist_state로 화면 이동 후에도 유지)
- 카카오맵 길찾기 / 네이버지도 / 주변 맛집 공개 링크
- 자동 추천 후보를 구별 대표역 44곳 → 내장 수도권 역 537곳으로 확대
- 역 목록 내장(station_coords.csv): 첫 검색이 빠르고 인터넷 없이도 역 검색
"""
import os
import re
from copy import deepcopy
from html import escape
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

from engine import (
    build_time_matrix, score_candidates, estimate_minutes,
    haversine_km, get_odsay_usage_snapshot, set_odsay_official_usage,
)
from map_utils import make_picker_map, make_result_map, person_color
import transit_graph as tg
import commercial
from station_catalog import search_places, load_catalog

st.set_page_config(
    page_title="우리 어디서 만날까? | 모임 장소 추천",
    page_icon=":material/location_on:",
    layout="wide",
    initial_sidebar_state="auto",
)

# 스타일은 별도 파일에 분리하여 안전하게 관리합니다.
_css_path = Path(__file__).with_name("ui_styles.css")
st.markdown(f"<style>{_css_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)

# Streamlit 기본 <html lang="en"> 때문에 크롬이 '영어 페이지'로 보고 한국어를 엉뚱하게 자동 번역하는 문제 방지
st.html(
    "<script>(function(){var d=document,h=d.documentElement;h.setAttribute('lang','ko');"
    "h.setAttribute('translate','no');h.classList.add('notranslate');"
    "if(!d.querySelector('meta[name=google][content=notranslate]')){var m=d.createElement('meta');"
    "m.name='google';m.content='notranslate';d.head.appendChild(m);}"
    "d.title='우리 어디서 만날까? | 모임 장소 추천';})();</script>",
    unsafe_allow_javascript=True,
)


# ── 아이콘 (Lucide 계열 SVG, 글자 옆 장식용이라 aria-hidden) ─────────────────────
def _svg(paths, fill="none"):
    return (f'<svg viewBox="0 0 24 24" fill="{fill}" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths}</svg>')


ICON_PIN = _svg('<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/>'
                '<circle cx="12" cy="10" r="3"/>')
ICON_CHECK = _svg('<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>')
ICON_ALERT = _svg('<circle cx="12" cy="12" r="10"/><line x1="12" x2="12" y1="8" y2="12"/><line x1="12" x2="12.01" y1="16" y2="16"/>')
ICON_SPARK = _svg('<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5'
                  'l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964'
                  'L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>')
ICON_STAR = _svg('<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 '
                 '.294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428'
                 'a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879'
                 'L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z"/>', fill="currentColor")
ICON_INFO = _svg('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>')

# 추천 기준 프리셋 → 기존 α(효율성)·β(공정성) 가중치. 점수식은 engine.py 그대로.
WEIGHT_PRESETS = {
    "fast": {"label": "이동 효율", "weights": (1.0, 0.0),
             "help": "모두의 이동 시간 합이 가장 짧은 곳"},
    "balanced": {"label": "균형", "weights": (1.0, 1.0),
                 "help": "이동 시간 합과 사람 간 차이를 함께 고려"},
    "fair": {"label": "공정성", "weights": (0.5, 3.0),
             "help": "가장 먼 사람과 가장 가까운 사람의 차이가 작은 곳"},
    "fun": {"label": "놀기 좋은 곳", "weights": (1.0, 1.0),
            "help": "이동 부담이 비슷한 역 중 주변 음식점·카페·여가·쇼핑시설이 풍부한 곳을 추천"},
}


def person_letter(i):
    return chr(65 + i)


def display_name(i):
    """팀원 이름(입력했다면) 또는 '팀원 A' 같은 기본 이름."""
    raw = str(st.session_state.get(f"person_name_{i}", "") or "").strip()
    return raw if raw else f"팀원 {person_letter(i)}"


def place_query(label):
    """'사당역 (2호선·4호선 · 서울 동작구)', '서울 서초구 · 고속터미널역 (대표역)' → 지도 검색어 '사당역'."""
    text = re.sub(r"\s*\([^)]*\)", "", str(label)).strip()
    if " · " in text:
        text = text.split(" · ")[-1].strip()
    return text.replace(",", " ") or str(label)


def map_links(label, coords):
    """API 키·가입 없이 쓰는 카카오맵/네이버지도 공개 링크."""
    name = place_query(label)
    lat, lon = coords
    return {
        "kakao_route": f"https://map.kakao.com/link/to/{quote(name)},{lat:.6f},{lon:.6f}",
        "kakao_map": f"https://map.kakao.com/link/map/{quote(name)},{lat:.6f},{lon:.6f}",
        "naver_place": f"https://map.naver.com/p/search/{quote(name)}",
        "naver_food": f"https://map.naver.com/p/search/{quote(name + ' 맛집')}",
    }


def avatar(i, small=False):
    bg, fg = person_color(i)
    cls = "mp-avatar sm" if small else "mp-avatar"
    return f'<span class="{cls}" style="--c:{bg};--t:{fg}" aria-hidden="true">{person_letter(i)}</span>'


def render_header(is_result=False):
    fun = (bool(st.session_state.get("result", {}).get("commercial")) if is_result
           else bool(st.session_state.get("commercial_mode")))
    demo_on = use_free_mode() or fun
    mode_cls = "mp-mode-pill" if demo_on else "mp-mode-pill api"
    mode_txt = "무료 노선도 계산" if demo_on else "ODsay 대중교통"
    first = "done" if is_result else "on"
    second = "on" if is_result else ""
    current = ' aria-current="step"' if is_result else ""
    st.markdown(
        '<div class="mp-hero">'
        '<div class="mp-brand">'
        f'<span class="mp-mark">{ICON_PIN}</span>'
        '<span class="mp-app-name">우리 어디서 만날까?</span>'
        f'<span class="{mode_cls}" title="왼쪽 설정 메뉴에서 바꿀 수 있어요"><span class="dot"></span>{mode_txt}</span>'
        '</div>'
        '<ol class="mp-stepper" aria-label="진행 단계">'
        f'<li class="{first}"><span class="n">1</span>출발지 입력</li>'
        '<li aria-hidden="true"><span class="bar"></span></li>'
        f'<li class="{second}"{current}><span class="n">2</span>추천 결과</li>'
        '</ol></div>',
        unsafe_allow_html=True,
    )


def render_section(title, subtitle="", aside=""):
    st.markdown(
        '<div class="mp-section"><div class="mp-section-row">'
        f'<div class="mp-section-title" role="heading" aria-level="2">{escape(title)}</div>{aside}</div>'
        + (f'<div class="mp-section-sub">{escape(subtitle)}</div>' if subtitle else "")
        + '</div>',
        unsafe_allow_html=True,
    )


def field_msg(text, kind="warn"):
    icon = ICON_ALERT if kind in ("warn", "err") else ICON_INFO
    role = ' role="alert"' if kind == "err" else ""
    st.markdown(f'<div class="mp-field-msg {kind}"{role}>{icon}<span>{escape(text)}</span></div>',
                unsafe_allow_html=True)


def secret(name):
    try:
        return st.secrets.get(name, os.getenv(name, ""))
    except Exception:
        return os.getenv(name, "")


def has_odsay_key():
    return bool(str(secret("ODSAY_API_KEY") or "").strip())


def use_free_mode():
    """ODsay 키가 없으면 항상 무료 노선도 계산. 키가 있으면 사이드바 스위치(기본: ODsay)를 따른다."""
    if not has_odsay_key():
        return True
    return bool(st.session_state.get("demo_switch", False))


def clear_old_result():
    st.session_state.pop("result", None)
    st.session_state.pop("focus_place", None)
    st.session_state.pop("show_more_fun_candidates", None)
    st.session_state["page"] = "input"


def change_query(i):
    st.session_state[f"station_results_{i}"] = []
    st.session_state[f"station_selected_{i}"] = None
    st.session_state[f"station_checked_{i}"] = False
    st.session_state[f"station_error_{i}"] = ""


# 새 입력 UI: 최초에는 역/후보지를 사용자가 직접 검색해서 고른다.
# 기존 ui_ready 구조 및 engine.py 점수 계산은 그대로 유지한다.
def initialize_app_state():
    """화면에서 사라지는 위젯과 무관한 영구 입력 상태를 관리한다."""
    version = st.session_state.get("ui_version")
    if version == 8:
        st.session_state.setdefault("saved_person_count", 4)
        st.session_state.setdefault("person_count_generation", 0)
        return
    if version in (5, 6, 7):
        st.session_state["saved_person_count"] = min(8, max(2, int(
            st.session_state.get("saved_person_count", st.session_state.get("person_count", 4))
        )))
        st.session_state["person_count_generation"] = 0
        st.session_state["ui_version"] = 8
        return
    st.session_state["ui_version"] = 8
    st.session_state["page"] = "input"
    st.session_state["candidate_entries"] = []
    st.session_state["demo_switch"] = not has_odsay_key()  # 키가 있으면 기본으로 ODsay
    st.session_state["alpha_slider"] = 1.0
    st.session_state["beta_slider"] = 1.0
    st.session_state["map_picker_target"] = None
    st.session_state["map_draft"] = None
    st.session_state["picker_revision"] = 0
    st.session_state["picked_coords"] = {"people": {}, "candidates": {}}
    st.session_state["candidate_search_query"] = ""
    st.session_state["candidate_search_hits"] = []
    st.session_state["candidate_search_error"] = ""
    st.session_state["candidate_selected_hit"] = None
    st.session_state["candidate_agree"] = False
    st.session_state["invalid_people"] = []
    st.session_state["saved_person_count"] = 4
    st.session_state["person_count_generation"] = 0
    for j in range(8):
        st.session_state[f"confirmed_station_{j}"] = None
        st.session_state[f"station_query_{j}"] = ""
        st.session_state[f"station_results_{j}"] = []
        st.session_state[f"station_selected_{j}"] = None
        st.session_state[f"station_checked_{j}"] = False
    clear_old_result()


def save_calculation_inputs(person_count):
    """결과 화면에 들어가기 전 실제 참가 인원/확정 위치/후보를 비위젯 키에 저장."""
    person_count = min(8, max(2, int(person_count)))
    st.session_state["saved_person_count"] = person_count
    st.session_state["last_calculation_inputs"] = {
        "person_count": person_count,
        "confirmed_stations": deepcopy([
            st.session_state.get(f"confirmed_station_{j}") for j in range(8)
        ]),
        "candidate_entries": deepcopy(st.session_state.get("candidate_entries", [])),
        "picked_coords": deepcopy(st.session_state.get("picked_coords", {"people": {}, "candidates": {}})),
    }


def restore_calculation_inputs():
    """다시 선택하기를 눌러도 결과 계산 당시의 팀원과 장소를 빠짐없이 복원."""
    snapshot = st.session_state.get("last_calculation_inputs")
    if snapshot:
        st.session_state["saved_person_count"] = min(8, max(2, int(snapshot["person_count"])))
        for j, origin in enumerate(snapshot["confirmed_stations"]):
            st.session_state[f"confirmed_station_{j}"] = deepcopy(origin)
        st.session_state["candidate_entries"] = deepcopy(snapshot["candidate_entries"])
        st.session_state["picked_coords"] = deepcopy(snapshot["picked_coords"])
    # 결과 페이지 동안 Streamlit이 이전 위젯을 삭제해도 새로운 키로 정확히 다시 생성.
    st.session_state["person_count_generation"] = (
        int(st.session_state.get("person_count_generation", 0)) + 1
    )


def reset_all_inputs():
    st.session_state["invalid_people"] = []
    st.session_state["candidate_search_error"] = ""
    st.session_state["saved_person_count"] = 4
    st.session_state["person_count_generation"] = int(st.session_state.get("person_count_generation", 0)) + 1
    st.session_state.pop("last_calculation_inputs", None)
    st.session_state["alpha_slider"] = 1.0
    st.session_state["beta_slider"] = 1.0
    st.session_state["weight_preset"] = "balanced"
    st.session_state["commercial_mode"] = False
    st.session_state["demo_switch"] = not has_odsay_key()
    st.session_state["candidate_entries"] = []
    st.session_state["candidate_search_query"] = ""
    st.session_state["candidate_search_hits"] = []
    st.session_state["candidate_selected_hit"] = None
    st.session_state["candidate_agree"] = False
    st.session_state["map_picker_target"] = None
    st.session_state["map_draft"] = None
    st.session_state["picked_coords"] = {"people": {}, "candidates": {}}
    st.session_state["picker_revision"] += 1
    for j in range(8):
        st.session_state[f"confirmed_station_{j}"] = None
        st.session_state[f"station_query_{j}"] = ""
        st.session_state[f"station_results_{j}"] = []
        st.session_state[f"station_selected_{j}"] = None
        st.session_state[f"station_checked_{j}"] = False
        st.session_state[f"station_error_{j}"] = ""
        st.session_state[f"person_name_{j}"] = ""
    clear_old_result()


def change_person_count():
    # 실제 입력 위젯 값은 화면과 함께 없어질 수 있으므로 영구 키에 복사한다.
    widget_key = st.session_state["person_count_widget_key"]
    old_count = int(st.session_state.get("saved_person_count", 4))
    picked = st.session_state.get(widget_key)
    if picked is None:  # 선택 해제 시 기존 인원 유지
        st.session_state[widget_key] = old_count
        return
    n_local = min(8, max(2, int(picked)))
    st.session_state["saved_person_count"] = n_local
    if n_local < old_count:
        for j in range(n_local, 8):
            st.session_state[f"confirmed_station_{j}"] = None
            st.session_state[f"person_name_{j}"] = ""
            st.session_state["picked_coords"]["people"].pop(f"팀원{chr(65+j)}", None)
    st.session_state["invalid_people"] = [i for i in st.session_state.get("invalid_people", []) if i < n_local]
    clear_old_result()


def start_station_change(i):
    st.session_state[f"confirmed_station_{i}"] = None
    st.session_state[f"station_query_{i}"] = ""
    st.session_state[f"station_results_{i}"] = []
    st.session_state[f"station_selected_{i}"] = None
    st.session_state[f"station_checked_{i}"] = False
    st.session_state[f"station_error_{i}"] = ""
    st.session_state["picked_coords"]["people"].pop(f"팀원{chr(65+i)}", None)
    st.session_state["map_picker_target"] = None
    clear_old_result()


def do_station_search(i):
    query = str(st.session_state.get(f"station_query_{i}", "")).strip()
    if not query:  # 빈 칸에서 포커스만 빠져나간 경우는 조용히 무시
        change_query(i)
        return
    try:
        hits = search_places(query)
        st.session_state[f"station_results_{i}"] = hits
        st.session_state[f"station_error_{i}"] = "" if hits else "검색 결과가 없어요. 지역명을 함께 입력하거나 지도에서 골라 주세요."
    except (ValueError, requests.RequestException) as exc:
        st.session_state[f"station_results_{i}"] = []
        st.session_state[f"station_error_{i}"] = str(exc)
    st.session_state[f"station_selected_{i}"] = None
    st.session_state[f"station_checked_{i}"] = False


def confirm_station(i):
    idx = st.session_state.get(f"station_selected_{i}")
    hits = st.session_state.get(f"station_results_{i}", [])
    if idx is None:
        return
    if not (0 <= idx < len(hits)):
        return
    hit = hits[idx]
    point = (float(hit["lat"]), float(hit["lon"]))
    st.session_state[f"confirmed_station_{i}"] = {
        "name": hit["label"], "display": compact_station_text(hit),
        "region": hit.get("region", ""),
        "coords": point, "source": hit["source"]
    }
    st.session_state["picked_coords"]["people"][f"팀원{chr(65+i)}"] = point
    st.session_state[f"station_query_{i}"] = ""
    st.session_state[f"station_results_{i}"] = []
    st.session_state[f"station_selected_{i}"] = None
    st.session_state[f"station_checked_{i}"] = False
    st.session_state["map_picker_target"] = None
    st.session_state["invalid_people"] = [j for j in st.session_state.get("invalid_people", []) if j != i]
    clear_old_result()


def open_picker(target):
    # target = ('person', 0), ('candidate', None)
    old = st.session_state.get("map_picker_target")
    st.session_state["map_picker_target"] = None if target == old else target
    st.session_state["map_draft"] = None
    st.session_state["picker_revision"] += 1


def do_candidate_search():
    query = str(st.session_state.get("candidate_search_query", "")).strip()
    if not query:
        st.session_state["candidate_search_hits"] = []
        st.session_state["candidate_search_error"] = ""
        return
    try:
        hits = search_places(query)
        st.session_state["candidate_search_hits"] = hits
        st.session_state["candidate_search_error"] = "" if hits else "검색 결과가 없어요. 다른 검색어나 지도에서 고르기를 이용해 주세요."
    except (ValueError, requests.RequestException) as exc:
        st.session_state["candidate_search_hits"] = []
        st.session_state["candidate_search_error"] = str(exc)
    st.session_state["candidate_selected_hit"] = None
    st.session_state["candidate_agree"] = False
    st.session_state["candidate_feedback"] = ""


def add_candidate(name, coords, source):
    lat, lon = tuple(map(float, coords))
    chosen = st.session_state["candidate_entries"]
    if any(abs(entry["coords"][0] - lat) < 0.00015 and
           abs(entry["coords"][1] - lon) < 0.00015 for entry in chosen):
        st.session_state["candidate_feedback"] = "이미 추가한 후보 장소예요."
        return
    label = str(name).strip() or f"지도 후보 {len(chosen)+1}"
    if any(entry["label"] == label for entry in chosen):
        label += f" #{len(chosen)+1}"
    chosen.append({"label": label, "coords": (lat, lon), "source": source})
    st.session_state["candidate_search_query"] = ""
    st.session_state["candidate_search_hits"] = []
    st.session_state["candidate_search_error"] = ""
    st.session_state["candidate_selected_hit"] = None
    st.session_state["candidate_agree"] = False
    st.session_state["candidate_feedback"] = f"{label} 후보를 추가했어요."
    st.session_state["map_picker_target"] = None
    st.session_state["map_draft"] = None
    clear_old_result()


def add_searched_candidate():
    idx = st.session_state.get("candidate_selected_hit")
    hits = st.session_state.get("candidate_search_hits", [])
    if idx is None:
        return
    if 0 <= idx < len(hits):
        hit = hits[idx]
        add_candidate(hit["label"], (hit["lat"], hit["lon"]), hit["source"])


def remove_candidate(index):
    if 0 <= index < len(st.session_state["candidate_entries"]):
        st.session_state["candidate_entries"].pop(index)
        st.session_state["candidate_feedback"] = "후보를 삭제했어요."
        clear_old_result()


def add_map_candidate_click():
    point = st.session_state.get("map_draft")
    if not point:
        return
    add_candidate(st.session_state.get("map_candidate_label", ""), point, "지도 클릭")
    st.session_state["map_candidate_label"] = ""


def clear_candidate_list():
    st.session_state["candidate_entries"] = []
    st.session_state["candidate_search_hits"] = []
    st.session_state["candidate_search_query"] = ""
    st.session_state["candidate_search_error"] = ""
    st.session_state["candidate_selected_hit"] = None
    st.session_state["candidate_agree"] = False
    st.session_state["candidate_feedback"] = "후보를 모두 지웠어요. 자동 추천으로 계산해요."
    st.session_state["map_picker_target"] = None
    st.session_state["map_draft"] = None
    clear_old_result()


def preset_for(alpha, beta):
    for key, preset in WEIGHT_PRESETS.items():
        if key == "fun":
            continue
        a, b = preset["weights"]
        if abs(a - alpha) < 1e-9 and abs(b - beta) < 1e-9:
            return key
    return None


def apply_weight_preset():
    """기준 프리셋을 고르면 사이드바의 α·β 슬라이더 값을 맞춘다 (점수식은 그대로)."""
    key = st.session_state.get("weight_preset")
    if key is None:  # 같은 버튼을 다시 눌러 해제한 경우: 현재 슬라이더 값 기준으로 복원
        st.session_state["weight_preset"] = "fun" if st.session_state.get("commercial_mode") else preset_for(
            st.session_state.get("alpha_slider", 1.0), st.session_state.get("beta_slider", 1.0))
        return
    st.session_state["commercial_mode"] = key == "fun"
    alpha_value, beta_value = WEIGHT_PRESETS[key]["weights"]
    st.session_state["alpha_slider"] = alpha_value
    st.session_state["beta_slider"] = beta_value


def sync_preset_from_sliders():
    st.session_state["commercial_mode"] = False
    st.session_state["weight_preset"] = preset_for(
        st.session_state.get("alpha_slider", 1.0), st.session_state.get("beta_slider", 1.0))


def render_weight_control(key_suffix=""):
    """추천 기준 선택 (입력 화면·결과 화면 공용). 위젯 상태는 화면 이동 때 지워질 수 있으므로
    렌더링 직전에 슬라이더 값에서 다시 계산한다."""
    is_input = st.session_state.get("page", "input") != "results"
    options = list(WEIGHT_PRESETS) if is_input else [k for k in WEIGHT_PRESETS if k != "fun"]
    if "weight_preset" not in st.session_state or st.session_state.get("weight_preset") == "fun" and not is_input:
        st.session_state["weight_preset"] = "fun" if is_input and st.session_state.get("commercial_mode") else preset_for(
            st.session_state.get("alpha_slider", 1.0), st.session_state.get("beta_slider", 1.0))
    st.segmented_control(
        "추천 기준", options=options,
        format_func=lambda k: WEIGHT_PRESETS[k]["label"],
        key="weight_preset", on_change=apply_weight_preset,
        label_visibility="collapsed",
    )
    current = st.session_state.get("weight_preset")
    if current == "fun":
        st.caption(WEIGHT_PRESETS[current]["help"] + " · 전체 역을 탐색한 뒤 상권 기준으로 상위 후보를 고릅니다. 자동 후보 전용이에요.")
        if not commercial.load_metrics():
            st.warning("상권 원본 데이터를 변환한 station_commercial.csv가 아직 없어요. 데이터 준비 방법은 README_상권데이터.md를 확인해 주세요.")
    elif current:
        st.caption(WEIGHT_PRESETS[current]["help"] + " · 세부 조정은 왼쪽 설정 메뉴에서 할 수 있어요.")
    else:
        st.caption(f"직접 설정한 가중치 사용 중 (효율 α {st.session_state.get('alpha_slider', 1.0):.1f}"
                   f" · 공정 β {st.session_state.get('beta_slider', 1.0):.1f}) · 왼쪽 설정 메뉴에서 바꿀 수 있어요.")


# ── 자동 구 추천의 대표역: 좌표는 각 구의 중심이 아니라 접근하기 쉬운 예시 지점 ──
# 외부 API를 무더기로 호출하지 않도록 오프라인 좌표로 먼저 3개 구를 고른다.
# 서울 25개 구 + 일부 경기/인천 구만 포함. 전국 모든 구를 보장하지 않는다.
DISTRICT_ANCHORS = [
    # (광역/기초 구 이름, 대표역, 위도, 경도)
    ("서울 강남구", "강남역", 37.49799, 127.02791),
    ("서울 강동구", "천호역", 37.5384, 127.1239),
    ("서울 강북구", "수유역", 37.63805, 127.0257),
    ("서울 강서구", "마곡나루역", 37.5668, 126.8273),
    ("서울 관악구", "서울대입구역", 37.4812, 126.9527),
    ("서울 광진구", "건대입구역", 37.54037, 127.06919),
    ("서울 구로구", "신도림역", 37.50889, 126.89129),
    ("서울 금천구", "가산디지털단지역", 37.4815, 126.8826),
    ("서울 노원구", "노원역", 37.6551, 127.0615),
    ("서울 도봉구", "창동역", 37.6532, 127.0475),
    ("서울 동대문구", "청량리역", 37.5802, 127.0468),
    ("서울 동작구", "사당역", 37.4766, 126.9816),
    ("서울 마포구", "홍대입구역", 37.55764, 126.92668),
    ("서울 서대문구", "신촌역", 37.5551, 126.9369),
    ("서울 서초구", "고속터미널역", 37.5048, 127.0049),
    ("서울 성동구", "왕십리역", 37.5612, 127.0371),
    ("서울 성북구", "성신여대입구역", 37.5927, 127.0165),
    ("서울 송파구", "잠실역", 37.51326, 127.10016),
    ("서울 양천구", "목동역", 37.5261, 126.8649),
    ("서울 영등포구", "영등포구청역", 37.5257, 126.8966),
    ("서울 용산구", "이태원역", 37.53449, 126.99430),
    ("서울 은평구", "불광역", 37.6105, 126.9298),
    ("서울 종로구", "종로3가역", 37.5716, 126.99179),
    ("서울 중구", "서울역", 37.5547, 126.9707),
    ("서울 중랑구", "상봉역", 37.5967, 127.0859),
    ("경기 안산시 단원구", "중앙역", 37.31594, 126.83857),
    ("경기 안산시 상록구", "상록수역", 37.30283, 126.86649),
    ("경기 수원시 팔달구", "수원역", 37.26563, 127.00008),
    ("경기 수원시 영통구", "영통역", 37.2515, 127.0712),
    ("경기 수원시 장안구", "성균관대역", 37.3004, 126.9713),
    ("경기 수원시 권선구", "고색역", 37.2496, 126.9810),
    ("경기 성남시 분당구", "서현역", 37.3851, 127.1230),
    ("경기 성남시 수정구", "가천대역", 37.4482, 127.1267),
    ("경기 성남시 중원구", "모란역", 37.4321, 127.1291),
    ("경기 부천시 원미구", "부천시청역", 37.50475, 126.76371),
    ("경기 안양시 동안구", "범계역", 37.3894, 126.9508),
    ("경기 안양시 만안구", "안양역", 37.4014, 126.9220),
    ("경기 고양시 덕양구", "화정역", 37.6330, 126.8324),
    ("경기 고양시 일산동구", "백석역", 37.6439, 126.7874),
    ("경기 고양시 일산서구", "대화역", 37.6764, 126.7472),
    ("인천 부평구", "부평역", 37.48962, 126.72436),
    ("인천 계양구", "계산역", 37.5433, 126.7283),
    ("인천 남동구", "인천시청역", 37.4572, 126.7020),
    ("인천 미추홀구", "주안역", 37.4651, 126.6799),
]


def compact_station_text(hit):
    """확정된 팀원에게는 역 이름·호선만 간단히 표시한다."""
    name = hit.get("name", "출발지")
    line = hit.get("line", "")
    if line and line != "노선 미확인":
        return f"{name} · {line}"
    return name


def suggest_district_candidates(origin_coords, alpha, beta, top_k=3):
    """기존 점수식을 변경하지 않고 구별 대표역을 추정 시간으로 1차 선별.

    이후 원래 build_time_matrix / score_candidates로 최종 점수를 산출한다.
    ODsay 무료 한도 보호: 1차 선별 과정에서 HTTP 요청을 하지 않는다.
    """
    if not origin_coords:
        raise ValueError("출발지 좌표가 필요합니다.")
    if alpha < 0 or beta < 0 or alpha == beta == 0:
        raise ValueError("가중치를 확인해 주세요.")
    # 수도권 밖 출발지를 가진 모임에 서울/수도권 구를 잘못 추천하지 않는다.
    for origin in origin_coords.values():
        nearest = min(
            haversine_km(origin, (lat, lon))
            for _gu, _station, lat, lon in DISTRICT_ANCHORS
        )
        if nearest > 90:
            raise ValueError(
                "자동 구 추천은 현재 수도권 일부만 지원해요. "
                "다른 지역은 후보 장소 2곳 이상을 검색하거나 지도에서 선택해 주세요."
            )
    scored = []
    for district, station, lat, lon in DISTRICT_ANCHORS:
        point = (lat, lon)
        times = [estimate_minutes(origin, point) for origin in origin_coords.values()]
        total = sum(times)
        diff = max(times) - min(times)
        score = alpha * total + beta * diff
        scored.append((score, total, diff, district, station, point))
    scored.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
    return [
        {"label": f"{district} · {station} (대표역)", "coords": point,
         "district": district, "station": station, "source": "오프라인 구별 대표역 목록"}
        for _score, _total, _diff, district, station, point in scored[:top_k]
    ]


def suggest_station_candidates(origin_coords, alpha, beta, top_k=3, min_gap_km=1.5):
    """1124: 구별 대표역 44곳 대신 내장 수도권 역 전체(537역)에서 1차 선별.

    점수식은 기존과 같고(α×총합 + β×편차), 시간은 무료 노선도 계산, HTTP 요청이 없어 무료다.
    서로 너무 가까운 역(1.5km 이내)은 하나만 골라 비교 후보가 다양해지게 한다.
    역 목록을 쓸 수 없으면 기존 구별 대표역 방식으로 돌아간다.
    """
    catalog = [h for h in load_catalog() if h.get("lat") is not None]
    if len(catalog) < 30:
        return suggest_district_candidates(origin_coords, alpha, beta, top_k=top_k)
    if not origin_coords:
        raise ValueError("출발지 좌표가 필요합니다.")
    if alpha < 0 or beta < 0 or alpha == beta == 0:
        raise ValueError("가중치를 확인해 주세요.")
    for origin in origin_coords.values():
        nearest = min(haversine_km(origin, (h["lat"], h["lon"])) for h in catalog)
        if nearest > 90:
            raise ValueError(
                "자동 추천은 현재 수도권 지하철역만 지원해요. "
                "다른 지역은 후보 장소 2곳 이상을 검색하거나 지도에서 선택해 주세요."
            )
    # 1124(2): 노선도(정거장·환승) 기반 시간으로 고른다. 노선도 파일이 없으면 직선 추정.
    points = {i: (float(h["lat"]), float(h["lon"])) for i, h in enumerate(catalog)}
    if tg.available():
        times_by = tg.build_matrix(origin_coords, points, fallback=estimate_minutes)
    else:
        times_by = {i: {p: estimate_minutes(o, pt) for p, o in origin_coords.items()} for i, pt in points.items()}
    scored = []
    for i, hit in enumerate(catalog):
        point = points[i]
        times = list(times_by[i].values())
        total, diff = sum(times), max(times) - min(times)
        n_lines = len([x for x in str(hit.get("line", "")).split("·") if x])
        # 점수가 같으면 환승역(노선 많은 역)을 먼저: 약속 장소로 쓰기 좋은 큰 역 우선
        scored.append((alpha * total + beta * diff, total, -n_lines, hit["name"], hit, point))
    scored.sort(key=lambda row: row[:4])
    picked, labels = [], set()
    for _score, _total, _lines, _name, hit, point in scored:
        if any(haversine_km(point, p["coords"]) < min_gap_km for p in picked):
            continue
        line = hit.get("line", "")
        label = f"{hit['name']} ({line})" if line and line != "노선 미확인" else hit["name"]
        if label in labels:
            label = f"{label} #{len(picked) + 1}"
        labels.add(label)
        picked.append({"label": label, "coords": point, "station": hit["name"],
                       "district": hit.get("region", ""), "source": "내장 수도권 역 목록"})
        if len(picked) == top_k:
            break
    return picked


def free_time_matrix(person_overrides, candidate_overrides):
    """무료 계산: 지하철 노선도(정거장·환승) → 노선도 파일이 없으면 직선거리 추정."""
    if tg.available():
        return tg.build_matrix(person_overrides, candidate_overrides, fallback=estimate_minutes), "graph"
    matrix = {c: {p: estimate_minutes(o, d) for p, o in person_overrides.items()}
              for c, d in candidate_overrides.items()}
    return matrix, "straight"


def suggest_fun_candidates(origin_coords):
    """전체 역을 탐색한 뒤 이동 부담 제한과 실제 상권 데이터를 적용한다."""
    metrics = commercial.load_metrics()
    if not metrics:
        raise ValueError("상권 데이터가 아직 준비되지 않았어요. 기존 추천 기준을 선택해 주세요.")
    catalog = [h for h in load_catalog() if h.get("lat") is not None]
    if not catalog:
        raise ValueError("내장 역 목록을 확인해 주세요.")
    if any(min(haversine_km(origin, (h["lat"], h["lon"])) for h in catalog) > 90 for origin in origin_coords.values()):
        raise ValueError("놀기 좋은 곳 추천은 수도권 전철역 인근의 출발지를 지원해요.")
    points = {i: (float(h["lat"]), float(h["lon"])) for i,h in enumerate(catalog)}
    times, mode = free_time_matrix(origin_coords, points)
    return (*commercial.select_fun_candidates(catalog, times, metrics, top_k=5), mode)


def compute_time_matrix(people, candidates, person_overrides, candidate_overrides, use_odsay):
    """(matrix, 출발지 좌표, 후보 좌표, 방식, 안내문). ODsay 실패 시 무료 계산으로 대체."""
    cand_coords = {c: tuple(map(float, candidate_overrides[c])) for c in candidates}
    coords = {p: tuple(map(float, person_overrides[p])) for p in people}
    if use_odsay:
        try:
            matrix, coords2, cand2 = build_time_matrix(
                people, candidates,
                kakao_key=secret("KAKAO_REST_KEY"), odsay_key=secret("ODSAY_API_KEY"), demo=False,
                coord_overrides={"people": person_overrides, "candidates": candidate_overrides},
            )
            return matrix, coords2, cand2, "odsay", ""
        except Exception as exc:  # 한도 초과·네트워크 오류 등 → 무료 계산으로 계속
            matrix, mode = free_time_matrix(coords, cand_coords)
            note = f"ODsay 조회에 실패해서 무료 노선도 계산으로 대신했어요. ({str(exc)[:80]})"
            return matrix, coords, cand_coords, mode, note
    matrix, mode = free_time_matrix(coords, cand_coords)
    return matrix, coords, cand_coords, mode, ""


def go_back_to_inputs():
    """계산했던 인원 수·팀원별 출발지·후보 장소를 복원하고 입력 화면으로 돌아간다."""
    restore_calculation_inputs()
    st.session_state["page"] = "input"


# ─────────────────────────────────────────────────────────────────────
# 결과 화면
# ─────────────────────────────────────────────────────────────────────
def person_index(person_key):
    return ord(str(person_key)[-1]) - 65


def short_origin(result, person_key):
    origins = result.get("origins", {})
    if person_key in origins:
        return origins[person_key]
    return str(result["people"].get(person_key, ""))


def result_mode(result):
    return result.get("mode") or ("straight" if result.get("demo") else "odsay")


def mode_note_text(result):
    return {
        "graph": "지하철 노선도(정거장·환승·대기·걷기)로 계산한 추정치예요. 실제 시간표·급행 배차·버스는 반영하지 않아요.",
        "straight": "거리 기반 추정치예요. 실제 대중교통 소요 시간과 다를 수 있어요.",
        "odsay": "ODsay 대중교통 경로 조회 결과예요. 실시간 교통 상황은 반영되지 않을 수 있어요.",
    }[result_mode(result)]


def avg_minutes(times):
    return sum(times.values()) / max(1, len(times))


def build_share_text(df, matrix, result, focus=None, visible_count=3):
    ranked = [str(p) for p in df["장소"]]
    focus = focus if focus in matrix else ranked[0]
    rank = ranked.index(focus) + 1
    lines = [f"[우리 어디서 만날까?] 약속 장소: {focus}" + (" (추천 1위)" if rank == 1 else f" (추천 {rank}위)")]
    lines.append("")
    lines.append(f"{focus}까지 팀원별 예상 이동 시간")
    for person, mins in matrix[focus].items():
        origin = short_origin(result, person).split(" · ")[0]
        lines.append(f"· {display_name(person_index(person))} ({origin}): {mins}분")
    if focus in result.get("cand_coords", {}):
        lines.append("")
        lines.append(f"카카오맵 길찾기: {map_links(focus, result['cand_coords'][focus])['kakao_route']}")
    lines.append("")
    lines.append("추천 순위")
    for r, (_, row) in enumerate(df.head(max(visible_count,rank)).iterrows(), start=1):
        place = str(row["장소"])
        mark = "  ← 선택" if place == focus else ""
        lines.append(f"{r}위 {place} — 평균 {round(avg_minutes(matrix[place]))}분 · 최대 {int(row['최대(분)'])}분{mark}")
    lines.append("")
    lines.append("※ " + mode_note_text(result))
    if result.get("commercial"):
        m = result["commercial"][focus]
        scope = "인근 상권 집계" if m.get("data_method") == "seoul_district" else "역 반경 500m"
        lines.append(f"놀기 좋은 곳: 상권 점수 {m['commercial_score']:.1f}점 · {scope} 음식점·카페 {int(m['food_count']):,}곳")
        if m.get('weekend_ratio') is not None:
            detail = " (2024년 4분기, 지역 공통 점수에는 미반영)" if m.get('data_method')=='metro_points' else ""
            lines.append(f"서울 상권 참고: 평일 대비 주말 인구 지표 {m['weekend_ratio']*100:.0f}%{detail}")
    return "\n".join(lines)


def render_result_page(alpha, beta):
    if "result" not in st.session_state:
        st.session_state["page"] = "input"
        st.rerun()

    render_header(is_result=True)
    st.button("출발지·후보 수정하기", key="back_to_all_inputs", on_click=go_back_to_inputs,
              icon=":material/arrow_back:", type="tertiary")

    result = st.session_state["result"]
    fun_mode = bool(result.get("commercial"))
    if alpha == 0 and beta == 0 and not fun_mode:
        st.warning("효율성과 공정성 가중치를 동시에 0으로 설정할 수 없어요. 왼쪽 설정 메뉴에서 조정해 주세요.")
        return

    matrix = result["matrix"]
    coords = result["coords"]
    cand_coords = result["cand_coords"]
    people_at_calculation = result["people"]
    if fun_mode:
        # Fun ranking was computed against all stations, then frozen to the selected candidates.
        alpha, beta = 1.0, 1.0
        df = score_candidates(matrix, alpha, beta)
        df["상권 점수"] = df["장소"].map(lambda p: result["commercial"][p]["commercial_score"])
        df = df.sort_values(["상권 점수", "최종 점수", "총합(분)", "편차(분)", "장소"],
                            ascending=[False, True, True, True, True], kind="stable").reset_index(drop=True)
        df["순위"] = [f"{i+1}위" for i in range(len(df))]
        df["상태"] = ["추천" if i == 0 else "차선책" for i in range(len(df))]
    else:
        df = score_candidates(matrix, alpha, beta)
    ranked = [str(p) for p in df["장소"]]
    visible_count = 3
    if fun_mode and len(ranked)>3:
        if st.checkbox(f"후보 {min(2,len(ranked)-3)}곳 더 보기", key="show_more_fun_candidates"):
            visible_count = 5
    top_places = ranked[:visible_count]
    best = ranked[0]

    # 0) 후보 1·2·3위 중 하나를 '주인공'으로 고른다 (순위는 그대로, 기본 1위)
    if st.session_state.get("focus_place") not in top_places:
        st.session_state["focus_place"] = best
    if result.get("fallback_note"):
        field_msg(result["fallback_note"], "warn")
    st.markdown('<div class="mp-section-sub">추천 후보를 눌러 보세요. 고른 장소 기준으로 아래 내용이 모두 바뀌어요.</div>',
                unsafe_allow_html=True)
    st.segmented_control(
        "비교할 약속 장소", options=top_places, key="focus_place", required=True, width="stretch",
        format_func=lambda p: (f"{ranked.index(p) + 1}위 {place_query(p)} · {result['commercial'][p]['commercial_score']:.0f}점 · 평균 {round(avg_minutes(matrix[p]))}분"
                               if fun_mode else f"{ranked.index(p) + 1}위 {place_query(p)} · 평균 {round(avg_minutes(matrix[p]))}분"),
        label_visibility="collapsed",
    )
    focus = st.session_state.get("focus_place") or best
    if focus not in matrix:
        focus = best
    focus_rank = ranked.index(focus) + 1
    top = df[df["장소"] == focus].iloc[0]
    best_times = matrix[focus]
    n_people = len(best_times)
    avg_min = round(avg_minutes(best_times))
    far_person = max(best_times, key=best_times.get)
    far_idx = person_index(far_person)
    far_label = display_name(far_idx)

    # 1) 고른 장소 + 핵심 수치
    auto_tag = (" · 수도권 상권 데이터 기반" if fun_mode else " · 수도권 전체 역 중 자동 추천") if result.get("auto") else ""
    overline = (f"{'놀기 좋은 약속 장소' if fun_mode else '최적의 약속 장소'}{auto_tag}" if focus_rank == 1 else f"내가 고른 장소 · 추천 {focus_rank}위")
    compare = ""
    if focus_rank != 1:
        diff = round(avg_min - avg_minutes(matrix[best]))
        compare = (f" 추천 1위 {escape(place_query(best))}보다 평균 <b>{abs(diff)}분 {'더 걸려요' if diff > 0 else '덜 걸려요'}</b>."
                   if diff else f" 추천 1위 {escape(place_query(best))}와 평균 시간은 같아요.")
    mode_note = mode_note_text(result)
    st.markdown(
        '<div class="mp-result">'
        f'<span class="mp-result-over">{ICON_STAR}{escape(overline)}</span>'
        f'<div class="mp-result-place" role="heading" aria-level="1">{escape(focus)}</div>'
        f'<div class="mp-result-say">{n_people}명 모두 평균 <b>{avg_min}분</b>이면 도착하고, '
        f'가장 멀리서 오는 {escape(far_label)}도 <b>{int(top["최대(분)"])}분</b>이면 와요.{compare}</div>'
        '<div class="mp-stats">'
        f'<div class="mp-stat"><div class="mp-stat-k">평균 이동</div><div class="mp-stat-v">{avg_min}<small>분</small></div>'
        f'<div class="mp-stat-n">총합 {int(top["총합(분)"])}분</div></div>'
        f'<div class="mp-stat"><div class="mp-stat-k">가장 오래</div><div class="mp-stat-v">{int(top["최대(분)"])}<small>분</small></div>'
        f'<div class="mp-stat-n">{avatar(far_idx, small=True)} {escape(far_label)}</div></div>'
        f'<div class="mp-stat"><div class="mp-stat-k">사람 간 차이</div><div class="mp-stat-v">{int(top["편차(분)"])}<small>분</small></div>'
        '<div class="mp-stat-n">최장 − 최단</div></div>'
        '</div>'
        f'<div class="mp-note">{ICON_INFO}<span>{escape(mode_note)}'
        + (" 균형 기준 최적 역 대비 평균 5분, 개인별 10분 이내의 후보만 비교했어요." if fun_mode else " 수도권 지하철역 전체에서 가까운 역끼리 겹치지 않게 상위 3곳을 골라 비교했어요." if result.get("auto") else "")
        + '</span></div></div>',
        unsafe_allow_html=True,
    )
    if fun_mode:
        m = result["commercial"][focus]
        baseline = result["commercial_baseline"]
        aggregated = m.get("data_method") == "seoul_district"
        metro = m.get("data_method") == "metro_points"
        render_section("왜 놀기 좋은 곳인가요?", "모든 지역에서 같은 500m 반경의 음식·여가·쇼핑 점포를 비교해요." if metro else "역 주변 상권의 실제 점포 및 주말 유동인구 지표를 결합했어요.")
        cols = st.columns(3)
        cols[0].metric("상권 점수", f"{m['commercial_score']:.1f}점")
        cols[1].metric("음식점·카페" if aggregated else "음식점·카페 (500m)", f"{int(m['food_count']):,}곳")
        cols[2].metric("여가·쇼핑" if aggregated else "여가·쇼핑 (500m)", f"{int(m['leisure_count']):,}곳")
        st.caption(f"전체 {baseline.get('scanned_count', '전체')}개 역 탐색 · 상권 자료가 있는 {baseline.get('covered_count','-')}개 역 중 이동 부담 제한을 만족한 {baseline.get('eligible_count','-')}개 후보를 상권 점수로 비교했어요.")
        st.caption(f"균형 추천 {baseline['name']} 대비 평균 {avg_minutes(matrix[focus])-baseline['average']:+.1f}분 · 업종 {int(m['diversity'])}종")
        period = str(m.get('population_quarter',''))
        period = f"{period[:4]}년 {period[4:]}분기" if len(period)==5 and period.isdigit() else period
        if metro:
            sp=str(m.get('store_period',''))
            st.caption(f"음식점·카페 중 카페 {int(m.get('cafe_count',0)):,}곳 · 여가시설 {int(m.get('activity_count',0)):,}곳 · 쇼핑 {int(m.get('shop_count',0)):,}곳")
            st.caption(f"출처: 소상공인시장진흥공단 상가(상권)정보 · {sp[:4]}년 {int(sp[4:]) if sp[4:].isdigit() else sp[4:]}월 기준 · 점포 수가 늘수록 점수 증가폭을 줄여 큰 상권만 유리하지 않도록 했어요.")
            if m.get('weekend_ratio') is not None and m.get('weekend_index') is not None:
                st.caption(f"서울 상권 참고 정보({period}): 주말/평일 인구 지표 {m['weekend_ratio']*100:.0f}% · 주말 집계 지표 {m['weekend_index']:,.0f}. 이는 다른 지역과 집계 단위가 달라 추천 점수에는 반영하지 않아요.")
            else:
                st.caption("해당 역의 동일 기준 주말 유동인구 자료는 미확보예요. 모든 지역에서 같은 점포 지표로 추천합니다.")
        elif aggregated:
            st.caption(f"평일 대비 주말 인구 지표 {m['weekend_ratio']*100:.0f}% · 주말 평균 집계 지표 {m['weekend_index']:,.0f}")
            st.caption(f"역에서 중심점 500m 이내의 서울시 상권 {m.get('area_count','?')}곳 집계 합계 · 가장 가까운 상권 {m.get('area_name','')} · 기준 {period}")
            st.caption("출처: 서울시 상권분석서비스(점포·길단위인구·영역). 점포 및 인구 수는 상권 단위 집계 합계이며 정확한 500m 반경 실측치나 실시간 인기 순위는 아니에요.")
        else:
            st.caption(f"인구 기준 상권: {m.get('area_name','')} (역에서 중심점 약 {m.get('area_distance_m','?')}m) · 인구 분기 {period} · 상가 기준 {m.get('store_period','')}")
            st.caption("출처: 소상공인시장진흥공단 상가(상권)정보, 서울시 상권분석서비스 길단위인구·영역. 상권 점수는 상대 평가이며 유행·실시간 혼잡을 의미하지 않아요.")
    # 지도 앱 바로가기 (공개 링크라 무료 · API 키 없음)
    links = map_links(focus, cand_coords[focus])
    with st.container(horizontal=True, gap="small", key="map_links"):
        st.link_button("카카오맵 길찾기", links["kakao_route"], icon=":material/directions:")
        st.link_button("네이버지도에서 보기", links["naver_place"], icon=":material/map:")
        st.link_button("주변 맛집·카페", links["naver_food"], icon=":material/restaurant:")
    if fun_mode:
        st.caption("다른 추천 기준은 출발지·후보 수정하기에서 선택 후 다시 계산해 주세요.")
    else:
        st.markdown('<div class="mp-section-sub">추천 기준을 바꾸면 현재 후보의 순위가 바로 다시 계산돼요 (API 재호출 없음). 놀기 좋은 곳은 입력 화면에서 선택해 주세요.</div>',
                    unsafe_allow_html=True)
        render_weight_control()

    # 2) 팀원별 이동 시간 (팀원 고유색 막대 + 직접 라벨)
    render_section("누가 얼마나 걸리나요?", f"{focus}까지 팀원별 예상 이동 시간이에요. 오래 걸리는 순서로 보여드려요.")
    longest = max(1, max(best_times.values()))
    rows = []
    for person, mins in sorted(best_times.items(), key=lambda kv: (-kv[1], kv[0])):
        idx = person_index(person)
        bg, _fg = person_color(idx)
        name = display_name(idx)
        origin = short_origin(result, person)
        width = max(2.0, mins / longest * 100)
        rows.append(
            f'<div class="mp-bar-row" role="listitem" title="{escape(name)} · {escape(origin)} → {escape(focus)} 약 {mins}분">'
            f'<div class="mp-bar-who">{avatar(idx, small=True)}<span class="mp-bar-name">{escape(name)}</span>'
            f'<span class="mp-bar-origin">{escape(origin)}</span></div>'
            f'<div class="mp-bar-track"><div class="mp-bar-fill" style="width:{width:.1f}%;--c:{bg}"></div></div>'
            f'<div class="mp-bar-val">{mins}<small>분</small></div></div>'
        )
    st.markdown(f'<div class="mp-bars" role="list" aria-label="팀원별 예상 이동 시간">{"".join(rows)}</div>',
                unsafe_allow_html=True)

    # 3) 지도
    render_section("지도에서 보기", "출발지와 지금 고른 장소(★), 다른 후보(순위 숫자)의 위치예요.")
    st_folium(
        make_result_map(people_at_calculation, coords, ({p:cand_coords[p] for p in top_places} if fun_mode else cand_coords), focus, ranking=ranked,
                        names={p: display_name(person_index(p)) for p in coords},
                        star_label="★ 지금 고른 장소" if focus_rank != 1 else "★ 최적 약속 장소"),
        height=430, use_container_width=True, key=f"result_osm_map_{focus_rank}_{visible_count}", returned_objects=[],
    )
    st.markdown(
        '<div class="mp-legend">'
        f'<span>{avatar(0, small=True)}{avatar(1, small=True)} 팀원 출발지 (입력 카드와 같은 색)</span>'
        '<span><i class="best">★</i> 지금 고른 장소</span>'
        '<span><i class="other">2</i> 다른 후보 (숫자 = 추천 순위)</span>'
        '<span><i class="line"></i> 직선 연결 · 실제 경로 아님</span>'
        '</div>', unsafe_allow_html=True,
    )

    # 4) 공유
    render_section("단톡방에 공유하기", "오른쪽 위 복사 버튼을 눌러 그대로 붙여 넣으세요.")
    with st.container(key="share_box"):
        st.code(build_share_text(df, matrix, result, focus, visible_count), language="text", wrap_lines=True)

    # 6) 상세 (기존 기능 유지)
    with st.expander("후보 장소별 상세 점수 보기", expanded=False):
        st.dataframe(
            df, width="stretch", hide_index=True,
            column_config={"최종 점수": st.column_config.NumberColumn(format="%.1f")},
        )
        st.caption(f"점수 = α × 총합 + β × 편차 (현재 α {alpha:.1f}, β {beta:.1f}). "
                   "총합은 팀원 전체의 소요 시간 합, 편차는 최장·최단 시간 차이예요.")
        if fun_mode:
            st.caption("놀기 좋은 곳은 이동 시간 제한을 통과한 후보 중 상권 점수가 높은 순서예요. 음식점·카페 60%, 여가·쇼핑 25%, 업종 다양성 15%. 동일 반경, 점포가 늘수록 완만하게 상승하는 점수식으로 평가해요." if result['commercial'][focus].get('data_method')=='metro_points' else "놀기 좋은 곳의 기존 서울 상권 집계 점수예요.")

    with st.expander("가중치 실험 · 효율성과 공정성 비교", expanded=False):
        st.caption("기존 결과의 이동 시간 행렬을 이용하므로 ODsay API를 다시 호출하지 않아요.")
        if st.checkbox("가중치 변화에 따른 1위 비교", key="show_weight_experiment"):
            rows = []
            for a in (0, 0.5, 1, 1.5, 2):
                for b in (0, 0.5, 1, 2, 3):
                    if a == 0 and b == 0:
                        continue
                    winning = score_candidates(matrix, a, b).iloc[0]
                    rows.append({"α": a, "β": b, "1위": winning["장소"]})
            st.dataframe(
                pd.DataFrame(rows).pivot(index="α", columns="β", values="1위"),
                width="stretch",
            )
    st.button("출발지·후보 수정하고 다시 계산하기", key="back_to_inputs_bottom", on_click=go_back_to_inputs,
              icon=":material/arrow_back:", width="stretch")


# ─────────────────────────────────────────────────────────────────────
# 사이드바 (설정 · 개발자 패널)
# ─────────────────────────────────────────────────────────────────────
def render_sidebar():
    with st.sidebar:
        st.markdown("### 설정")
        if has_odsay_key():
            st.toggle("무료 노선도 계산만 쓰기", key="demo_switch", on_change=clear_old_result)
            st.caption("ODsay 키가 연결돼 있어요. 꺼 두면 노선도로 후보 3곳을 고른 뒤 ODsay로 실제 대중교통 시간을 조회해요. "
                       "ODsay 오류·한도 초과 때는 자동으로 무료 계산으로 돌아가요.")
            if not use_free_mode():
                st.warning("계산할 때마다 ODsay 호출이 (인원 × 후보 수)번 발생해요. 호출 한도와 요금 정책을 확인해 주세요.")
        else:
            st.session_state["demo_switch"] = True
            st.markdown("**계산 방식: 무료 노선도 계산**")
            st.caption("지하철 정거장·환승·대기·걷기 시간으로 계산해요 (API 키 불필요). "
                       "Secrets에 ODSAY_API_KEY를 넣으면 실제 대중교통 시간(ODsay)으로 자동 전환돼요.")
        demo = use_free_mode()

        with st.expander("추천 기준 세부 조정", expanded=False):
            st.caption("본문의 '이동 효율 / 균형 / 공정성'가 아래 두 값을 바꿔요. 놀기 좋은 곳은 균형 기준과 별도의 상권 점수를 사용해요.")
            alpha = st.slider(
                "효율성 가중치 α", 0.0, 3.0, step=0.1, key="alpha_slider",
                on_change=sync_preset_from_sliders,
                help="모든 팀원 이동 시간의 합을 얼마나 중요하게 볼지 정해요.",
            )
            beta = st.slider(
                "공정성 가중치 β", 0.0, 3.0, step=0.1, key="beta_slider",
                on_change=sync_preset_from_sliders,
                help="가장 오래 걸리는 팀원과 가장 빨리 도착하는 팀원 간 시간 차이를 얼마나 중요하게 볼지 정해요.",
            )
            st.caption("점수 = α × 총 이동 시간 + β × 최대·최소 시간 차이 (낮을수록 추천)")
        st.divider()
        st.button("전체 입력 초기화", key="reset_all_inputs_button", on_click=reset_all_inputs,
                  icon=":material/restart_alt:", width="stretch",
                  help="팀원 출발지, 후보, 설정, 결과를 모두 초기화합니다.")
        st.divider()

        # 기존 개발자용 사용량 패널: 관리자 암호가 설정되었다면 반드시 확인.
        if "show_api_usage" not in st.session_state:
            st.session_state["show_api_usage"] = False
        if st.session_state["show_api_usage"]:
            if st.button("API 사용량 숨기기", key="hide_api_usage", width="stretch"):
                st.session_state["show_api_usage"] = False
                st.rerun()
            st.markdown("#### 개발자 · ODsay API 사용량")
            dev_password = secret("DEV_PANEL_PASSWORD")
            allowed = not dev_password or st.session_state.get("usage_developer_unlocked", False)
            if dev_password and not allowed:
                typed = st.text_input("개발자 비밀번호", type="password", key="usage_developer_password")
                if st.button("잠금 해제", key="unlock_api_usage"):
                    if typed == dev_password:
                        st.session_state["usage_developer_unlocked"] = True
                        st.rerun()
                    else:
                        st.error("비밀번호가 맞지 않습니다.")
            if allowed:
                if dev_password and st.button("다시 잠그기", key="lock_api_usage"):
                    st.session_state["usage_developer_unlocked"] = False
                    st.session_state["show_api_usage"] = False
                    st.rerun()
                usage = get_odsay_usage_snapshot()
                daily_limit_raw = secret("ODSAY_DAILY_LIMIT") or 30
                try:
                    daily_limit = max(1, int(daily_limit_raw))
                except (TypeError, ValueError):
                    daily_limit = 30
                st.caption(f"기준일: {usage['day']} (한국시간)")
                st.metric("오늘 이 서버의 ODsay 요청 시도", f"{usage['app_attempts']}회")
                st.caption("무료 추정 모드와 캐시된 경로는 요청 횟수에 포함되지 않습니다.")
                official_calls = st.number_input(
                    "관리 페이지에 표시된 오늘 총 호출수", min_value=0, step=1, value=0,
                    key="odsay_official_calls_input",
                    help="ODsay LAB → 내 애플리케이션 → 개요의 호출수를 입력하세요.",
                )
                if st.button("사용량 동기화", key="sync_odsay_usage", width="stretch"):
                    set_odsay_official_usage(official_calls)
                    st.rerun()
                if usage["estimated_account_calls"] is not None:
                    used = usage["estimated_account_calls"]
                    remain = max(0, daily_limit - used)
                    st.metric("남은 횟수 (추정)", f"{remain} / {daily_limit}회")
                    st.progress(min(used / daily_limit, 1.0))
                    st.caption(
                        f"마지막 수동 동기화 {usage['synced_at']} · "
                        "이후 이 서버의 요청 시도만 더한 추정값입니다."
                    )
                    if remain <= 5:
                        st.warning("API 한도에 근접했어요. 무료 추정 모드를 사용해 주세요.")
                else:
                    st.info("잔여 횟수는 ODsay 관리 페이지 사용량을 수동 동기화하면 추정할 수 있어요.")
                st.caption(
                    "공식 실시간 잔여량이 아닙니다. 다른 앱/컴퓨터의 호출은 자동 반영되지 않으며 "
                    "서버 재시작·배포 후 측정 기록이 초기화됩니다."
                )
                st.markdown("[ODsay LAB에서 공식 사용량 확인](https://lab.odsay.com/)")
                if not dev_password:
                    st.caption("공개 앱에서 패널 접근을 제한하려면 Secrets에 DEV_PANEL_PASSWORD를 등록해 주세요.")
        else:
            if st.button("API 사용량 보기", key="open_api_usage_button", width="stretch",
                         type="tertiary", icon=":material/monitoring:"):
                st.session_state["show_api_usage"] = True
                st.rerun()
    return demo, alpha, beta


# ─────────────────────────────────────────────────────────────────────
# 입력 화면
# ─────────────────────────────────────────────────────────────────────
def render_person_card(i, n):
    person = f"팀원{person_letter(i)}"
    confirmed = st.session_state.get(f"confirmed_station_{i}")
    missing = i in st.session_state.get("invalid_people", [])
    if confirmed:
        badge = '<span class="mp-badge ok">선택 완료</span>'
    elif missing:
        badge = '<span class="mp-badge err">입력 필요</span>'
    else:
        badge = '<span class="mp-badge todo">미입력</span>'
    with st.container(border=True, key=f"person_card_{i}"):
        # 카드 제목 = 이름 입력칸 (비워 두면 '팀원 A'). persist_state로 결과 화면을 다녀와도 유지.
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"person_head_{i}"):
            st.markdown(f'<div class="mp-person-h">{avatar(i)}</div>', unsafe_allow_html=True, width="content")
            st.text_input(
                f"팀원 {person_letter(i)} 이름", key=f"person_name_{i}", max_chars=10,
                placeholder=f"팀원 {person_letter(i)} · 이름 쓰기(선택)", label_visibility="collapsed",
                persist_state="session", width="stretch",
            )
            st.markdown(badge, unsafe_allow_html=True, width="content")
        if confirmed:
            sub = confirmed.get("region") or ("지도에서 직접 고른 위치" if confirmed.get("source") == "지도 클릭" else "")
            st.markdown(
                f'<div class="mp-selected">{ICON_CHECK}<div style="min-width:0">'
                f'<div class="mp-selected-name">{escape(confirmed.get("display", confirmed["name"]))}</div>'
                + (f'<div class="mp-selected-sub">{escape(sub)}</div>' if sub else "")
                + '</div></div>', unsafe_allow_html=True,
            )
            with st.container(horizontal=True, gap="small"):
                st.button("다시 검색", key=f"change_station_{i}", on_click=start_station_change, args=(i,),
                          type="tertiary", icon=":material/edit:")
                st.button("지도로 변경", key=f"change_map_{i}", on_click=open_picker, args=(("person", i),),
                          type="tertiary", icon=":material/map:")
        else:
            st.text_input(
                f"팀원 {person_letter(i)} 출발지 역 검색", key=f"station_query_{i}",
                placeholder="역 이름이나 장소 입력 후 Enter (예: 강남역)",
                label_visibility="collapsed",
                on_change=do_station_search, args=(i,),
            )
            hits = st.session_state.get(f"station_results_{i}", [])
            if hits:
                st.selectbox(
                    f"검색 결과 {len(hits)}개 · 호선과 지역을 확인하고 고르세요", list(range(len(hits))), index=None,
                    format_func=lambda j, rows=hits: rows[j]["label"],
                    placeholder="출발할 역을 고르면 바로 확정돼요",
                    key=f"station_selected_{i}", on_change=confirm_station, args=(i,),
                )
            with st.container(horizontal=True, gap="small"):
                st.button("검색", key=f"search_{i}", on_click=do_station_search, args=(i,),
                          icon=":material/search:", width="stretch")
                st.button("지도에서 고르기", key=f"map_btn_{i}", on_click=open_picker, args=(("person", i),),
                          icon=":material/map:", width="stretch")
            if st.session_state.get(f"station_error_{i}"):
                field_msg(st.session_state[f"station_error_{i}"], "warn")
            if missing:
                field_msg("출발지를 먼저 골라 주세요.", "err")

        if st.session_state.get("map_picker_target") == ("person", i):
            st.caption("지도를 눌러 출발 위치를 찍은 다음 ‘이 위치로 확정’을 눌러 주세요.")
            default_center = confirmed["coords"] if confirmed else (37.5665, 126.9780)
            event = st_folium(
                make_picker_map(center=default_center,
                                picked=st.session_state.get("map_draft")),
                height=300, use_container_width=True,
                key=f"person_picker_{i}_{st.session_state['picker_revision']}",
                returned_objects=["last_clicked"],
            )
            clicked = event.get("last_clicked") if isinstance(event, dict) else None
            if clicked and "lat" in clicked and "lng" in clicked:
                st.session_state["map_draft"] = (float(clicked["lat"]), float(clicked["lng"]))
            draft = st.session_state.get("map_draft")
            with st.container(horizontal=True, gap="small"):
                if draft and st.button("이 위치로 확정", key=f"confirm_map_{i}", type="primary",
                                       icon=":material/check:", width="stretch"):
                    name = f"지도 선택 ({draft[0]:.5f}, {draft[1]:.5f})"
                    st.session_state[f"confirmed_station_{i}"] = {
                        "name": name, "coords": draft, "source": "지도 클릭",
                        "display": "지도에서 고른 출발지",
                    }
                    st.session_state["picked_coords"]["people"][person] = draft
                    st.session_state["map_picker_target"] = None
                    st.session_state["map_draft"] = None
                    st.session_state["invalid_people"] = [
                        j for j in st.session_state.get("invalid_people", []) if j != i]
                    clear_old_result()
                    st.rerun()
                st.button("지도 닫기", key=f"close_map_{i}", on_click=open_picker, args=(("person", i),),
                          width="stretch")
            if draft:
                st.caption(f"고른 위치: {draft[0]:.5f}, {draft[1]:.5f}")


def render_candidate_section():
    entries = st.session_state["candidate_entries"]
    aside = (f'<span class="mp-count"><b>{len(entries)}곳</b> 직접 지정</span>' if entries
             else '<span class="mp-count">자동 추천</span>')
    render_section("어디서 만날까요?", "비워 두면 알아서 골라드려요. 생각해 둔 곳이 있으면 직접 넣어 비교할 수도 있어요.", aside)
    with st.container(border=True, key="candidate_box"):
        if not entries:
            st.markdown(
                f'<div class="mp-auto">{ICON_SPARK}<div>'
                '<div class="mp-auto-title">후보를 비워 두면 자동으로 골라드려요</div>'
                '<div class="mp-auto-copy">출발지를 기준으로 내장 지하철역 전체를 탐색해 '
                + ('상권 추천 최대 5곳을 비교해요.</div></div></div>' if st.session_state.get('commercial_mode') else '가장 좋은 3곳을 비교해요.</div></div></div>'),
                unsafe_allow_html=True,
            )
        else:
            for j, item in enumerate(entries):
                with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                    st.markdown(
                        f'<div class="mp-candidate"><span class="pin">{j+1}</span>{escape(item["label"])}</div>',
                        unsafe_allow_html=True, width="stretch",
                    )
                    st.button("삭제", key=f"drop_candidate_{j}", on_click=remove_candidate, args=(j,),
                              type="tertiary", icon=":material/close:", help=f"{item['label']} 후보 삭제")
            if len(entries) == 1:
                field_msg("직접 비교하려면 후보가 2곳 이상 필요해요. 하나 더 넣거나 모두 지우고 자동 추천을 받아 보세요.", "warn")
            st.button("모두 지우고 자동 추천 받기", key="clear_candidate_entries", on_click=clear_candidate_list,
                      type="tertiary", icon=":material/auto_awesome:")

        with st.expander("후보 장소 직접 추가하기" if not entries else "후보 더 추가하기", expanded=bool(
                st.session_state.get("candidate_search_hits")
                or st.session_state.get("candidate_search_error")
                or st.session_state.get("map_picker_target") == ("candidate", None)
        )):
            st.text_input(
                "후보 역 또는 장소 이름", key="candidate_search_query",
                placeholder="예: 사당역, 신촌 — 입력 후 Enter", label_visibility="collapsed",
                on_change=do_candidate_search,
            )
            cand_hits = st.session_state.get("candidate_search_hits", [])
            if cand_hits:
                st.selectbox(
                    f"검색 결과 {len(cand_hits)}개", list(range(len(cand_hits))), index=None,
                    placeholder="고르면 바로 후보 장소로 추가돼요",
                    format_func=lambda j, rows=cand_hits: rows[j]["label"],
                    key="candidate_selected_hit", on_change=add_searched_candidate,
                )
            with st.container(horizontal=True, gap="small"):
                st.button("검색", key="candidate_find", on_click=do_candidate_search,
                          icon=":material/search:", width="stretch")
                st.button("지도에서 고르기", key="candidate_map_btn", on_click=open_picker,
                          args=(("candidate", None),), icon=":material/map:", width="stretch")
            if st.session_state.get("candidate_search_error"):
                field_msg(st.session_state["candidate_search_error"], "warn")

            if st.session_state.get("map_picker_target") == ("candidate", None):
                st.caption("지도에서 원하는 위치를 누르고 이름을 적은 뒤 추가하세요.")
                draft = st.session_state.get("map_draft")
                event = st_folium(
                    make_picker_map(center=draft or (37.5665, 126.9780), picked=draft),
                    height=340, use_container_width=True,
                    key=f"candidate_picker_{st.session_state['picker_revision']}",
                    returned_objects=["last_clicked"],
                )
                clicked = event.get("last_clicked") if isinstance(event, dict) else None
                if clicked and "lat" in clicked and "lng" in clicked:
                    st.session_state["map_draft"] = (float(clicked["lat"]), float(clicked["lng"]))
                draft = st.session_state.get("map_draft")
                st.text_input("지도에서 고른 후보 장소 이름", key="map_candidate_label",
                              placeholder="예: 공원 앞, 카페거리")
                if draft:
                    st.caption(f"고른 위치: {draft[0]:.5f}, {draft[1]:.5f}")
                    st.button("이 위치를 후보로 추가", key="add_map_candidate", type="primary",
                              on_click=add_map_candidate_click, icon=":material/add_location_alt:",
                              width="stretch")


initialize_app_state()
render_sidebar()
alpha = st.session_state["alpha_slider"]
beta = st.session_state["beta_slider"]
demo = use_free_mode()

# 결과 화면일 때는 인원 수 위젯을 표시하지 않는다. 인원 수는 saved_person_count에 보관.
if st.session_state.get("page", "input") == "results":
    render_result_page(alpha, beta)
    st.stop()

if st.session_state.get("candidate_feedback"):
    st.toast(st.session_state.pop("candidate_feedback"))

render_header(is_result=False)
st.markdown(
    '<div class="mp-title" role="heading" aria-level="1">각자 출발지만 알려주면 <em>모두에게 좋은</em> 약속 장소를 찾아드려요</div>'
    '<div class="mp-lead">팀원별 이동 시간을 비교해서, 다 같이 빨리 모이면서도 한 사람만 멀리 오지 않는 곳을 추천해요.</div>',
    unsafe_allow_html=True,
)

# 1) 팀원 출발지 — 인원 위젯과 실제 인원 수를 분리: 결과 화면 왕복 시에도 saved_person_count가 기준.
persisted_count = min(8, max(2, int(st.session_state.get("saved_person_count", 4))))
count_widget_key = f"person_count_widget_v8_{st.session_state['person_count_generation']}"
st.session_state["person_count_widget_key"] = count_widget_key
if count_widget_key not in st.session_state:
    st.session_state[count_widget_key] = persisted_count
n = persisted_count
chosen_count = sum(bool(st.session_state.get(f"confirmed_station_{i}")) for i in range(n))
render_section(
    "누가 어디서 출발하나요?", "인원을 고르고, 각자 가까운 역이나 장소를 검색해 주세요.",
    f'<span class="mp-count" aria-live="polite"><b>{chosen_count}</b> / {n}명 입력</span>',
)
st.segmented_control(
    "함께 만날 인원", options=list(range(2, 9)), format_func=lambda v: f"{v}명",
    key=count_widget_key, on_change=change_person_count, required=True, width="stretch",
)
n = min(8, max(2, int(st.session_state.get("saved_person_count", persisted_count))))
st.markdown(
    f'<div class="mp-progress" role="progressbar" aria-label="출발지 입력 진행" aria-valuemin="0" '
    f'aria-valuemax="{n}" aria-valuenow="{chosen_count}"><div style="width:{chosen_count / n * 100:.0f}%"></div></div>',
    unsafe_allow_html=True,
)

people = {}
for i in range(n):
    confirmed = st.session_state.get(f"confirmed_station_{i}")
    people[f"팀원{person_letter(i)}"] = confirmed["name"] if confirmed else ""
# 두 명씩 한 줄: 모바일에서 세로로 쌓여도 A, B, C, D 순서가 유지된다.
for row_start in range(0, n, 2):
    row_cols = st.columns(2, gap="medium")
    for offset, i in enumerate(range(row_start, min(row_start + 2, n))):
        with row_cols[offset]:
            render_person_card(i, n)

# 2) 후보 장소
render_candidate_section()
candidates = [item["label"] for item in st.session_state["candidate_entries"]]

# 3) 추천 기준
render_section("무엇을 더 중요하게 볼까요?", "기본은 '균형'이에요. 놀기 좋은 곳은 수도권 역 주변 식당·카페·여가시설을 함께 평가해요.")
render_weight_control()

# 4) 요약 + 계산
st.markdown('<div style="height:18px"></div>', unsafe_allow_html=True)
ready_count = sum(bool(st.session_state.get(f"confirmed_station_{i}")) for i in range(n))
preset_key = st.session_state.get("weight_preset")
preset_label = WEIGHT_PRESETS[preset_key]["label"] if preset_key else "직접 설정"
fun_mode = preset_key == "fun"
with st.container(border=True, key="cta_box"):
    st.markdown(
        '<div class="mp-chips">'
        f'<span class="mp-chip {"ok" if ready_count == n else "todo"}">출발지 <b>{ready_count}/{n}명</b></span>'
        f'<span class="mp-chip">후보 <b>{("자동 추천 최대 5곳" if fun_mode else "자동 추천 3곳") if not candidates else str(len(candidates)) + "곳 직접 지정"}</b></span>'
        f'<span class="mp-chip">기준 <b>{escape(preset_label)}</b></span>'
        f'<span class="mp-chip">시간 <b>{"지하철 노선도 추정" if demo or fun_mode else "ODsay 대중교통"}</b></span>'
        '</div>',
        unsafe_allow_html=True,
    )
    if not demo and not candidates and not fun_mode:
        field_msg(f"실제 API 모드에서 자동 추천을 계산하면 최대 {3*n}번의 새 ODsay 조회가 발생할 수 있어요.", "warn")
    clicked_calc = st.button("최적의 약속 장소 찾기", type="primary", width="stretch",
                             key="calculate_recommendation", icon=":material/near_me:")
    missing_now = [i for i in st.session_state.get("invalid_people", []) if i < n
                   and not st.session_state.get(f"confirmed_station_{i}")]
    if missing_now and not clicked_calc:
        names = ", ".join(display_name(i) for i in missing_now)
        field_msg(f"{names}의 출발지를 아직 고르지 않았어요. 빨간 표시가 있는 카드를 확인해 주세요.", "err")

if clicked_calc:
    missing_people = [i for i in range(n) if not st.session_state.get(f"confirmed_station_{i}")]
    if missing_people:
        st.session_state["invalid_people"] = missing_people
        st.rerun()
    elif len(candidates) == 1:
        st.error("후보 장소를 2곳 이상 고르거나, 모두 지우고 자동 추천을 이용해 주세요.")
    elif fun_mode and candidates:
        st.error("놀기 좋은 곳은 전체 역을 자동으로 탐색하는 기능이에요. 후보를 모두 지운 뒤 계산해 주세요.")
    elif alpha == 0 and beta == 0:
        st.error("효율성 α와 공정성 β를 동시에 0으로 설정할 수 없어요. 왼쪽 설정 메뉴에서 바꿔 주세요.")
    else:
        try:
            person_overrides = {
                f"팀원{chr(65+i)}": st.session_state[f"confirmed_station_{i}"]["coords"]
                for i in range(n)
            }
            automatic = len(candidates) == 0
            commercial_info, commercial_baseline = {}, None
            if fun_mode:
                auto_places, commercial_baseline, mode = suggest_fun_candidates(person_overrides)
                calculation_candidates = [row["label"] for row in auto_places]
                candidate_overrides = {row["label"]: row["coords"] for row in auto_places}
                commercial_info = {row["label"]: row["commercial"] for row in auto_places}
                matrix = {row["label"]: row["times"] for row in auto_places}
                coords, cand_coords, fallback_note = person_overrides, candidate_overrides, ""
            elif automatic:
                auto_places = suggest_station_candidates(person_overrides, alpha, beta, top_k=3)
                calculation_candidates = [row["label"] for row in auto_places]
                candidate_overrides = {row["label"]: row["coords"] for row in auto_places}
            else:
                auto_places = []
                calculation_candidates = candidates
                candidate_overrides = {
                    row["label"]: row["coords"] for row in st.session_state["candidate_entries"]
                }
            if not fun_mode:
                with st.spinner("팀원별 이동 시간을 계산하고 있어요..."):
                    matrix, coords, cand_coords, mode, fallback_note = compute_time_matrix(
                        people, calculation_candidates, person_overrides, candidate_overrides, use_odsay=not demo,
                    )
            save_calculation_inputs(n)
            st.session_state.pop("show_more_fun_candidates",None)
            st.session_state["invalid_people"] = []
            st.session_state["result"] = {
                "matrix": matrix, "coords": coords, "cand_coords": cand_coords,
                "people": people.copy(), "demo": mode != "odsay", "mode": mode,
                "fallback_note": fallback_note, "auto": automatic,
                "auto_candidates": auto_places,
                "commercial": commercial_info,
                "commercial_baseline": commercial_baseline,
                "origins": {
                    f"팀원{chr(65+i)}": st.session_state[f"confirmed_station_{i}"].get(
                        "display", st.session_state[f"confirmed_station_{i}"]["name"])
                    for i in range(n)
                },
            }
            st.session_state["page"] = "results"
        except Exception as exc:
            st.session_state.pop("result", None)
            st.error(f"계산을 완료하지 못했어요: {exc}")
        else:
            st.rerun()

st.markdown(
    '<div class="mp-footer">역 위치: 공개 수도권 역사 자료 · 일반 장소/지도: © OpenStreetMap contributors. '
    '최신 노선 정보와 실제 이동 시간은 별도 확인이 필요해요.</div>',
    unsafe_allow_html=True,
)
