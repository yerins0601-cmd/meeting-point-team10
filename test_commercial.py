"""Unit tests for commercial scoring and real-data preprocessing shape.
Fixtures are deliberately synthetic and never written into deployment data.
"""
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from commercial import load_metrics, select_fun_candidates, station_key
from build_commercial_data import build, build_aggregated


class CommercialTests(unittest.TestCase):
    def setUp(self):
        self.catalog = [{"name":name,"line":"2호선","lat":37.5,"lon":lon} for name,lon in
                        [("역A",127.00),("역B",127.02),("역C",127.04),("역D",127.06)]]
        self.metrics = {station_key(r['lat'],r['lon']):{"commercial_score":score}
                        for r,score in zip(self.catalog,[25,70,100,95])}

    def test_travel_limit_and_commercial_order(self):
        matrix={0:{'A':20,'B':20},1:{'A':23,'B':24},2:{'A':35,'B':20},3:{'A':31,'B':17}}
        picks,base=select_fun_candidates(self.catalog,matrix,self.metrics)
        self.assertEqual([x['station'] for x in picks],['역B','역A'])
        self.assertEqual(base['name'],'역A')

    def test_missing_data_not_invented(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_metrics(Path(d)/'missing.csv'),{})
        with self.assertRaises(ValueError):
            select_fun_candidates(self.catalog,{0:{'A':10,'B':10}}, {})

    def test_real_schema_preprocessing_and_scores(self):
        stores=pd.DataFrame({"상가업소번호":["a","b","c","a"],"위도":[37.5]*4,
                             "경도":[127,127.0005,127.02,127],"상권업종대분류명":["음식","예술·스포츠·여가","음식","음식"],
                             "상권업종중분류명":["카페","문화","한식","카페"],"상권업종소분류명":["커피","영화관","한식","커피"]})
        data={"기준_년분기_코드":["20262","20262","20261"],"상권_코드":["1","2","1"]}
        for day in '월화수목금': data[f'{day}요일_유동인구_수']=[10,10,999]
        for day in '토일': data[f'{day}요일_유동인구_수']=[20,5,999]
        regions=pd.DataFrame({"상권_코드":["1","2"],"상권_코드_명":["상권A","상권B"],"위도":[37.5,37.5],"경도":[127,127.02]})
        out=build(stores,pd.DataFrame(data),regions,store_period='테스트',catalog=self.catalog)
        self.assertEqual(len(out),2)
        first=out.iloc[0]
        self.assertEqual(first.food_count,1)
        self.assertEqual(first.leisure_count,1)
        self.assertEqual(first.weekend_ratio,2.0)
        self.assertEqual(first.population_quarter,'20262')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'station_commercial.csv'
            out.to_csv(path,index=False,encoding='utf-8-sig')
            result=load_metrics(path)
            self.assertGreater(result[(37.5,127.0)]['commercial_score'],result[(37.5,127.02)]['commercial_score'])

    def test_gap_and_fewer_than_three_valid(self):
        catalog=[{'name':'A','lat':37.5,'lon':127.0},{'name':'B','lat':37.501,'lon':127.0}]
        metrics={station_key(x['lat'],x['lon']):{'commercial_score':80-i} for i,x in enumerate(catalog)}
        picks,_=select_fun_candidates(catalog,{0:{'A':10,'B':10},1:{'A':10,'B':10}},metrics)
        self.assertEqual(len(picks),1)

    def test_aggregate_common_quarter_and_tourist_exclusion(self):
        stores=pd.DataFrame({'기준_년분기_코드':['20244']*4,'상권_코드':['1','1','2','3'],
                            '서비스_업종_코드':['CS100010','CS200037','CS100001','CS100001'],
                            '점포_수':[5,3,7,999], '프랜차이즈_점포_수':[2,1,3,0]})
        pop={'기준_년분기_코드':['20244']*3+['20254'],'상권_코드':['1','2','3','1']}
        for k in '월화수목금토일':pop[k+'요일_유동인구_수']=[10,20,999,666]
        areas=pd.DataFrame({'상권_코드':['1','2','3'],'상권_코드_명':['A','B','관광특구'],
                            '상권_구분_코드':['A','D','U'],'위도':[37.5]*3,'경도':[127,127.001,127]})
        out=build_aggregated(stores,pd.DataFrame(pop),areas,catalog=self.catalog)
        self.assertEqual(len(out),1)
        self.assertEqual(out.iloc[0].food_count,17)
        self.assertEqual(out.iloc[0].leisure_count,4)
        self.assertEqual(out.iloc[0].area_count,2)
        self.assertEqual(out.iloc[0].population_quarter,'20244')

    def test_actual_bundled_data(self):
        metrics=load_metrics()
        self.assertEqual(len(metrics),538)
        hongdae=next(m for m in metrics.values() if m['station']=='홍대입구역')
        self.assertEqual(hongdae['food_count'],1288)
        self.assertEqual(hongdae['population_quarter'],'20244')
        self.assertGreater(hongdae['commercial_score'],90)
        bupyeong=next(m for m in metrics.values() if m['station']=='부평역')
        self.assertEqual(bupyeong['food_count'],801)
        self.assertIsNone(bupyeong['weekend_ratio'])
        self.assertGreater(bupyeong['commercial_score'],95)
        self.assertEqual(bupyeong['store_period'],'202603')

    def test_optional_population_does_not_change_metro_ranking(self):
        metrics=load_metrics()
        metro=next(m for m in metrics.values() if m['station']=='부천역')
        self.assertEqual(metro['data_method'],'metro_points')
        self.assertEqual(metro['commercial_score'],round(.6*metro['food_score']+.25*metro['leisure_score']+.15*metro['diversity_score'],1))


if __name__=='__main__':
    unittest.main()
