"""Generate a small offline station_commercial.csv from real public CSV files.

Stores: small-business public store coordinates and industry names.
Population: Seoul commercial-area weekday counts (latest complete quarter).
Areas: Seoul commercial-area IDs and EPSG:5181 centroid coordinates.
No missing population is imputed; output contains only matched stations.
"""
import argparse
from pathlib import Path
from zipfile import ZipFile
from io import BytesIO
import re
import subprocess
import shutil

import numpy as np
import pandas as pd

def read_csv_bytes(data):
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            return pd.read_csv(BytesIO(data), encoding=enc, dtype=str, low_memory=False)
        except UnicodeDecodeError:
            pass
    raise ValueError("CSV 인코딩을 확인해 주세요 (UTF-8 또는 CP949).")


def read_data(paths):
    frames = []
    for p in paths:
        p = Path(p)
        if p.suffix.lower() == ".zip":
            with ZipFile(p) as z:
                for n in z.namelist():
                    if n.lower().endswith(".csv") and not n.startswith("__MACOSX/"):
                        frames.append(read_csv_bytes(z.read(n)))
        else:
            frames.append(read_csv_bytes(p.read_bytes()))
    if not frames:
        raise ValueError("CSV 원본이 없습니다. ZIP 파일에 CSV가 포함되어 있는지 확인하세요.")
    return pd.concat(frames, ignore_index=True)


def col(df,*names):
    norm = lambda v: re.sub(r"[\s_\-]", "", str(v).lstrip("\ufeff")).lower()
    lookup = {norm(c): c for c in df.columns}
    for name in names:
        if norm(name) in lookup:
            return df[lookup[norm(name)]]
    raise ValueError(f"필수 열 없음: {names[0]}")


def number(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False), errors="coerce")


def haversine_vector(lat, lon, lats, lons):
    dlat = np.radians(lats-lat)
    dlon = np.radians(lons-lon)
    a = np.sin(dlat/2)**2 + np.cos(np.radians(lat))*np.cos(np.radians(lats))*np.sin(dlon/2)**2
    return 6371000*2*np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def prepare_stores(stores):
    # When region metadata is present, reject an accidentally partial Seoul snapshot.
    try:
        seoul = col(stores,"시도명").fillna("").str.contains("서울",regex=False)
        districts = col(stores,"시군구명")
    except ValueError:
        pass
    else:
        if districts[seoul].nunique() < 25:
            raise ValueError("서울 25개 자치구 전체 상가정보 파일이 필요합니다. 일부 자치구 누락을 점포 0개로 처리할 수 없습니다.")
    # De-duplicate the official unique business ID, including overlapping source files.
    ident = col(stores, "상가업소번호")
    stores = stores.loc[~ident.duplicated()].copy()
    lat = number(col(stores, "위도", "lat")); lon = number(col(stores, "경도", "lon"))
    major = col(stores, "상권업종대분류명").fillna("")
    mid = col(stores, "상권업종중분류명").fillna("")
    minor = col(stores, "상권업종소분류명").fillna("")
    food = major.str.contains("음식", regex=False) | minor.str.contains("카페|커피", regex=True)
    leisure = ~food & (major.str.contains("예술|스포츠|여가", regex=True) | (mid+" "+minor).str.contains("영화관|노래방|오락|PC방|공연|전시|볼링|백화점|쇼핑센터|쇼핑몰", regex=True))
    valid = lat.between(33,39) & lon.between(124,132) & (food|leisure)
    return pd.DataFrame({"lat":lat, "lon":lon, "food":food, "leisure":leisure, "category":major+"/"+mid}).loc[valid].reset_index(drop=True)


def prepare_population(pop, areas, quarter=None):
    q = col(pop,"기준_년분기_코드","STDR_YYQU_CD").astype(str).str.strip()
    quarter = str(quarter) if quarter else max(q[q.str.fullmatch(r"\d{5}",na=False)], default="")
    if not quarter:
        raise ValueError("기준 분기를 찾을 수 없습니다.")
    pop = pop.loc[q == quarter].copy()
    code = col(pop,"상권_코드","TRDAR_CD").astype(str).str.strip()
    days = [number(col(pop,f"{ko}요일_유동인구_수",f"{en}_FLPOP_CO")) for ko,en in zip("월화수목금토일",["MON","TUES","WED","THUR","FRI","SAT","SUN"])]
    df = pd.DataFrame({"code":code,"weekday":sum(days[:5])/5,"weekend":sum(days[5:])/2})
    df = df.dropna().query("weekday > 0 and weekend >= 0")
    if df.code.duplicated().any():
        raise ValueError("동일 분기의 상권 코드가 중복되어 있습니다. 한 분기 원본을 확인하세요.")
    acode = col(areas,"상권_코드","TRDAR_CD").astype(str).str.strip()
    area_name = col(areas,"상권_코드_명","TRDAR_CD_NM").fillna("").astype(str)
    try:
        alat = number(col(areas,"위도","lat")); alon=number(col(areas,"경도","lon"))
    except ValueError:
        x=number(col(areas,"엑스좌표_값","XCNTS_VALUE")); y=number(col(areas,"와이좌표_값","YDNTS_VALUE"))
        try:
            from pyproj import Transformer
            alon,alat=Transformer.from_crs("EPSG:5181","EPSG:4326",always_xy=True).transform(x.to_numpy(),y.to_numpy())
        except ImportError:
            if not shutil.which("gdaltransform"):
                raise ValueError("좌표 변환에는 pyproj 또는 gdaltransform이 필요합니다.")
            valid = x.notna() & y.notna()
            coord_input = "\n".join(f"{a} {b}" for a,b in zip(x[valid],y[valid]))+"\n"
            converted = subprocess.run(["gdaltransform","-s_srs","EPSG:5181","-t_srs","EPSG:4326"], input=coord_input, text=True, capture_output=True, check=True)
            pairs = [tuple(map(float,line.split()[:2])) for line in converted.stdout.splitlines()]
            alon,alat=np.full(len(x),np.nan),np.full(len(x),np.nan)
            alon[valid.to_numpy()],alat[valid.to_numpy()]=np.array(pairs).T
    geo=pd.DataFrame({"code":acode,"area_name":area_name,"lat":alat,"lon":alon}).dropna()
    try:
        geo["area_type"] = col(areas,"상권_구분_코드","TRDAR_SE_CD")
    except ValueError:
        geo["area_type"] = ""
    geo=geo[geo.lat.between(37,38) & geo.lon.between(126,128)].drop_duplicates("code")
    matched=df.merge(geo,on="code",how="inner",validate="one_to_one")
    if matched.empty:
        raise ValueError("유동인구와 영역 데이터의 상권 코드가 연결되지 않았어요. 같은 기준의 자료를 사용하세요.")
    matched["ratio"]=matched.weekend/matched.weekday
    return matched,quarter


def percentile(series):
    # Empirical percentile on the full covered station set, not just a user's three candidates.
    return (series.rank(method="average",pct=True)*100).where(series>0,0)


# Actual service-industry classes in Seoul's 100 daily-life industries.
FOOD_CODES = {f"CS10000{i}" for i in range(1,10)} | {"CS100010"}
LEISURE_CODES = {"CS200016", "CS200017", "CS200018", "CS200019", "CS200020", "CS200021",
                 "CS200037", "CS200039", "CS200041", "CS300011", "CS300012", "CS300014",
                 "CS300015", "CS300017", "CS300020", "CS300021", "CS300022", "CS300026", "CS300041"}


def build_aggregated(stores,pop,areas,quarter=None,catalog=None):
    """Build from the official Seoul stores-by-district dataset, not individual storefront coordinates.

    A station's proxy is the sum of distinct commercial-area codes with centroids within 500m,
    excluding tourist special areas to reduce overlap. It is not an exact radius count.
    Both stores and population must be from the same quarter.
    """
    q = col(stores,"기준_년분기_코드","STDR_YYQU_CD").astype(str).str.strip()
    pq = col(pop,"기준_년분기_코드","STDR_YYQU_CD").astype(str).str.strip()
    common = set(q[q.str.fullmatch(r"\d{5}",na=False)]) & set(pq[pq.str.fullmatch(r"\d{5}",na=False)])
    quarter = str(quarter) if quarter else max(common,default="")
    if quarter not in common:
        raise ValueError("점포와 유동인구의 공통 기준 분기가 없습니다.")
    st=stores.loc[q==quarter].copy()
    area_col=col(st,"상권_코드","TRDAR_CD").astype(str).str.strip()
    service=col(st,"서비스_업종_코드","SVC_INDUTY_CD").astype(str).str.strip()
    counts=number(col(st,"점포_수","STOR_CO"))+number(col(st,"프랜차이즈_점포_수","FRC_STOR_CO"))
    tab=pd.DataFrame({"code":area_col,"service":service,"count":counts}).dropna()
    if tab.duplicated(["code","service"]).any():
        raise ValueError("점포 데이터의 상권·업종 코드 조합이 중복됩니다.")
    if (tab['count']<0).any():
        raise ValueError("음수 점포 수를 확인하세요.")
    covered=set(tab.code)
    selected=tab.loc[tab.service.isin(FOOD_CODES | LEISURE_CODES) & (tab['count']>0)].copy()
    selected['food']=selected.service.isin(FOOD_CODES)
    selected['leisure']=selected.service.isin(LEISURE_CODES)
    areas,quarter=prepare_population(pop,areas,quarter)
    # Tourist special districts can overlap ordinary retail areas and inflate summed counts.
    areas=areas.loc[areas.code.isin(covered) & (areas.area_type!="U")].reset_index(drop=True)
    if areas.empty:
        raise ValueError("점포·인구·영역 자료의 상권 코드가 연결되지 않았습니다.")
    if catalog is None:
        from station_catalog import load_catalog
        catalog=load_catalog()
    records=[]
    for hit in catalog:
        lat,lon=float(hit['lat']),float(hit['lon'])
        distances=haversine_vector(lat,lon,areas.lat.to_numpy(),areas.lon.to_numpy())
        idx=np.flatnonzero(distances<=500)
        if len(idx)==0:
            continue
        near=areas.iloc[idx]
        inds=selected.loc[selected.code.isin(near.code)]
        closest=int(idx[np.argmin(distances[idx])]); nearest=areas.iloc[closest]
        weekday=float(near.weekday.sum()); weekend=float(near.weekend.sum())
        records.append({"station":hit['name'],"lat":round(lat,6),"lon":round(lon,6),
            "food_count":int(inds.loc[inds.food,'count'].sum()),"leisure_count":int(inds.loc[inds.leisure,'count'].sum()),
            "diversity":int(inds.service.nunique()),"weekend_index":weekend,"weekend_ratio":weekend/weekday,
            "area_name":nearest.area_name,"area_code":nearest.code,"area_distance_m":round(float(distances[closest])),
            "area_count":len(idx),"area_codes":";".join(sorted(near.code.astype(str))),
            "population_quarter":quarter,"store_period":quarter,"data_method":"seoul_district"})
    out=pd.DataFrame(records)
    if out.empty:
        raise ValueError("500m 내에 집계 가능한 상권이 없어요.")
    out=out.drop_duplicates(['lat','lon'])
    for source,score in [("food_count","food_score"),("leisure_count","leisure_score"),("diversity","diversity_score"),("weekend_index","weekend_score"),("weekend_ratio","ratio_score")]:
        out[score]=percentile(out[source]).round(3)
    return out


def build(stores,pop,areas,quarter=None,store_period="미기재",catalog=None):
    stores=prepare_stores(stores); areas,quarter=prepare_population(pop,areas,quarter)
    if stores.empty:
        raise ValueError("음식·여가 업종 점포가 없습니다. 원본 범위와 업종 열을 확인하세요.")
    if catalog is None:
        from station_catalog import load_catalog
        catalog=load_catalog()
    records=[]
    slat=stores.lat.to_numpy(); slon=stores.lon.to_numpy()
    for hit in catalog:
        lat,lon=float(hit["lat"]),float(hit["lon"])
        d=haversine_vector(lat,lon,areas.lat.to_numpy(),areas.lon.to_numpy())
        i=int(np.argmin(d))
        if d[i]>500: # Do not substitute distant districts for unobserved areas.
            continue
        a=areas.iloc[i]
        rough=(np.abs(slat-lat)<.005)&(np.abs(slon-lon)<.007)
        idx=np.flatnonzero(rough)
        near=stores.iloc[idx[haversine_vector(lat,lon,slat[idx],slon[idx])<=500]]
        records.append({"station":hit["name"],"lat":round(lat,6),"lon":round(lon,6),
            "food_count":int(near.food.sum()),"leisure_count":int(near.leisure.sum()),"diversity":int(near.category.nunique()),
            "weekend_index":float(a.weekend),"weekend_ratio":float(a.ratio),"area_name":a.area_name,"area_code":a.code,
            "area_distance_m":round(float(d[i])),"population_quarter":quarter,"store_period":store_period})
    out=pd.DataFrame(records)
    if out.empty:
        raise ValueError("500m 이내에 상권 중심점이 있는 역이 없습니다.")
    out=out.drop_duplicates(["lat","lon"])
    for source,score in [("food_count","food_score"),("leisure_count","leisure_score"),("diversity","diversity_score"),("weekend_index","weekend_score"),("weekend_ratio","ratio_score")]:
        out[score]=percentile(out[source]).round(3)
    return out


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stores",nargs="+",required=True,help="상가정보 CSV 또는 ZIP (서울 파일 포함)")
    ap.add_argument("--population",required=True,help="길단위인구-상권 CSV")
    ap.add_argument("--areas",required=True,help="영역-상권 CSV")
    ap.add_argument("--quarter",help="예: 20262")
    ap.add_argument("--store-period",default="미기재",help="개별 상가 데이터 기준일 (예: 2026-06-30)")
    ap.add_argument("--aggregate",action="store_true",help="서울시 점포-상권 공공 집계 CSV를 사용")
    ap.add_argument("--output",default=str(Path(__file__).with_name("station_commercial.csv")))
    a=ap.parse_args()
    stores,pop,areas=read_data(a.stores),read_data([a.population]),read_data([a.areas])
    out=build_aggregated(stores,pop,areas,a.quarter) if a.aggregate else build(stores,pop,areas,a.quarter,a.store_period)
    out.to_csv(a.output,index=False,encoding="utf-8-sig")
    print(f"{len(out)}개 역의 실제 상권 데이터를 {a.output}에 저장했습니다.")


if __name__=="__main__":
    main()
