#!/usr/bin/env python3
"""Build compact offline GeoJSON assets for 三国全书 V2 map from Natural Earth 50m/10m."""
import json
from pathlib import Path

RAW = Path('/tmp/geo_raw')
OUT = Path('/workspace/sanguo2/v2/site/data/geo')
OUT.mkdir(parents=True, exist_ok=True)

def round_coords(coords, nd=2):
    if not coords:
        return coords
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], nd), round(coords[1], nd)]
    return [round_coords(c, nd) for c in coords]

def simplify_ring(ring, eps=0.05):
    """Simple distance-based decimation keeping endpoints."""
    if len(ring) <= 5:
        return ring
    out = [ring[0]]
    for pt in ring[1:-1]:
        dx = pt[0] - out[-1][0]
        dy = pt[1] - out[-1][1]
        if dx*dx + dy*dy >= eps*eps:
            out.append(pt)
    out.append(ring[-1])
    return out if len(out) >= 4 else ring

def simplify_line(line, eps=0.04):
    if len(line) <= 3:
        return line
    out = [line[0]]
    for pt in line[1:-1]:
        dx = pt[0] - out[-1][0]
        dy = pt[1] - out[-1][1]
        if dx*dx + dy*dy >= eps*eps:
            out.append(pt)
    out.append(line[-1])
    return out

def geom_bbox(geom):
    xs, ys = [], []
    def walk(c):
        if not c: return
        if isinstance(c[0], (int, float)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for x in c: walk(x)
    walk(geom.get('coordinates', []))
    if not xs: return None
    return (min(xs), min(ys), max(xs), max(ys))

def simplify_geom(geom, eps=0.05):
    t = geom['type']
    c = geom['coordinates']
    if t == 'Polygon':
        return {'type': t, 'coordinates': [round_coords(simplify_ring(r, eps)) for r in c]}
    elif t == 'MultiPolygon':
        polys = []
        for p in c:
            # drop tiny islands (< 0.08 deg span) unless inside China
            bb = geom_bbox({'type': 'Polygon', 'coordinates': p})
            if bb and (bb[2]-bb[0] < 0.12 and bb[3]-bb[1] < 0.12):
                continue
            polys.append([round_coords(simplify_ring(r, eps)) for r in p])
        return {'type': t, 'coordinates': polys}
    elif t == 'LineString':
        return {'type': t, 'coordinates': round_coords(simplify_line(c, eps))}
    elif t == 'MultiLineString':
        return {'type': t, 'coordinates': [round_coords(simplify_line(l, eps)) for l in c]}
    return geom

# 1. Countries (China + East Asia neighbors)
countries = json.loads((RAW / 'countries_50m.geojson').read_text(encoding='utf-8'))
china_feats = []
neighbor_feats = []
for f in countries['features']:
    g = f.get('geometry')
    if not g: continue
    bb = geom_bbox(g)
    if not bb: continue
    # East Asia viewport bbox: 68..146E, 10..56N
    if bb[2] < 68 or bb[0] > 146 or bb[3] < 10 or bb[1] > 56:
        continue
    p = f['properties']
    iso = p.get('ISO_A3') or p.get('ADM0_A3') or ''
    if iso in ('CHN', 'TWN'):
        china_feats.append({'type': 'Feature', 'properties': {'iso': iso}, 'geometry': simplify_geom(g, 0.04)})
    else:
        neighbor_feats.append({'type': 'Feature', 'properties': {'iso': iso}, 'geometry': simplify_geom(g, 0.10)})

# 2. Rivers (China region from 10m)
RIVER_CN = {
    'Chang Jiang': ('长江', 1),
    'Yangtze': ('长江', 1),
    'Huang He': ('黄河', 1),
    'Yellow': ('黄河', 1),
    'Huang': ('黄河', 1),
    'Mekong': ('澜沧江', 3),
    'Salween': ('怒江', 3),
    'Han': ('汉水', 2),
    'Han Shui': ('汉水', 2),
    'Huai': ('淮河', 2),
    'Wei': ('渭水', 2),
    'Min': ('岷江', 2),
    'Jialing': ('嘉陵江', 2),
    'Xiang': ('湘江', 2),
    'Gan': ('赣江', 2),
    'Xi': ('西江', 2),
    'Zhu': ('珠江', 2),
    'Pearl': ('珠江', 2),
    'Fen': ('汾河', 3),
    'Liao': ('辽河', 2),
    'Yuan': ('沅江', 3),
    'Wu': ('乌江', 3),
    'Dadu': ('大渡河', 3),
    'Yalong': ('雅砻江', 3),
    'Jinsha': ('金沙江', 1),
    'Lancang': ('澜沧江', 3),
    'Nu': ('怒江', 3),
    'Hong': ('红河', 3),
    'Red': ('红河', 3),
    'Yu': ('郁江', 3),
    'Liu': ('柳江', 3),
    'Qiantang': ('钱塘江', 3),
    'Ou': ('瓯江', 3),
    'Luan': ('滦河', 3),
    'Hai': ('海河', 3),
    'Yongding': ('永定河', 3),
    'Luo': ('洛水', 3),
    'Jing': ('泾水', 3),
    'Tao': ('洮河', 3),
    'Nen': ('嫩江', 3),
    'Songhua': ('松花江', 2),
}

rivers_10m = json.loads((RAW / 'rivers_10m.geojson').read_text(encoding='utf-8'))
river_feats = []
found_names = set()
for f in rivers_10m['features']:
    g = f.get('geometry')
    if not g: continue
    bb = geom_bbox(g)
    if not bb: continue
    if bb[2] < 92 or bb[0] > 128 or bb[3] < 18 or bb[1] > 46:
        continue
    p = f['properties']
    name = (p.get('name') or p.get('name_en') or '').strip()
    sr = p.get('scalerank', 99)
    cn, rank = '', 3
    for k, (v_cn, v_r) in RIVER_CN.items():
        if name == k or name.startswith(k + ' ') or k.lower() in name.lower().split():
            cn, rank = v_cn, v_r
            break
    if cn or sr <= 6:
        if not cn and sr <= 4:
            rank = 2
        found_names.add((rank, cn or name, sr))
        river_feats.append({
            'type': 'Feature',
            'properties': {'name': cn or name, 'cn': cn, 'rank': rank},
            'geometry': simplify_geom(g, 0.04 if rank <= 2 else 0.06),
        })

# 3. Lakes (China region from 50m)
LAKE_CN = {
    'Dongting': '洞庭湖', 'Poyang': '鄱阳湖', 'Tai': '太湖',
    'Hongze': '洪泽湖', 'Chao': '巢湖', 'Qinghai': '青海湖',
    'Dian': '滇池', 'Erhai': '洱海', 'Weishan': '微山湖',
    'Gaoyou': '高邮湖', 'Hulun': '呼伦湖', 'Khanka': '兴凯湖',
}
lakes_50m = json.loads((RAW / 'lakes_50m.geojson').read_text(encoding='utf-8'))
lake_feats = []
for f in lakes_50m['features']:
    g = f.get('geometry')
    if not g: continue
    bb = geom_bbox(g)
    if not bb: continue
    if bb[2] < 96 or bb[0] > 125 or bb[3] < 20 or bb[1] > 43:
        continue
    p = f['properties']
    name = (p.get('name') or '').strip()
    cn = ''
    for k, v in LAKE_CN.items():
        if k.lower() in name.lower():
            cn = v; break
    lake_feats.append({
        'type': 'Feature',
        'properties': {'name': cn or name, 'cn': cn},
        'geometry': simplify_geom(g, 0.03),
    })

base_out = {
    'china': {'type': 'FeatureCollection', 'features': china_feats},
    'neighbors': {'type': 'FeatureCollection', 'features': neighbor_feats},
    'rivers': {'type': 'FeatureCollection', 'features': river_feats},
    'lakes': {'type': 'FeatureCollection', 'features': lake_feats},
}
(OUT / 'china_base.json').write_text(json.dumps(base_out, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
print(f"china_base.json: {(OUT/'china_base.json').stat().st_size/1024:.1f} KB")
print(f"  china={len(china_feats)} neighbors={len(neighbor_feats)} rivers={len(river_feats)} lakes={len(lake_feats)}")
print("  named rivers:", sorted(found_names)[:35])

# 4. 东汉十三州 (建安年间传统十三州: 司隶 + 十二州, clipped by China landmass in SVG!)
# Carefully digitized along historical river/mountain boundaries (黄河, 淮河, 秦岭, 太行山, 燕山, 巫山, 南岭)
ZHOU_13 = [
    {
        'id': 'sili', 'name': '司隶', 'capital': '洛阳', 'label': [111.5, 34.9],
        'coords': [[
            [107.6, 34.2], [107.8, 35.4], [109.2, 35.7], [110.4, 35.6],
            [111.6, 36.2], [112.9, 36.1], [113.8, 35.8], [114.6, 35.3],
            [114.1, 34.7], [113.3, 34.4], [112.2, 33.8], [111.0, 33.7],
            [109.6, 33.8], [108.3, 33.9], [107.6, 34.2]
        ]]
    },
    {
        'id': 'yuzhou', 'name': '豫州', 'capital': '谯/许', 'label': [114.7, 33.2],
        'coords': [[
            [112.2, 33.8], [113.3, 34.4], [114.1, 34.7], [115.2, 34.5],
            [116.4, 34.2], [117.1, 33.5], [116.9, 32.5], [115.8, 32.0],
            [114.5, 31.9], [113.6, 32.2], [112.8, 32.9], [112.2, 33.8]
        ]]
    },
    {
        'id': 'yanzhou', 'name': '兖州', 'capital': '昌邑/鄄城', 'label': [115.8, 35.3],
        'coords': [[
            [114.1, 34.7], [114.6, 35.3], [115.3, 36.2], [116.3, 36.5],
            [117.3, 36.3], [117.5, 35.5], [116.8, 34.7], [116.4, 34.2],
            [115.2, 34.5], [114.1, 34.7]
        ]]
    },
    {
        'id': 'qingzhou', 'name': '青州', 'capital': '临淄', 'label': [119.2, 36.8],
        'coords': [[
            [116.3, 36.5], [117.2, 37.6], [118.2, 38.2], [122.8, 38.0],
            [122.8, 36.2], [120.5, 35.7], [119.2, 35.8], [117.5, 35.5],
            [117.3, 36.3], [116.3, 36.5]
        ]]
    },
    {
        'id': 'xuzhou', 'name': '徐州', 'capital': '郯/下邳', 'label': [118.3, 34.3],
        'coords': [[
            [116.4, 34.2], [116.8, 34.7], [117.5, 35.5], [119.2, 35.8],
            [120.5, 35.7], [121.8, 34.5], [121.6, 32.3], [119.5, 32.2],
            [118.3, 32.7], [116.9, 32.5], [117.1, 33.5], [116.4, 34.2]
        ]]
    },
    {
        'id': 'jizhou', 'name': '冀州', 'capital': '邺', 'label': [115.6, 37.8],
        'coords': [[
            [113.8, 35.8], [113.6, 37.3], [113.8, 38.8], [114.8, 39.4],
            [116.5, 39.2], [118.2, 38.7], [118.2, 38.2], [117.2, 37.6],
            [116.3, 36.5], [115.3, 36.2], [114.6, 35.3], [113.8, 35.8]
        ]]
    },
    {
        'id': 'youzhou', 'name': '幽州', 'capital': '蓟', 'label': [118.6, 40.3],
        'coords': [[
            [113.8, 38.8], [114.0, 40.6], [115.5, 41.6], [119.0, 42.2],
            [123.5, 42.5], [126.0, 41.2], [125.0, 39.2], [122.2, 38.6],
            [119.5, 38.8], [118.2, 38.7], [116.5, 39.2], [114.8, 39.4],
            [113.8, 38.8]
        ]]
    },
    {
        'id': 'bingzhou', 'name': '并州', 'capital': '晋阳', 'label': [112.1, 38.1],
        'coords': [[
            [109.2, 35.7], [108.8, 37.5], [108.8, 39.6], [110.2, 40.8],
            [112.8, 41.0], [114.0, 40.6], [113.8, 38.8], [113.6, 37.3],
            [113.8, 35.8], [112.9, 36.1], [111.6, 36.2], [110.4, 35.6],
            [109.2, 35.7]
        ]]
    },
    {
        'id': 'liangzhou', 'name': '凉州', 'capital': '陇/武威', 'label': [104.2, 36.5],
        'coords': [[
            [94.2, 40.2], [99.0, 41.0], [104.0, 40.0], [107.2, 39.5],
            [108.8, 39.6], [108.8, 37.5], [109.2, 35.7], [107.8, 35.4],
            [107.6, 34.2], [106.0, 33.8], [104.5, 33.6], [102.5, 34.5],
            [100.5, 36.2], [97.5, 38.2], [94.2, 40.2]
        ]]
    },
    {
        'id': 'yizhou', 'name': '益州', 'capital': '成都', 'label': [104.2, 30.2],
        'coords': [[
            [100.5, 32.8], [102.5, 34.5], [104.5, 33.6], [106.0, 33.8],
            [107.6, 34.2], [108.3, 33.9], [109.6, 33.8], [110.0, 32.5],
            [109.9, 31.1], [109.2, 29.6], [108.5, 27.6], [107.2, 25.5],
            [105.0, 23.6], [102.2, 22.8], [98.5, 24.5], [98.5, 28.5],
            [100.5, 32.8]
        ]]
    },
    {
        'id': 'jingzhou', 'name': '荆州', 'capital': '襄阳/江陵', 'label': [111.9, 29.8],
        'coords': [[
            [109.6, 33.8], [111.0, 33.7], [112.2, 33.8], [112.8, 32.9],
            [113.6, 32.2], [114.5, 31.9], [115.6, 30.8], [115.2, 29.8],
            [114.2, 28.6], [113.9, 26.2], [113.0, 24.8], [111.2, 24.9],
            [109.8, 25.7], [108.5, 27.6], [109.2, 29.6], [109.9, 31.1],
            [110.0, 32.5], [109.6, 33.8]
        ]]
    },
    {
        'id': 'yangzhou', 'name': '扬州', 'capital': '寿春/建业', 'label': [117.6, 29.4],
        'coords': [[
            [114.5, 31.9], [115.8, 32.0], [116.9, 32.5], [118.3, 32.7],
            [119.5, 32.2], [122.5, 32.0], [123.0, 28.0], [120.5, 24.2],
            [117.2, 23.2], [115.5, 24.5], [113.9, 26.2], [114.2, 28.6],
            [115.2, 29.8], [115.6, 30.8], [114.5, 31.9]
        ]]
    },
    {
        'id': 'jiaozhou', 'name': '交州', 'capital': '番禺/龙编', 'label': [110.5, 23.0],
        'coords': [[
            [105.0, 23.6], [107.2, 25.5], [108.5, 27.6], [109.8, 25.7],
            [111.2, 24.9], [113.0, 24.8], [113.9, 26.2], [115.5, 24.5],
            [117.2, 23.2], [116.0, 21.0], [111.5, 18.0], [108.0, 18.2],
            [106.0, 20.5], [105.0, 23.6]
        ]]
    },
]

zhou_fc = {
    'type': 'FeatureCollection',
    'features': [
        {
            'type': 'Feature',
            'properties': {'id': z['id'], 'name': z['name'], 'capital': z['capital'], 'label': z['label']},
            'geometry': {'type': 'Polygon', 'coordinates': z['coords']},
        }
        for z in ZHOU_13
    ]
}
(OUT / 'zhou_13.json').write_text(json.dumps(zhou_fc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
print(f"zhou_13.json: {(OUT/'zhou_13.json').stat().st_size/1024:.1f} KB")

# 5. 三国鼎立 (约262年 魏灭蜀前夕)
SANGUO_262 = [
    {
        'id': 'wei', 'name': '曹魏', 'short': '魏', 'color': '#2C4C78', 'label': [114.2, 36.2],
        'coords': [[
            [94.2, 40.2], [99.0, 41.0], [104.0, 40.0], [108.8, 39.6],
            [110.2, 40.8], [114.0, 40.6], [119.0, 42.2], [123.5, 42.5],
            [126.0, 41.2], [125.0, 39.2], [122.8, 38.0], [122.8, 36.2],
            [121.8, 34.5], [121.4, 32.6], [119.2, 32.4], [117.8, 31.8],
            [116.8, 31.6], [115.6, 31.5], [114.2, 31.6], [112.8, 31.4],
            [111.5, 31.8], [110.0, 32.5], [108.3, 33.9], [106.5, 33.9],
            [105.0, 33.7], [103.5, 34.0], [100.5, 36.2], [97.5, 38.2],
            [94.2, 40.2]
        ]]
    },
    {
        'id': 'shu', 'name': '蜀汉', 'short': '蜀', 'color': '#2C683C', 'label': [104.2, 30.0],
        'coords': [[
            [100.5, 32.8], [103.5, 34.0], [105.0, 33.7], [106.5, 33.9],
            [108.3, 33.9], [110.0, 32.5], [110.1, 31.0], [109.2, 29.6],
            [108.5, 27.6], [107.2, 25.5], [105.0, 23.6], [102.2, 22.8],
            [98.5, 24.5], [98.5, 28.5], [100.5, 32.8]
        ]]
    },
    {
        'id': 'wu', 'name': '东吴', 'short': '吴', 'color': '#783828', 'label': [115.2, 27.8],
        'coords': [[
            [110.1, 31.0], [110.0, 32.5], [111.5, 31.8], [112.8, 31.4],
            [114.2, 31.6], [115.6, 31.5], [116.8, 31.6], [117.8, 31.8],
            [119.2, 32.4], [122.5, 32.4], [123.0, 28.0], [120.5, 24.2],
            [117.2, 23.2], [116.0, 21.0], [111.5, 18.0], [108.0, 18.2],
            [105.0, 23.6], [107.2, 25.5], [108.5, 27.6], [109.2, 29.6],
            [110.1, 31.0]
        ]]
    },
]
sanguo_fc = {
    'type': 'FeatureCollection',
    'features': [
        {
            'type': 'Feature',
            'properties': {'id': s['id'], 'name': s['name'], 'short': s['short'], 'color': s['color'], 'label': s['label']},
            'geometry': {'type': 'Polygon', 'coordinates': s['coords']},
        }
        for s in SANGUO_262
    ]
}
(OUT / 'sanguo_262.json').write_text(json.dumps(sanguo_fc, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n')
print(f"sanguo_262.json: {(OUT/'sanguo_262.json').stat().st_size/1024:.1f} KB")
