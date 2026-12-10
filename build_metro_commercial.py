"""Prepare comparable 500m shop counts from public nationwide SBIZ store coordinates.

Run only when refreshing data; the app ships with the small aggregate CSV.
Seoul's older population metrics can be retained for reference, but are not
used in the cross-region ranking because equivalent data is not available.
"""
import argparse
from pathlib import Path
from zipfile import ZipFile
import math
import pandas as pd
import numpy as np
from scipy.spatial import cKDTree

REGIONS = ('서울','경기','인천','충남','강원') # Includes the endpoints of the bundled rail catalog.
COLS = ['상가업소번호','상권업종대분류명','상권업종소분류코드','상권업종소분류명','시도명','시군구명','경도','위도']
LEISURE = {'R10306','R10308','R10309','R10310','R10312','R10313','R10314','R10316',
           'R10402','R10404','R10405','R10406','R10407','R10409','R10414','R10499'}
SHOP = {'G20901','G20902','G20903','G20904','G20905','G20907','G20910','G20911',
        'G21301','G21302','G21303','G21304','G21306','G21503','G21701','G21801','G21802','G21901','G20499'}
FOOD_EXCLUDE = {'I20701','I21101','I21102'} # employer cafeterias and adult entertainment bars
RADIUS_M = 500
METRO_WEIGHTS = {'food_score': .60, 'leisure_score': .25, 'diversity_score': .15}
SCALES = {'food_score': 150.0, 'leisure_score': 80.0, 'diversity_score': 25.0}


def saturation(n, scale):
    return 100 * (1 - math.exp(-max(0, n) / scale))


def point_xyz(lat, lon):
    lat,lon=np.radians(lat),np.radians(lon)
    return np.column_stack((np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)))


def extract_snapshot(zip_path):
    frames=[]; summary=[]; periods=set()
    with ZipFile(zip_path) as z:
        for region in REGIONS:
            matches=[n for n in z.namelist() if f'_{region}_' in n and n.lower().endswith('.csv') and not n.startswith('__MACOSX/')]
            if len(matches)!=1:
                raise ValueError(f'{region} 원본 CSV 누락 또는 중복')
            name=matches[0];periods.add(Path(name).stem.rsplit('_',1)[-1]); total=valid=0
            with z.open(name) as fh:
                for df in pd.read_csv(fh,encoding='utf-8-sig',usecols=COLS,dtype=str,chunksize=100000):
                    total+=len(df)
                    lat=pd.to_numeric(df['위도'],errors='coerce'); lon=pd.to_numeric(df['경도'],errors='coerce')
                    ok=lat.between(33,39) & lon.between(124,132) & df['상가업소번호'].notna()
                    valid+=int(ok.sum())
                    df=df.loc[ok].copy(); df['lat']=lat[ok]; df['lon']=lon[ok]
                    code=df['상권업종소분류코드']; food=df['상권업종대분류명'].eq('음식') & ~code.isin(FOOD_EXCLUDE)
                    df['group']=np.select([food,code.isin(LEISURE),code.isin(SHOP)],['food','leisure','shop'],default='other')
                    frames.append(df[['상가업소번호','상권업종소분류코드','상권업종소분류명','시도명','시군구명','lat','lon','group']])
            summary.append({'region':region,'source_file':name,'rows':total,'valid_coordinate_rows':valid})
    if len(periods)!=1:raise ValueError('지역별 기준 데이터 기간이 일치하지 않아요.')
    stores=pd.concat(frames,ignore_index=True).drop_duplicates('상가업소번호')
    return stores,summary,periods.pop()


def build_metro(stores,catalog,period,legacy=None):
    xyz=point_xyz(stores.lat.to_numpy(),stores.lon.to_numpy()); tree=cKDTree(xyz)
    station_xyz=point_xyz([h['lat'] for h in catalog],[h['lon'] for h in catalog])
    radius=2*math.sin(RADIUS_M/(2*6371000))
    hits=tree.query_ball_point(station_xyz,radius)
    _,nearest=tree.query(station_xyz,k=1)
    legacy_lookup={}
    if legacy is not None:
        legacy_lookup={(round(float(r['lat']),6),round(float(r['lon']),6)):r for r in legacy.to_dict('records')}
    rows=[]; breakdown=[]
    for h,indices,nidx in zip(catalog,hits,nearest):
        lat,lon=round(float(h['lat']),6),round(float(h['lon']),6)
        near=stores.iloc[indices]; mapped=near.loc[near.group!='other']
        cnt=mapped.group.value_counts(); food=int(cnt.get('food',0)); leisure=int(cnt.get('leisure',0)); shop=int(cnt.get('shop',0))
        cafe=int(mapped['상권업종소분류코드'].eq('I21201').sum()); diversity=int(mapped['상권업종소분류코드'].nunique())
        scores={'food_score':round(saturation(food,SCALES['food_score']),3),
                'leisure_score':round(saturation(leisure+shop,SCALES['leisure_score']),3),
                'diversity_score':round(saturation(diversity,SCALES['diversity_score']),3)}
        old=legacy_lookup.get((lat,lon),{})
        rows.append({'station':h['name'],'lat':lat,'lon':lon,'region':stores.iloc[nidx]['시도명'],
            'district':stores.iloc[nidx]['시군구명'],'food_count':food,'cafe_count':cafe,'leisure_count':leisure+shop,
            'activity_count':leisure,'shop_count':shop,'diversity':diversity,'all_store_count':len(near),
            **scores,'commercial_score':round(sum(scores[k]*w for k,w in METRO_WEIGHTS.items()),1),
            'store_period':period,'data_method':'metro_points','population_source':'서울시 상권분석서비스' if old else '',
            'population_quarter':old.get('population_quarter',''),'weekend_index':old.get('weekend_index',''),
            'weekend_ratio':old.get('weekend_ratio',''),'area_name':old.get('area_name',''),'area_count':old.get('area_count','')})
        for (group,code,name),n in mapped.groupby(['group','상권업종소분류코드','상권업종소분류명']).size().items():
            breakdown.append({'station':h['name'],'lat':lat,'lon':lon,'group':group,'code':code,'category':name,'count':int(n)})
    return pd.DataFrame(rows).drop_duplicates(['lat','lon']),pd.DataFrame(breakdown)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--snapshot',required=True);p.add_argument('--legacy',default='data_sources/seoul_station_commercial_2024Q4.csv');p.add_argument('--output',default='station_commercial.csv');p.add_argument('--breakdown',default='data_sources/station_store_breakdown.csv');p.add_argument('--summary',default='data_sources/metro_source_summary.csv');a=p.parse_args()
    from station_catalog import load_catalog
    tables,summary,period=extract_snapshot(a.snapshot);old=pd.read_csv(a.legacy,dtype={'population_quarter':str}) if Path(a.legacy).exists() else None
    data,detail=build_metro(tables,load_catalog(),period,old)
    data.to_csv(a.output,index=False,encoding='utf-8-sig');detail.to_csv(a.breakdown,index=False,encoding='utf-8-sig');pd.DataFrame(summary).to_csv(a.summary,index=False,encoding='utf-8-sig')
    print(f'{len(data)} stations / {len(tables)} valid distinct stores / {period}')


if __name__=='__main__':main()
