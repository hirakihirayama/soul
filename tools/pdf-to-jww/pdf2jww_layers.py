# -*- coding: utf-8 -*-
"""PDF 起こしの要素を JWW のレイヤに振り分ける【候補】(2026-12-12)

pdf_to_jww.py で PDF を要素に戻したあと、**機械で置き先が決まる要素**(文字・寸法・通り芯・図枠)を置き、
残りを「区分」に分け、**人の指定(振り分け.json)**を順に当てて、レイヤ名つきの JWW を書く。
画面は pdf2jww_app.py(区分の一覧 → 図面で光らせる → レイヤを選ぶ)。

■ なぜ機械だけで振り分けないか
  CAD から出た PDF でも、**どの線が壁か建具かという情報は PDF に残っていない**ことがある。
  試した図面(RC 造の賃貸マンションの1階平面図)は PDF のレイヤ 0・全 43,337 図形が塗りで、線の描画も破線の情報も無かった(2026-12-12)。
  線の太さ・色・形から推定はできるが、それは推定であって図面の記載ではないので、人が選ぶ。

■ 作業フォルダ(1頁 = 1フォルダ)
  設定.json       PDF・頁・雛形・対応表・文字の設定(init で作る)
  中間.json.gz    pdf_to_jww.convert() の要素列(PDF の sha256 つき)。消しても PDF から作り直せる
  振り分け.json   人の指定(操作の列)。**人の判断の正本**
  <出力>.jww・変換記録.json・出どころ.json.gz   書き出し。毎回「中間 + 対応表 + 振り分け」から作り直す

■ 人の指定の持ち方(**要素の番号では持たない**)
  再変換で短い線が 0.021mm ずれた実績がある(試した図面、2026-12-09)。番号で持つと外れるので、
  区分の名前 / 紙座標の矩形 / 形の座標(許容 0.06mm で照合)で持つ。**後の操作が前の操作に勝つ。**

■ 置き先の決まり方(上が勝つ)
  人の指定 > 機械の規則 > かけら(隣の線に従う) > 未分類(対応表の「未分類」へ)

■ 使い方
    python3 pdf2jww_layers.py init --work <dir> --pdf <pdf> --page 20 --template <雛形.jww> \\
        --profile pdf2jww_app/layers_generic.json [--text --labels <目視の読み.json>] [--scale 200]
    python3 pdf2jww_layers.py analyze --work <dir>          # 機械で決まる分と区分の集計
    python3 pdf2jww_layers.py export --work <dir> [--out <出力.jww>]
  (pymupdf が要る。文字データにするなら fontTools も。uv run --with pymupdf --with fonttools python3 …)
"""
import argparse
import collections
import datetime
import getpass
import gzip
import hashlib
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# pdf_to_jww のレイヤ番号 = 要素の「戻し方」(L_SRC は文字にした字の元の輪郭。確認用)
L_LINE, L_COLOR, L_GLYPH, L_AREA, L_DOT, L_SRC, L_SMALL = 0, 1, 2, 3, 4, 5, 6
ORDER = {L_DOT: 0, L_SMALL: 1, L_AREA: 2, L_SRC: 3, L_GLYPH: 4, L_COLOR: 5, L_LINE: 6}   # pdf_to_jww.main と同じ書く順

TOL_JOIN = 0.05     # 端点がこれ以内なら「つながっている」(紙 mm)
FRAG_BOX = 0.5      # 外形がこれ未満のまとまり(円弧なし)は「かけら」(線の角に残った輪郭の切れ端。試した図面で約2万)
FRAG_NEAR = 0.4     # かけらが従う隣の線を探す範囲
GRID_REPEAT = 4     # 通り芯の軸の上で、同じ長さの片がこれ以上くり返せば通り芯の線(点線・鎖線の片)
CHAIN_PIECE, CHAIN_GAP, CHAIN_MIN = 3.0, 2.5, 4  # 破線・点線の片の外形の上限・片の間隔の上限・最少の片数
DOT_GAP = 0.6      # 寸法線の端と実点の離れの上限(試した図面は約0.34mm 手前で切れていた)
PICK_TOL = 0.06    # 人が個別に選んだ要素を座標で照合する許容(再変換のずれ 0.021mm の約3倍)
GRID_RE = re.compile(r"^[A-Za-zＡ-Ｚａ-ｚ]{0,2}[0-9０-９]{0,3}['’]?$")
NUM_RE = re.compile(r'^[0-9０-９][0-9０-９,，.．]*$')

BLACK_W = {2: '極細(〜0.10)', 1: '細(〜0.15)', 5: '中(〜0.25)', 6: '太(〜0.40)', 7: '極太(0.40〜)'}
COLOR_N = {6: '青', 1: '水色', 3: '緑', 8: '赤橙', 4: '黄土', 5: 'その他の色'}
SRC_N = {L_LINE: '黒の線', L_COLOR: '色の線', L_GLYPH: '字・記号の輪郭', L_AREA: '面の輪郭'}
RULES = ('文字', '寸法の数字', '通り芯の符号', '実点(寸法)', '寸法線', '通り芯の丸', '通り芯の線', '図枠')
ROLE_OF_RULE = {'文字': '文字', '寸法の数字': '寸法', '通り芯の符号': '通り芯', '実点(寸法)': '寸法', '寸法線': '寸法',
                '通り芯の丸': '通り芯', '通り芯の線': '通り芯', '図枠': '図枠'}


# ------------------------------------------------------------------ 対応表・作業フォルダ
def tkey(g, l):
    return f'{g:X}-{l:X}'


def parse_tkey(k):
    g, l = k.split('-')
    return int(g, 16), int(l, 16)


def load_profile(path):
    p = json.load(open(path, encoding='utf-8'))
    ts = []
    for k, name in p['レイヤ'].items():
        g, l = parse_tkey(k)
        ts.append({'key': tkey(g, l), 'g': g, 'l': l, 'name': name, 'group': p['グループ'].get(f'{g:X}', '')})
    ts.sort(key=lambda t: (t['g'], t['l']))
    p['_targets'] = ts
    p['_index'] = {t['key']: i for i, t in enumerate(ts)}
    for role in ('文字', '寸法', '通り芯', '図枠', '未分類', '確認用'):
        k = p['機械の置き先'].get(role)
        if k is None or tkey(*parse_tkey(k)) not in p['_index']:
            raise ValueError(f'対応表の「機械の置き先」に {role} が無いか、レイヤに無い置き先: {k}')
        p['機械の置き先'][role] = tkey(*parse_tkey(k))
    p['_path'] = os.path.abspath(path)
    return p


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_cfg(work):
    cfg = read_json(os.path.join(work, '設定.json'))
    if cfg is None:
        raise SystemExit(f'設定.json がありません: {work}(先に init)')
    base = os.path.abspath(work)
    for k in ('pdf', 'template', 'profile', 'labels', 'ref_cache'):    # 相対パスは作業フォルダから
        if cfg.get(k) and not os.path.isabs(cfg[k]):
            cfg[k] = os.path.normpath(os.path.join(base, cfg[k]))
    return cfg


def load_cache(work, cfg, rebuild=False, log=print):
    """中間表(要素列)。PDF の sha256・頁・文字の設定が同じなら作り直さない"""
    path = os.path.join(work, '中間.json.gz')
    sha = sha256(cfg['pdf'])
    if os.path.exists(path) and not rebuild:
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            d = json.load(f)
        if d.get('pdf_sha256') == sha and d.get('page') == cfg['page'] and d.get('text') == bool(cfg.get('text')):
            return d
        log('[中間] PDF・頁・文字の設定が変わったので作り直す')
    import pdf_to_jww
    topts = None
    if cfg.get('text'):
        topts = {'refs_from': cfg.get('refs_from'), 'ref_cache': cfg.get('ref_cache'),
                 'labels': cfg.get('labels'), 'scale': cfg.get('scale') or 200.0}
    log(f"[中間] 変換する: {os.path.basename(cfg['pdf'])} {cfg['page']}頁(文字データ: {'する' if topts else 'しない'})")
    ents, rec = pdf_to_jww.convert(cfg['pdf'], cfg['page'], topts)
    ents.sort(key=lambda e: ORDER[e['layer']])
    d = {'pdf': os.path.basename(cfg['pdf']), 'pdf_sha256': sha, 'page': cfg['page'], 'text': bool(topts),
         'paper_mm': rec['paper_mm'], 'rec': rec, 'ents': ents,
         '作成': datetime.datetime.now().isoformat(timespec='seconds')}
    tmp = path + '.tmp'
    with gzip.open(tmp, 'wt', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, default=float)
    os.replace(tmp, path)
    with gzip.open(path, 'rt', encoding='utf-8') as f:      # 書いたものを読み直して使う(JSON の往復で値が変わらないことを前提にしない)
        return json.load(f)


# ------------------------------------------------------------------ 幾何
def text_width(e):
    w = 0.0
    for ch in e['text']:
        try:
            wide = len(ch.encode('cp932')) == 2
        except UnicodeEncodeError:
            wide = True
        w += e['sx'] if wide else e['sx'] / 2
    return w + max(0, len(e['text']) - 1) * e.get('pitch', 0.0)


def text_corners(e):
    w, h = text_width(e), e['sy']
    th = math.radians(e.get('angle', 0.0)); c, s = math.cos(th), math.sin(th)
    return [(e['x1'] + u * c - v * s, e['y1'] + u * s + v * c) for u, v in ((0, 0), (w, 0), (w, h), (0, h))]


def arc_ends(e):
    if e.get('full'):
        return []
    a0, sw, r = e['a0'], e['asweep'], e['rad']
    return [(e['cx'] + r * math.cos(a0), e['cy'] + r * math.sin(a0)),
            (e['cx'] + r * math.cos(a0 + sw), e['cy'] + r * math.sin(a0 + sw))]


def ebbox(e):
    k = e['kind']
    if k == 'CDataSen':
        return (min(e['x1'], e['x2']), min(e['y1'], e['y2']), max(e['x1'], e['x2']), max(e['y1'], e['y2']))
    if k == 'CDataEnko':
        cx, cy, r = e['cx'], e['cy'], e['rad']
        if e.get('full'):
            return (cx - r, cy - r, cx + r, cy + r)
        pts = arc_ends(e)
        a0, sw = e['a0'], e['asweep']
        lo, hi = (a0, a0 + sw) if sw >= 0 else (a0 + sw, a0)
        q = math.ceil(lo / (math.pi / 2))
        while q * math.pi / 2 <= hi:
            a = q * math.pi / 2
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
            q += 1
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    if k == 'CDataMoji':
        cs = text_corners(e)
        xs = [p[0] for p in cs]; ys = [p[1] for p in cs]
        return (min(xs), min(ys), max(xs), max(ys))
    return (e['x1'], e['y1'], e['x1'], e['y1'])


def seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def arc_dist(px, py, e):
    cx, cy, r = e['cx'], e['cy'], e['rad']
    d = math.hypot(px - cx, py - cy)
    if e.get('full'):
        return abs(d - r)
    a = math.atan2(py - cy, px - cx)
    a0, sw = e['a0'], e['asweep']
    t = (a - a0) % (2 * math.pi) if sw >= 0 else (a0 - a) % (2 * math.pi)
    if t <= abs(sw):
        return abs(d - r)
    return min(math.hypot(px - q[0], py - q[1]) for q in arc_ends(e))


def edist(px, py, e):
    if e['kind'] == 'CDataSen':
        return seg_dist(px, py, e['x1'], e['y1'], e['x2'], e['y2'])
    if e['kind'] == 'CDataEnko':
        return arc_dist(px, py, e)
    b = ebbox(e)
    return math.hypot(max(b[0] - px, 0, px - b[2]), max(b[1] - py, 0, py - b[3]))


def geo_pts(e):
    """人の個別指定を照合するための形の座標"""
    k = e['kind']
    if k == 'CDataSen':
        return 'L', sorted([(e['x1'], e['y1']), (e['x2'], e['y2'])])
    if k == 'CDataEnko':
        return 'A', [(e['cx'], e['cy'])] + (arc_ends(e) or [(e['cx'] + e['rad'], e['cy'])])
    if k == 'CDataMoji':
        return 'T', [(e['x1'], e['y1'])]
    return 'P', [(e['x1'], e['y1'])]


class Grid:
    """矩形を升目に登録する空間索引"""
    def __init__(self, cell):
        self.c = cell; self.m = collections.defaultdict(list)

    def add(self, j, b):
        c = self.c
        for gx in range(int(math.floor(b[0] / c)), int(math.floor(b[2] / c)) + 1):
            for gy in range(int(math.floor(b[1] / c)), int(math.floor(b[3] / c)) + 1):
                self.m[(gx, gy)].append(j)

    def query(self, b):
        c = self.c; out = set()
        for gx in range(int(math.floor(b[0] / c)), int(math.floor(b[2] / c)) + 1):
            for gy in range(int(math.floor(b[1] / c)), int(math.floor(b[3] / c)) + 1):
                out.update(self.m.get((gx, gy), ()))
        return out


# ------------------------------------------------------------------ 解析
class Analysis:
    """items = 確認用(元の字の輪郭)を除いた要素。画面と指定は items の並び(j)で扱い、保存は番号以外で持つ"""

    def __init__(self, cache, profile):
        self.cache = cache; self.P = profile
        E = self.E = cache['ents']
        self.W, self.H = cache['paper_mm']
        self.items = [i for i, e in enumerate(E) if e['layer'] != L_SRC]
        self.src = [i for i, e in enumerate(E) if e['layer'] == L_SRC]
        n = self.n = len(self.items)
        self.bb = [ebbox(E[i]) for i in self.items]
        self.grid = Grid(2.0)
        for j in range(n):
            self.grid.add(j, self.bb[j])
        self.auto = [None] * n          # 規則名
        self.parent = [-1] * n          # かけらが従う要素
        self.comp = [-1] * n            # まとまり
        self.cat = [None] * n
        self._auto_rules()
        self._components()
        self._fragments()
        self._categories()
        self._pick_index()

    def e(self, j):
        return self.E[self.items[j]]

    # ---- 機械で置き先が決まるもの
    def _auto_rules(self):
        n = self.n; e = self.e
        texts = [j for j in range(n) if e(j)['kind'] == 'CDataMoji']
        tc = {}
        tg = Grid(2.0)
        for j in texts:
            cs = text_corners(e(j))
            tc[j] = (sum(p[0] for p in cs) / 4, sum(p[1] for p in cs) / 4)
            tg.add(j, (tc[j][0], tc[j][1], tc[j][0], tc[j][1]))
        # 通り芯の丸: 全円(半径 1〜6mm)の中に、通り芯の符号らしい短い文字(X1・Y3・A・2 など)がある
        # 丸の候補: 全円と、同じ中心・半径の円弧がひと回りするもの(試した図面の右端の列は円弧の組で描かれていた)
        rings = [([j], e(j)['cx'], e(j)['cy'], e(j)['rad']) for j in range(n)
                 if e(j)['kind'] == 'CDataEnko' and e(j).get('full') and 1.0 <= e(j)['rad'] <= 6.0]
        arcs = collections.defaultdict(list)
        for j in range(n):
            x = e(j)
            if x['kind'] == 'CDataEnko' and not x.get('full') and 1.0 <= x['rad'] <= 6.0:
                arcs[(round(x['cx'] * 20), round(x['cy'] * 20), round(x['rad'] * 20))].append(j)
        for js in arcs.values():
            if sum(abs(e(j)['asweep']) for j in js) >= 2 * math.pi - 0.05:
                x = e(js[0])
                rings.append((js, x['cx'], x['cy'], x['rad']))
        bubbles = []
        for js, cx, cy, r in rings:
            hit = [t for t in tg.query((cx - r, cy - r, cx + r, cy + r))
                   if math.hypot(tc[t][0] - cx, tc[t][1] - cy) <= 0.9 * r
                   and GRID_RE.match(e(t)['text'].strip()) and e(t)['text'].strip()]
            if hit:
                for j in js:
                    self.auto[j] = '通り芯の丸'
                for t in hit:
                    self.auto[t] = '通り芯の符号'
                bubbles.append((cx, cy))
        # 通り芯の向き: 横に並ぶ丸(上下の列)は縦の通り芯、縦に並ぶ丸(左右の列)は横の通り芯。
        # 丸の x を横の線の判定に使うと、左の列の丸と同じ x にある縦の寸法線を通り芯と誤る(試した図面、2026-12-12)
        gx, gy = [], []
        for cx, cy in bubbles:
            row = sum(1 for qx, qy in bubbles if abs(qy - cy) <= 0.05)
            col = sum(1 for qx, qy in bubbles if abs(qx - cx) <= 0.05)
            if row > col:
                gx.append(cx)
            elif col > row:
                gy.append(cy)
        self.grid_axes = {'縦(x)': len(set(round(v, 2) for v in gx)), '横(y)': len(set(round(v, 2) for v in gy))}
        # 寸法(先): 端が実点(寸法の●)の近くにあり、延長が実点を通る 1mm 以上の線 = 寸法線・補助線。
        # **試した図面の寸法線は実点の手前 約0.34mm で切れている**(点の上に線が乗っていない)ので、線上の判定では拾えない。
        # 通り芯の線より先に当てる(通り芯の上に重なる補助線を通り芯にしないため)
        dots = [j for j in range(n) if e(j)['kind'] == 'CDataTen' and e(j)['layer'] == L_DOT]
        for j in dots:
            self.auto[j] = '実点(寸法)'
        for d in dots:
            x0, y0 = e(d)['x1'], e(d)['y1']
            for j in self.grid.query((x0 - DOT_GAP, y0 - DOT_GAP, x0 + DOT_GAP, y0 + DOT_GAP)):
                x = e(j)
                if self.auto[j] or x['kind'] != 'CDataSen' or x['layer'] not in (L_LINE, L_COLOR):
                    continue
                L = math.hypot(x['x2'] - x['x1'], x['y2'] - x['y1'])
                if L < 1.0:
                    continue
                near_end = min(math.hypot(x['x1'] - x0, x['y1'] - y0), math.hypot(x['x2'] - x0, x['y2'] - y0)) <= DOT_GAP
                on_line = abs((x0 - x['x1']) * (x['y2'] - x['y1']) - (y0 - x['y1']) * (x['x2'] - x['x1'])) / L <= TOL_JOIN
                if near_end and on_line:
                    self.auto[j] = '寸法線'
        # 通り芯の線: 符号の丸の中心を通る、通り芯の向きの線(黒・色の線)のうち、**軸の上でくり返す片だけ**。
        # 軸に乗っているだけの別の線(試した図面では赤橙・緑・水色の 13〜26mm の線5本と、3mm 前後の実線など約20本)を
        # 通り芯にしないため、軸ごとに「同じ長さ(0.1mm 単位)で GRID_REPEAT 回以上くり返し、線色が軸の多数派と同じ片」に限る。
        # 試した図面の通り芯は 長さ 0.3mm・隙間 0.3mm の点線(13,367片)だった(2026-12-12)
        gx = sorted(set(round(v, 3) for v in gx)); gy = sorted(set(round(v, 3) for v in gy))
        axes = collections.defaultdict(list)
        for j in range(n):
            x = e(j)
            if self.auto[j] or x['kind'] != 'CDataSen' or x['layer'] not in (L_LINE, L_COLOR):
                continue
            if abs(x['x1'] - x['x2']) < 0.01:
                v = next((v for v in gx if abs(x['x1'] - v) <= 0.02), None)
                if v is not None:
                    axes[('縦', v)].append(j)
            elif abs(x['y1'] - x['y2']) < 0.01:
                v = next((v for v in gy if abs(x['y1'] - v) <= 0.02), None)
                if v is not None:
                    axes[('横', v)].append(j)
        self.grid_rejected = 0
        for js in axes.values():
            col = collections.Counter(e(j)['color'] for j in js).most_common(1)[0][0]
            lens = {j: round(math.hypot(e(j)['x2'] - e(j)['x1'], e(j)['y2'] - e(j)['y1']), 1) for j in js}
            rep = collections.Counter(lens[j] for j in js if e(j)['color'] == col)
            for j in js:
                if e(j)['color'] == col and rep[lens[j]] >= GRID_REPEAT:
                    self.auto[j] = '通り芯の線'
                else:
                    self.grid_rejected += 1
        # 寸法(後): 実点が線上にある残りの線
        for d in dots:
            x0, y0 = e(d)['x1'], e(d)['y1']
            for j in self.grid.query((x0 - TOL_JOIN, y0 - TOL_JOIN, x0 + TOL_JOIN, y0 + TOL_JOIN)):
                x = e(j)
                if self.auto[j] or x['kind'] != 'CDataSen' or x['layer'] not in (L_LINE, L_COLOR):
                    continue
                if seg_dist(x0, y0, x['x1'], x['y1'], x['x2'], x['y2']) <= TOL_JOIN:
                    self.auto[j] = '寸法線'
        # 寸法の数字: 数字だけの文字で、平行な寸法線のすぐ脇にある
        for t in texts:
            if self.auto[t]:
                continue
            x = e(t)
            if not NUM_RE.match(x['text'].strip()):
                continue
            cx, cy = tc[t]; sy = x['sy']; reach = max(2.0 * sy, 1.5)
            a = x.get('angle', 0.0) % 180
            for j in self.grid.query((cx - reach, cy - reach, cx + reach, cy + reach)):
                if self.auto[j] != '寸法線':
                    continue
                L = e(j)
                horiz = abs(L['y1'] - L['y2']) < 0.01
                vert = abs(L['x1'] - L['x2']) < 0.01
                if not ((horiz and (a < 5 or a > 175)) or (vert and abs(a - 90) < 5)):
                    continue
                if seg_dist(cx, cy, L['x1'], L['y1'], L['x2'], L['y2']) <= reach:
                    self.auto[t] = '寸法の数字'
                    break
        for t in texts:
            if not self.auto[t]:
                self.auto[t] = '文字'
        # 図枠: 用紙の端から 15mm 以内にある、用紙の幅(高さ)の 4割以上の長さの水平(垂直)線
        W2, H2 = self.W / 2, self.H / 2
        for j in range(n):
            x = e(j)
            if self.auto[j] or x['kind'] != 'CDataSen':
                continue
            if abs(x['y1'] - x['y2']) < 0.01 and abs(x['x2'] - x['x1']) >= 0.4 * self.W and H2 - abs(x['y1']) <= 15:
                self.auto[j] = '図枠'
            elif abs(x['x1'] - x['x2']) < 0.01 and abs(x['y2'] - x['y1']) >= 0.4 * self.H and W2 - abs(x['x1']) <= 15:
                self.auto[j] = '図枠'

    # ---- つながった線のまとまり(機械で決まった要素は含めない)
    def _components(self):
        e = self.e
        idx = [j for j in range(self.n) if not self.auto[j] and e(j)['kind'] in ('CDataSen', 'CDataEnko')]
        par = {j: j for j in idx}

        def find(a):
            while par[a] != a:
                par[a] = par[par[a]]; a = par[a]
            return a
        T = TOL_JOIN
        cells = collections.defaultdict(list)
        for j in idx:
            x = e(j)
            ends = [(x['x1'], x['y1']), (x['x2'], x['y2'])] if x['kind'] == 'CDataSen' else arc_ends(x)
            for p in ends:
                cells[(int(math.floor(p[0] / T)), int(math.floor(p[1] / T)))].append((j, p))
        for (cx, cy), lst in cells.items():
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for k, q in cells.get((cx + dx, cy + dy), ()):
                        for j, p in lst:
                            if j < k and math.hypot(p[0] - q[0], p[1] - q[1]) <= T:
                                a, b = find(j), find(k)
                                if a != b:
                                    par[a] = b
        roots = {}
        for j in idx:
            self.comp[j] = roots.setdefault(find(j), len(roots))
        # 点線・破線の連なり: 外形 3mm 未満のまとまりの片が、一直線上に 2.5mm 以内の間隔で 4つ以上並ぶものを
        # 1つのまとまりにする。PDF では破線が短い塗りの片の集まりで、片ごとに別のまとまりになる(試した図面、2026-12-12)
        cbox = {}
        for j in idx:
            c, b = self.comp[j], self.bb[j]
            o = cbox.get(c)
            cbox[c] = b if o is None else (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
        groups = collections.defaultdict(list)
        for j in idx:
            x = e(j)
            b = cbox[self.comp[j]]
            if x['kind'] != 'CDataSen' or x['layer'] not in (L_LINE, L_COLOR) or max(b[2] - b[0], b[3] - b[1]) >= CHAIN_PIECE:
                continue   # 字・記号の輪郭(器具の輪郭など)は連なりにしない(試した図面で洗面器の輪郭がまとまった)
            dx, dy = x['x2'] - x['x1'], x['y2'] - x['y1']
            L = math.hypot(dx, dy)
            if L < 1e-6:
                continue
            th = math.atan2(dy, dx) % math.pi
            if th > math.pi - 1e-3:
                th -= math.pi
            c, s = math.cos(th), math.sin(th)
            mx, my = (x['x1'] + x['x2']) / 2, (x['y1'] + x['y2']) / 2
            t = mx * c + my * s
            groups[(round(math.degrees(th) * 2), round((-mx * s + my * c) * 20))].append((t - L / 2, t + L / 2, j))
        self.chain = [False] * self.n
        nxt = len(roots)
        remap = {}
        for lst in groups.values():
            lst.sort()
            runs, run = [], [lst[0]]
            for a in lst[1:]:
                if a[0] - run[-1][1] <= CHAIN_GAP:
                    run.append(a)
                else:
                    runs.append(run); run = [a]
            runs.append(run)
            for run in runs:
                if len(run) < CHAIN_MIN:
                    continue
                for _, _, j in run:
                    remap[self.comp[j]] = nxt
                nxt += 1
        for j in idx:
            if self.comp[j] in remap:
                self.comp[j] = remap[self.comp[j]]
                self.chain[j] = True
        self.ncomp = len(set(self.comp[j] for j in idx))
        self.nchain = len(set(remap.values()))

    # ---- かけら: 孤立した短い線と小さな点は、隣の線に従う
    def _fragments(self):
        e = self.e
        # まとまりの外形が FRAG_BOX 未満で円弧を含まないもの = かけら(1本とは限らない。角の切れ端は数本がつながっている)
        cb = {}
        arc = set()
        for j in range(self.n):
            c = self.comp[j]
            if c < 0:
                continue
            b = self.bb[j]
            if c in cb:
                o = cb[c]; cb[c] = (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
            else:
                cb[c] = b
            if e(j)['kind'] == 'CDataEnko':
                arc.add(c)
        self.frag = [False] * self.n
        for j in range(self.n):
            if self.auto[j]:
                continue
            x = e(j)
            c = self.comp[j]
            if self.chain[j]:
                continue
            if x['kind'] == 'CDataSen' and c not in arc and max(cb[c][2] - cb[c][0], cb[c][3] - cb[c][1]) < FRAG_BOX:
                self.frag[j] = True
            elif x['kind'] == 'CDataTen' and x['layer'] == L_SMALL:
                self.frag[j] = True
        for j in range(self.n):
            if not self.frag[j]:
                continue
            x = e(j)
            px, py = ((x['x1'] + x['x2']) / 2, (x['y1'] + x['y2']) / 2) if x['kind'] == 'CDataSen' else (x['x1'], x['y1'])
            best, bd = -1, FRAG_NEAR
            for k in self.grid.query((px - FRAG_NEAR, py - FRAG_NEAR, px + FRAG_NEAR, py + FRAG_NEAR)):
                if self.frag[k] or e(k)['kind'] not in ('CDataSen', 'CDataEnko'):
                    continue
                d = edist(px, py, e(k))
                if d < bd:
                    best, bd = k, d
            self.parent[j] = best
        self.children = collections.defaultdict(list)
        for j in range(self.n):
            if self.parent[j] >= 0:
                self.children[self.parent[j]].append(j)

    # ---- 区分(まとまりの多数決: 戻し方・線色・円弧の有無・外形の大きさ)
    def _categories(self):
        e = self.e
        members = collections.defaultdict(list)
        for j in range(self.n):
            if self.comp[j] >= 0 and not self.frag[j]:
                members[self.comp[j]].append(j)
        ckey = {}
        for c, js in members.items():
            lay, col = collections.Counter((e(j)['layer'], e(j)['color']) for j in js).most_common(1)[0][0]
            arc = any(e(j)['kind'] == 'CDataEnko' for j in js)
            b = [min(self.bb[j][0] for j in js), min(self.bb[j][1] for j in js),
                 max(self.bb[j][2] for j in js), max(self.bb[j][3] for j in js)]
            m = max(b[2] - b[0], b[3] - b[1])
            size = '0.5mm未満' if m < 0.5 else '0.5〜2mm' if m < 2 else '2〜8mm' if m < 8 else '8〜30mm' if m < 30 else '30mm以上'
            cname = BLACK_W.get(col, f'線色{col}') if lay == L_LINE else ('黒' if col in (2, 7) else COLOR_N.get(col, f'線色{col}'))
            if any(self.chain[j] for j in js):
                ckey[c] = f"破線・点線の連なり・{cname}・{size}"
            else:
                ckey[c] = f"{SRC_N.get(lay, '線')}・{cname}・{'円弧あり' if arc else '線のみ'}・{size}"
        for j in range(self.n):
            x = e(j)
            if self.auto[j]:
                self.cat[j] = f'機械: {self.auto[j]}'
            elif self.frag[j]:
                kind = '小さな点' if x['kind'] == 'CDataTen' else 'かけら'
                self.cat[j] = f'{kind}(隣の線に従う)' if self.parent[j] >= 0 else f'{kind}(孤立)'
            elif self.comp[j] >= 0:
                self.cat[j] = ckey[self.comp[j]]
            else:
                self.cat[j] = f"その他({x['kind']})"
        order = collections.Counter(self.cat)
        self.cats = sorted(order, key=lambda k: (k.startswith('機械'), '従う' in k, -order[k]))
        self.cat_id = {k: i for i, k in enumerate(self.cats)}
        self.cat_members = collections.defaultdict(list)
        for j in range(self.n):
            self.cat_members[self.cat[j]].append(j)

    # ---- 人の指定
    def _pick_index(self):
        self.pidx = collections.defaultdict(list)
        for j in range(self.n):
            k, pts = geo_pts(self.e(j))
            self.pidx[(k, round(pts[0][0], 1), round(pts[0][1], 1))].append(j)

    def pick_of(self, j):
        x = self.e(j)
        k, pts = geo_pts(x)
        out = [k] + [round(v, 4) for p in pts for v in p]
        if k == 'T':
            out.append(x['text'])
        return out

    def match_pick(self, p):
        k = p[0]
        nums = [v for v in p[1:] if not isinstance(v, str)]
        text = p[-1] if isinstance(p[-1], str) else None
        x0, y0 = nums[0], nums[1]
        cand = {}
        for dx in (-0.1, 0.0, 0.1):
            for dy in (-0.1, 0.0, 0.1):
                for j in self.pidx.get((k, round(x0 + dx, 1), round(y0 + dy, 1)), ()):
                    _, pts = geo_pts(self.e(j))
                    q = [v for pt in pts for v in pt]
                    if len(q) != len(nums) or (text is not None and self.e(j).get('text') != text):
                        continue
                    d = max(abs(a - b) for a, b in zip(q, nums))
                    if d <= PICK_TOL:
                        cand[j] = d
        if not cand:
            return []
        bd = min(cand.values())          # 同じ形が重なった線(試した図面に 3.77mm の2本の例)は同着をすべて返す
        return [j for j, d in cand.items() if d <= bd + 1e-6]

    def resolve(self, sel, cur=None, to_unassign=False):
        """操作の選び方 → items の並び j の集合。cur は「その時点の置き先」(only_unassigned に使う)"""
        if 'pick' in sel:
            S = {j for p in sel['pick'] for j in self.match_pick(p)}
        elif 'rect' in sel:
            x0, y0, x1, y1 = sel['rect']
            S = {j for j in self.grid.query((x0, y0, x1, y1))
                 if self.bb[j][0] >= x0 and self.bb[j][1] >= y0 and self.bb[j][2] <= x1 and self.bb[j][3] <= y1}
            if sel.get('cat'):
                S = {j for j in S if self.cat[j] == sel['cat']}
        elif 'cat' in sel:
            S = set(self.cat_members.get(sel['cat'], ()))
        else:
            S = set()
        if sel.get('only_unassigned') and cur is not None and not to_unassign:
            S = {j for j in S if cur[j] is None}
        return S

    def state(self, ops):
        """操作の列を当てた結果: 置き先(対応表のキー or None)と出どころ。出どころは 機械/人/かけら/None"""
        human = [None] * self.n          # None = 人は触っていない / '' = 人が未分類に戻した
        cur = self._final(human)
        for op in ops:
            S = self.resolve(op['sel'], cur, to_unassign=not op['to'])
            for j in S:
                human[j] = op['to'] or ''
                cur[j] = op['to'] or None
            for j in S:                  # 選んだ線に従うかけら(人が触っていないもの)も付いていく
                for c in self.children.get(j, ()):
                    if human[c] is None:
                        cur[c] = cur[j]
        src = []
        for j in range(self.n):
            if human[j] is not None:
                src.append('人')
            elif self.auto[j]:
                src.append('機械')
            elif self.frag[j] and self.parent[j] >= 0 and cur[j] is not None:
                src.append('かけら')
            else:
                src.append(None)
        return cur, src, human

    def _final(self, human):
        role = self.P['機械の置き先']
        out = [None] * self.n
        for j in range(self.n):
            h = human[j]
            if h is not None:
                out[j] = h or None
            elif self.auto[j]:
                out[j] = role[ROLE_OF_RULE[self.auto[j]]]
        for j in range(self.n):                       # かけらは隣の線の置き先に従う(親はかけらではない)
            if human[j] is None and not self.auto[j] and self.parent[j] >= 0:
                out[j] = out[self.parent[j]]
        return out

    # ---- 集計
    def summary(self, ops=()):
        cur, src, _ = self.state(ops)
        T = {t['key']: t for t in self.P['_targets']}
        per_rule = collections.Counter(self.auto[j] for j in range(self.n) if self.auto[j])
        per_cat = collections.defaultdict(lambda: [0, 0])
        for j in range(self.n):
            per_cat[self.cat[j]][0] += 1
            per_cat[self.cat[j]][1] += cur[j] is None
        per_t = collections.Counter(cur[j] or '未分類' for j in range(self.n))
        return {
            '要素(確認用を除く)': self.n, '確認用(元の字の輪郭)': len(self.src),
            '機械の規則': dict(per_rule), '通り芯の本数(丸の並びから)': self.grid_axes,
            '通り芯の軸上で模様に合わず未分類に残した線': self.grid_rejected,'まとまり': self.ncomp, '破線・点線の連なり': self.nchain,
            'かけら': sum(self.frag), 'かけら(隣の線あり)': sum(1 for j in range(self.n) if self.frag[j] and self.parent[j] >= 0),
            '出どころ': dict(collections.Counter(s or '未分類' for s in src)),
            '未分類': per_t.get('未分類', 0),
            '区分の数': len(self.cats),
            '区分(要素数・うち未分類)': [[k, per_cat[k][0], per_cat[k][1]] for k in self.cats],
            '置き先別': {(f"{k} {T[k]['group']}/{T[k]['name']}" if k in T else k): v for k, v in sorted(per_t.items())},
        }

    # ---- 書き出し
    def export(self, ops, cfg, out_path, who=None, header=True):
        import jww_write
        cur, src, human = self.state(ops)
        P = self.P; role = P['機械の置き先']
        ents = [dict(x) for x in self.E]
        un = parse_tkey(role['未分類'])
        for j, i in enumerate(self.items):
            g, l = parse_tkey(cur[j]) if cur[j] else un
            ents[i]['glayer'], ents[i]['layer'] = g, l
        cg, cl = parse_tkey(role['確認用'])
        for i in self.src:
            ents[i]['glayer'], ents[i]['layer'] = cg, cl
        names = {(t['g'], t['l']): t['name'] for t in P['_targets']}
        gnames = {int(k, 16): v for k, v in P['グループ'].items()}
        memo = (f"PDF起こし(pdf2jww)。{self.cache['pdf']} {self.cache['page']}頁。"
                f"レイヤは機械の規則と人の指定による【候補】。対応表: {P['名前']}")
        hopts = {'memo': memo, 'layer_names': names, 'group_names': gnames}
        if cfg.get('scale'):
            hopts['scale'] = cfg['scale']
        hide = {(cg, cl): 0} if self.src else None
        if not header:              # 切り分け用: メモ・縮尺・レイヤ名を書き換えない(レイヤの移動と非表示だけ)
            hopts = None
        nbytes = jww_write.write(out_path, cfg['template'], ents, layer_state=hide, header_opts=hopts)
        summ = self.summary(ops)
        rec = {
            '出力': os.path.basename(out_path), 'バイト': nbytes, '書いた日時': datetime.datetime.now().isoformat(timespec='seconds'),
            '書いた人': who or getpass.getuser(),
            'PDF': self.cache['pdf'], 'PDFのsha256': self.cache['pdf_sha256'], '頁': self.cache['page'],
            '雛形': os.path.basename(cfg['template']), '対応表': P['名前'], '対応表の状態': P.get('状態'),
            '人の指定(操作数)': len(ops), '非表示にしたレイヤ': [tkey(cg, cl)] if hide else [],
            'メモ欄': memo if header else '(雛形のまま。ヘッダを書き換えない切り分け用)', **summ,
            '注': ['数字の出どころ: 機械(規則名は「機械の規則」)/ 人(振り分け.json の操作)/ かけら(隣の線に従った)/ 未分類',
                  '線色は線の太さ(黒)・色(色の線)のまま。線種はすべて実線(破線を1本に戻すのは第2段)',
                  '要素ごとの置き先と出どころは 出どころ.json.gz(並びは中間.json.gz の確認用を除いた要素の順)'],
        }
        d = os.path.dirname(os.path.abspath(out_path))
        write_json(os.path.join(d, '変換記録.json'), rec)
        with gzip.open(os.path.join(d, '出どころ.json.gz'), 'wt', encoding='utf-8') as f:
            json.dump({'並び': '中間.json.gz の ents から確認用(layer 5)を除いた順',
                       '置き先': cur, '出どころ': src, '機械の規則': self.auto,
                       '人': [h if h is not None else None for h in human]}, f, ensure_ascii=False)
        return rec


def init_work(work, pdf, page, template, profile, text=False, labels=None, refs_from=None, ref_cache=None, scale=None):
    """作業フォルダと 設定.json を作る(pdf2jww_app.py からも呼ぶ)"""
    for nm, v in (('PDF', pdf), ('雛形', template), ('対応表', profile)):
        if not v or not os.path.exists(v):
            raise SystemExit(f'{nm} がありません: {v}')
    os.makedirs(work, exist_ok=True)
    cfg = {'pdf': os.path.abspath(pdf), 'page': int(page), 'template': os.path.abspath(template),
           'profile': os.path.abspath(profile), 'text': bool(text),
           'labels': os.path.abspath(labels) if labels else None, 'refs_from': refs_from,
           'ref_cache': os.path.abspath(ref_cache) if ref_cache else None, 'scale': scale}
    path = os.path.join(work, '設定.json')
    write_json(path, cfg)
    return path


# ------------------------------------------------------------------ 操作の保存
def load_ops(work):
    d = read_json(os.path.join(work, '振り分け.json'), {'ops': [], 'redo': []})
    d.setdefault('redo', [])
    return d


def save_ops(work, d):
    write_json(os.path.join(work, '振り分け.json'), d)


def main():
    try:                    # Windows のコンソール(cp932)で「〜」などを出すと落ちるので置き換えて出す
        sys.stdout.reconfigure(errors='replace'); sys.stderr.reconfigure(errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('init')
    a.add_argument('--work', required=True); a.add_argument('--pdf', required=True); a.add_argument('--page', type=int, required=True)
    a.add_argument('--template', required=True); a.add_argument('--profile', required=True)
    a.add_argument('--text', action='store_true'); a.add_argument('--labels'); a.add_argument('--refs-from'); a.add_argument('--ref-cache')
    a.add_argument('--scale', type=float)
    for nm in ('analyze', 'export'):
        b = sub.add_parser(nm)
        b.add_argument('--work', required=True); b.add_argument('--rebuild', action='store_true')
        if nm == 'export':
            b.add_argument('--out')
            b.add_argument('--plain-header', action='store_true', help='メモ・縮尺・レイヤ名を書き換えない(Jw_cad で開けないときの切り分け用)')
    x = ap.parse_args()
    if x.cmd == 'init':
        p = init_work(x.work, x.pdf, x.page, x.template, x.profile, x.text, x.labels, x.refs_from, x.ref_cache, x.scale)
        print('設定.json を書いた:', p)
        return
    cfg = load_cfg(x.work)
    P = load_profile(cfg['profile'])
    cache = load_cache(x.work, cfg, rebuild=x.rebuild, log=lambda s: print(s, file=sys.stderr))
    A = Analysis(cache, P)
    ops = load_ops(x.work)['ops']
    if x.cmd == 'analyze':
        print(json.dumps(A.summary(ops), ensure_ascii=False, indent=1))
    else:
        out = x.out or os.path.join(x.work, os.path.splitext(cache['pdf'])[0] + f"_p{cache['page']}_振り分け.jww")
        rec = A.export(ops, cfg, out, header=not x.plain_header)
        print(json.dumps({k: rec[k] for k in ('出力', 'バイト', '未分類', '出どころ', '置き先別')}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
