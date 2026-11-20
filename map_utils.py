"""기존 계산 코드와 분리된 무료 OpenStreetMap + Folium 지도 기능."""
from html import escape

import folium

from engine import SAMPLE_COORDS, haversine_km

# Folium이 지원하는 Marker 색상들 (최대 8명)
PERSON_COLORS = ["blue", "red", "purple", "orange", "cadetblue", "darkred", "pink", "darkpurple"]
SEOUL_CENTER = (37.5665, 126.9780)


def new_osm_map(center=SEOUL_CENTER, zoom=12):
    """기본 지도: 별도 지도 API 키나 결제가 필요하지 않음."""
    return folium.Map(
        location=list(center), zoom_start=zoom, tiles="OpenStreetMap",
        control_scale=True, zoom_control=True,
    )


def make_picker_map(center=SEOUL_CENTER, picked=None):
    """st_folium(last_clicked)으로 클릭할 좌표를 선택하기 위한 지도."""
    m = new_osm_map(center, zoom=12)
    if picked is not None:
        folium.Marker(
            location=picked,
            tooltip="현재 지정한 위치",
            popup=folium.Popup(
                f"지정 좌표: {picked[0]:.6f}, {picked[1]:.6f}", max_width=260,
            ),
            icon=folium.Icon(color="green", icon="ok-sign"),
        ).add_to(m)
    return m


def picker_center(kind, target, people, overrides):
    """기존에 직접 고른 점이 있으면 그 점을 먼저 보여준다."""
    selected = overrides.get(kind, {}).get(target)
    if selected is not None:
        return selected
    name = people.get(target, "") if kind == "people" else target
    return SAMPLE_COORDS.get(name, SEOUL_CENTER)


def make_result_map(people, coords, cand_coords, best_place):
    """출발지·후보지 마커와 출발지→추천지 직선 연결을 표시한다.

    Folium PolyLine은 실제 도로/대중교통 경로가 아니라 두 좌표의 직선이다.
    """
    if best_place not in cand_coords:
        raise ValueError("추천 장소의 좌표가 없습니다.")

    center = cand_coords[best_place]
    m = new_osm_map(center)
    lines = folium.FeatureGroup(name="직선 연결 (실제 경로 아님)", show=True)
    people_layer = folium.FeatureGroup(name="참가자 출발지", show=True)
    candidates_layer = folium.FeatureGroup(name="후보 장소 / 추천 장소", show=True)
    all_points = [center]

    # 두 위치를 잇는 직선: 교통수단이 실제 이동할 경로를 의미하지 않는다.
    for i, (person, latlon) in enumerate(coords.items()):
        color = PERSON_COLORS[i % len(PERSON_COLORS)]
        origin_name = people.get(person, "(이름 없음)")
        distance = haversine_km(latlon, center)
        folium.PolyLine(
            [list(latlon), list(center)], color=color,
            weight=3, opacity=0.85, dash_array="7, 7",
            tooltip=f"{escape(str(person))} → {escape(str(best_place))}: 직선 연결 (실제 이동 경로 아님)",
            popup=folium.Popup(
                f"<b>{escape(str(person))} → {escape(str(best_place))}</b><br>"
                f"직선거리: {distance:.2f} km<br>실제 도로/대중교통 경로 아님",
                max_width=300,
            ),
        ).add_to(lines)
        folium.Marker(
            location=list(latlon),
            tooltip=f"출발지 · {escape(str(person))}: {escape(str(origin_name))}",
            popup=folium.Popup(
                f"<b>출발지: {escape(str(person))}</b><br>"
                f"장소: {escape(str(origin_name))}<br>"
                f"위도: {latlon[0]:.6f}<br>경도: {latlon[1]:.6f}",
                max_width=300,
            ),
            icon=folium.Icon(color=color, icon="home"),
        ).add_to(people_layer)
        all_points.append(latlon)

    for place, latlon in cand_coords.items():
        is_best = place == best_place
        folium.Marker(
            location=list(latlon),
            tooltip=("★ 최적 약속 장소: " if is_best else "후보 장소: ") + escape(str(place)),
            popup=folium.Popup(
                f"<b>{'★ 최적 약속 장소' if is_best else '후보 장소'}</b><br>"
                f"장소: {escape(str(place))}<br>"
                f"위도: {latlon[0]:.6f}<br>경도: {latlon[1]:.6f}",
                max_width=300,
            ),
            icon=folium.Icon(
                color="green" if is_best else "lightgray",
                icon="star" if is_best else "info-sign",
            ),
        ).add_to(candidates_layer)
        all_points.append(latlon)

    lines.add_to(m)
    people_layer.add_to(m)
    candidates_layer.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    # 모든 출발지 및 후보 장소가 보이도록 자동 축척 설정
    if len(all_points) > 1:
        m.fit_bounds(all_points, padding=(28, 28), max_zoom=15)
    return m
