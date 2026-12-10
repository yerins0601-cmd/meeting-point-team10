"""기존 계산 코드와 분리된 무료 OpenStreetMap + Folium 지도 기능.

1123 UI 개편: 팀원 마커를 입력 카드·결과 그래프와 같은 색의 글자 배지(A, B, C…)로,
추천 장소는 별 배지, 다른 후보는 순위 숫자 배지로 표시한다.
"""
from html import escape

import folium

from engine import SAMPLE_COORDS, haversine_km

# 팀원 고유색 (최대 8명). 색각이상 검증을 거친 범주형 팔레트 순서를 그대로 사용한다.
# 색은 순위가 아니라 사람을 따라간다: 팀원 A는 어느 화면에서든 항상 같은 색.
PERSON_PALETTE = [
    "#2a78d6",  # A blue
    "#eb6834",  # B orange
    "#1baf7a",  # C aqua
    "#eda100",  # D yellow
    "#e87ba4",  # E magenta
    "#008300",  # F green
    "#6250d6",  # G violet
    "#e34948",  # H red
]
# 배지 안 글자색: 배경과의 대비가 더 높은 쪽 (흰색 또는 진한 잉크)
PERSON_TEXT = ["#FFFFFF", "#1C1917", "#1C1917", "#1C1917",
               "#1C1917", "#FFFFFF", "#FFFFFF", "#1C1917"]
# 이전 버전과의 호환용 이름
PERSON_COLORS = PERSON_PALETTE

INK = "#1C1917"
BRAND = "#C2410C"
SEOUL_CENTER = (37.5665, 126.9780)
_FONT = "Pretendard,'Noto Sans KR','Malgun Gothic',system-ui,sans-serif"


def person_color(index):
    """팀원 순번(0부터) → (배경색, 글자색)."""
    i = index % len(PERSON_PALETTE)
    return PERSON_PALETTE[i], PERSON_TEXT[i]


def _badge(text, size, bg, fg, border="#FFFFFF", font_size=13):
    html = (
        f'<div style="width:{size}px;height:{size}px;border-radius:50%;background:{bg};color:{fg};'
        f'display:flex;align-items:center;justify-content:center;font:800 {font_size}px/1 {_FONT};'
        f'border:2px solid {border};box-shadow:0 1px 5px rgba(28,25,23,.35);box-sizing:border-box">'
        f'{text}</div>'
    )
    return folium.DivIcon(html=html, icon_size=(size, size), icon_anchor=(size // 2, size // 2))


_STAR_SVG = (
    '<svg width="18" height="18" viewBox="0 0 24 24" fill="#FFFFFF" aria-hidden="true">'
    '<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 '
    '.294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 '
    '0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 '
    '.294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z"/></svg>'
)


def new_osm_map(center=SEOUL_CENTER, zoom=12):
    """기본 지도: 별도 지도 API 키나 결제가 필요하지 않음 (한글 지명이 보이는 OSM 기본 타일)."""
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
            tooltip="지금 고른 위치",
            popup=folium.Popup(
                f"지정 좌표: {picked[0]:.6f}, {picked[1]:.6f}", max_width=260,
            ),
            icon=_badge("✓", 32, BRAND, "#FFFFFF", font_size=16),
        ).add_to(m)
    return m


def picker_center(kind, target, people, overrides):
    """기존에 직접 고른 점이 있으면 그 점을 먼저 보여준다."""
    selected = overrides.get(kind, {}).get(target)
    if selected is not None:
        return selected
    name = people.get(target, "") if kind == "people" else target
    return SAMPLE_COORDS.get(name, SEOUL_CENTER)


def make_result_map(people, coords, cand_coords, best_place, ranking=None, names=None,
                    star_label="★ 최적 약속 장소"):
    """출발지·후보지 마커와 출발지→추천지 직선 연결을 표시한다.

    Folium PolyLine은 실제 도로/대중교통 경로가 아니라 두 좌표의 직선이다.
    ranking: 순위대로 정렬된 장소 이름 목록 (있으면 다른 후보 마커에 순위 숫자를 표시)
    names: {'팀원A': '지수', …} 표시용 이름 (없으면 '팀원A')
    best_place: ★로 표시하고 팀원 연결선을 그을 장소 (1124(2): 사용자가 고른 2·3위일 수도 있음)
    """
    if best_place not in cand_coords:
        raise ValueError("추천 장소의 좌표가 없습니다.")

    center = cand_coords[best_place]
    m = new_osm_map(center)
    lines = folium.FeatureGroup(name="직선 연결 (실제 경로 아님)", show=True)
    people_layer = folium.FeatureGroup(name="팀원 출발지", show=True)
    candidates_layer = folium.FeatureGroup(name="추천 장소 / 다른 후보", show=True)
    all_points = [center]
    rank_of = {name: i + 1 for i, name in enumerate(ranking or [])}

    # 두 위치를 잇는 직선: 교통수단이 실제 이동할 경로를 의미하지 않는다.
    for i, (person, latlon) in enumerate(coords.items()):
        bg, fg = person_color(i)
        letter = str(person)[-1]
        label = str((names or {}).get(person) or person)
        origin_name = people.get(person, "(이름 없음)")
        distance = haversine_km(latlon, center)
        folium.PolyLine(
            [list(latlon), list(center)], color=bg,
            weight=3, opacity=0.9, dash_array="6, 8",
            tooltip=f"{escape(label)} → {escape(str(best_place))}: 직선 연결 (실제 이동 경로 아님)",
            popup=folium.Popup(
                f"<b>{escape(label)} → {escape(str(best_place))}</b><br>"
                f"직선거리: {distance:.2f} km<br>실제 도로/대중교통 경로 아님",
                max_width=300,
            ),
        ).add_to(lines)
        folium.Marker(
            location=list(latlon),
            tooltip=f"출발지 · {escape(label)}: {escape(str(origin_name))}",
            popup=folium.Popup(
                f"<b>출발지: {escape(label)}</b><br>"
                f"장소: {escape(str(origin_name))}<br>"
                f"위도: {latlon[0]:.6f}<br>경도: {latlon[1]:.6f}",
                max_width=300,
            ),
            icon=_badge(escape(letter), 30, bg, fg),
        ).add_to(people_layer)
        all_points.append(latlon)

    for place, latlon in cand_coords.items():
        is_best = place == best_place
        if is_best:
            icon = folium.DivIcon(
                html=(
                    f'<div style="width:42px;height:42px;border-radius:50%;background:{INK};'
                    f'display:flex;align-items:center;justify-content:center;border:3px solid {BRAND};'
                    'box-shadow:0 2px 8px rgba(28,25,23,.45);box-sizing:border-box">'
                    f'{_STAR_SVG}</div>'
                ),
                icon_size=(42, 42), icon_anchor=(21, 21),
            )
        else:
            icon = _badge(str(rank_of.get(place, "·")), 26, "#FFFFFF", INK, border=INK, font_size=12)
        folium.Marker(
            location=list(latlon),
            tooltip=(f"{star_label}: " if is_best else f"추천 {rank_of.get(place, '')}위: ") + escape(str(place)),
            popup=folium.Popup(
                f"<b>{escape(star_label) if is_best else '다른 후보 장소'}</b><br>"
                f"장소: {escape(str(place))}<br>"
                f"위도: {latlon[0]:.6f}<br>경도: {latlon[1]:.6f}",
                max_width=300,
            ),
            icon=icon,
            z_index_offset=1000 if is_best else 0,
        ).add_to(candidates_layer)
        all_points.append(latlon)

    lines.add_to(m)
    people_layer.add_to(m)
    candidates_layer.add_to(m)
    folium.LayerControl(collapsed=True).add_to(m)
    # 모든 출발지 및 후보 장소가 보이도록 자동 축척 설정
    if len(all_points) > 1:
        m.fit_bounds(all_points, padding=(32, 32), max_zoom=15)
    return m
