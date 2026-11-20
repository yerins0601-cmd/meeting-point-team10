"""기존 Streamlit 앱에 무료 OSM 지도와 마우스 좌표 선택을 추가."""
import os

import pandas as pd
import streamlit as st
from streamlit_folium import st_folium

from engine import SAMPLE_COORDS, build_time_matrix, recommend_reason, score_candidates
from map_utils import make_picker_map, make_result_map, picker_center

st.set_page_config(page_title="우리 어디서 만날까?", page_icon="📍", layout="wide")
st.title("📍 우리 어디서 만날까?")
st.caption("십진수 10조 · 약속 장소 중간 지점 추천 프로그램")


def secret(name):
    try:
        return st.secrets.get(name, os.getenv(name, ""))
    except Exception:
        return os.getenv(name, "")


if "picked_coords" not in st.session_state:
    st.session_state["picked_coords"] = {"people": {}, "candidates": {}}

with st.sidebar:
    st.header("설정")
    demo = st.toggle("시연 모드 (무료 추정 시간)", value=True)
    st.caption("무료 시연 모드는 별도 API 키 없이 거리 기반 추정 시간을 사용합니다.")
    alpha = st.slider("효율성 가중치 α", 0.0, 3.0, 1.0, 0.1)
    beta = st.slider("공정성 가중치 β", 0.0, 3.0, 1.0, 0.1)
    if not demo:
        st.warning(
            "기존 Kakao/ODsay API 모드입니다. 지도는 계속 무료 OSM을 쓰지만, "
            "이동 시간 API는 각 서비스의 호출 한도/요금 정책이 적용될 수 있습니다. "
            "완전 무료 지도 시연은 스위치를 켜 두세요."
        )

st.subheader("출발지와 후보 장소 입력")
n = int(st.number_input("인원 수", min_value=2, max_value=8, value=4))
defaults = ["강남역", "홍대입구역", "서울역", "잠실역"]
people = {}
cols = st.columns(2)
for i in range(n):
    person = f"팀원{chr(65+i)}"
    with cols[i % 2]:
        people[person] = st.text_input(
            f"팀원 {chr(65+i)} 출발지",
            value=defaults[i] if i < len(defaults) else "",
            key=f"start_{i}",
        ).strip()

candidate_text = st.text_input(
    "후보 장소 (쉼표로 구분, 최소 2곳)",
    value="서울대입구역, 신촌, 이태원, 사당역",
)
candidates = [x.strip() for x in candidate_text.split(",") if x.strip()]

if demo:
    st.caption(
        "예시 장소는 이름만으로 계산 가능: " + ", ".join(SAMPLE_COORDS)
        + " · 다른 장소는 아래 지도에서 직접 위치를 지정하세요."
    )

with st.expander("🖱️ 지도에서 출발지/후보 위치 직접 선택 (선택 기능)", expanded=False):
    st.write(
        "**위치 지정 방법:** 먼저 아래에서 팀원 또는 후보 장소를 선택하고, "
        "지도에서 원하는 위치를 한 번 클릭하세요. 표시된 좌표가 계산에 사용됩니다."
    )
    st.caption(
        "텍스트 입력한 장소명보다 지도에서 고른 좌표가 우선합니다. "
        "직접 선택한 장소는 무료 시연 모드에서도 사용할 수 있습니다."
    )
    targets = [("people", p) for p in people] + [("candidates", c) for c in candidates]

    if targets:
        def target_label(x):
            kind, target = x
            return f"출발지 · {target} ({people[target]})" if kind == "people" else f"후보 장소 · {target}"

        kind, target = st.selectbox("지도로 지정할 위치", targets, format_func=target_label)
        picked = st.session_state["picked_coords"].get(kind, {}).get(target)
        center = picker_center(kind, target, people, st.session_state["picked_coords"])
        picker_map = make_picker_map(center=center, picked=picked)
        event = st_folium(
            picker_map,
            height=360,
            use_container_width=True,
            key=f"picker_{kind}_{target}",
            returned_objects=["last_clicked"],
        )
        clicked = event.get("last_clicked") if isinstance(event, dict) else None
        if clicked and "lat" in clicked and "lng" in clicked:
            new_point = (float(clicked["lat"]), float(clicked["lng"]))
            # 같은 좌표로 rerun되지 않도록 검사
            if picked is None or any(abs(x - y) > 1e-9 for x, y in zip(new_point, picked)):
                st.session_state["picked_coords"][kind][target] = new_point
                st.rerun()

        picked = st.session_state["picked_coords"].get(kind, {}).get(target)
        if picked:
            st.success(f"✅ {target} 지정 완료: 위도 {picked[0]:.6f}, 경도 {picked[1]:.6f}")
            if st.button("이 위치의 지도 선택 취소", key=f"clear_{kind}_{target}"):
                st.session_state["picked_coords"][kind].pop(target, None)
                st.rerun()
        else:
            st.info("아직 이 위치의 좌표를 지정하지 않았습니다. 지도에서 원하는 곳을 클릭하세요.")

    assigned = []
    for person, point in st.session_state["picked_coords"]["people"].items():
        if person in people:
            assigned.append(f"{person}: {point[0]:.5f}, {point[1]:.5f}")
    for place, point in st.session_state["picked_coords"]["candidates"].items():
        if place in candidates:
            assigned.append(f"{place}: {point[0]:.5f}, {point[1]:.5f}")
    if assigned:
        st.caption("현재 지도 지정 위치 — " + " | ".join(assigned))

if st.button("📊 최적 장소 계산하기", type="primary", use_container_width=True):
    if not all(people.values()):
        st.error("모든 팀원의 출발지를 입력하세요.")
    elif len(candidates) < 2 or len(set(candidates)) != len(candidates):
        st.error("서로 다른 후보 장소를 2개 이상 입력하세요.")
    elif alpha == 0 and beta == 0:
        st.error("α와 β를 동시에 0으로 설정할 수 없습니다.")
    else:
        try:
            # 선택 좌표는 이름 검색 대신 사용할 뿐, 원본 시간 행렬 및 점수식은 유지한다.
            overrides = {
                "people": {
                    p: v for p, v in st.session_state["picked_coords"]["people"].items()
                    if p in people
                },
                "candidates": {
                    c: v for c, v in st.session_state["picked_coords"]["candidates"].items()
                    if c in candidates
                },
            }
            with st.spinner("이동 시간을 계산하고 있습니다..."):
                matrix, coords, cand_coords = build_time_matrix(
                    people,
                    candidates,
                    kakao_key=secret("KAKAO_REST_KEY") if not demo else "",
                    odsay_key=secret("ODSAY_API_KEY") if not demo else "",
                    demo=demo,
                    coord_overrides=overrides,
                )
            st.session_state["result"] = {
                "matrix": matrix,
                "coords": coords,
                "cand_coords": cand_coords,
                "people": people.copy(),
                "demo": demo,
            }
        except Exception as e:
            st.session_state.pop("result", None)
            st.error(f"계산 실패: {e}")

if "result" in st.session_state:
    result = st.session_state["result"]
    matrix = result["matrix"]
    coords = result["coords"]
    cand_coords = result["cand_coords"]
    people_at_calculation = result["people"]
    df = score_candidates(matrix, alpha, beta)
    best = str(df.iloc[0]["장소"])

    st.success(f"🏆 최고 추천 장소: {best}")
    st.write(recommend_reason(df))
    if result["demo"]:
        st.warning("무료 추정 결과: 직선거리 기반의 시간 추정값이며 실제 대중교통 소요 시간이 아닙니다.")
    else:
        st.info("기존 ODsay 이동 시간 API 결과입니다. 실시간 교통 상황을 보장하지 않습니다.")
    st.caption("위치를 새로 입력하거나 지도에서 다시 지정한 경우 '최적 장소 계산하기'를 다시 눌러 주세요.")

    left, right = st.columns([1.2, 1])
    with left:
        st.subheader("🗺️ 출발지와 최적 약속 장소")
        result_map = make_result_map(people_at_calculation, coords, cand_coords, best)
        st_folium(
            result_map,
            height=490,
            use_container_width=True,
            key="result_osm_map",
            returned_objects=[],
        )
        st.caption(
            "🔵 등 색상 마커 = 출발지 · 🟢 별 마커 = 최적 장소 · 회색 = 다른 후보. "
            "점선은 직선 연결이며 실제 도로/대중교통 경로가 아닙니다. "
            "마커를 클릭하면 상세 정보가 표시됩니다."
        )
    with right:
        st.subheader("📋 후보 장소별 상세 분석")
        st.dataframe(
            df,
            use_container_width=True,
            hide_index=True,
            column_config={"최종 점수": st.column_config.NumberColumn(format="%.1f")},
        )

    st.subheader("⚖️ 가중치 실험")
    if st.checkbox("가중치 변화에 따른 1위 비교"):
        rows = []
        for a in (0, 0.5, 1, 1.5, 2):
            for b in (0, 0.5, 1, 2, 3):
                if a == 0 and b == 0:
                    continue
                top = score_candidates(matrix, a, b).iloc[0]
                rows.append({"α": a, "β": b, "1위": top["장소"]})
        st.dataframe(
            pd.DataFrame(rows).pivot(index="α", columns="β", values="1위"),
            use_container_width=True,
        )
else:
    st.info("출발지를 확인한 뒤 '최적 장소 계산하기'를 누르면 무료 지도가 아래에 표시됩니다.")
