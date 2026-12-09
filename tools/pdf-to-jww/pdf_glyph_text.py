# -*- coding: utf-8 -*-
"""PDF のアウトライン文字を MS ゴシックの手本の字形と照合し、Jw_cad の文字データに戻す【候補】(2026-12-08)。

pdf_to_jww.py の `--text` から呼ばれる。単独では `--probe` で照合の結果だけを見られる。

■ 流れ(ある意匠図の1階平面図で通したもの 2026-12-09)

  1. 照合する。読めない字のある行は文字にせず、字の輪郭のまま残す(誤読した文字を混ぜない)
  2. 読めなかった字を形ごとにまとめて一覧にし、**人(または Claude)が目で読む** → 目視の読み JSON(`load_labels` の形)。
     文字ではない線・記号は字 "#" にすると、行から切り離して pdf_to_jww の線の判定に任せる
  3. **相関が低いまま受け入れた字も一覧にして目で確かめる**(手本に無い字が似た字として通るため)
  4. `--labels` に目視の読みを渡してやり直す。目視の読みは頁ごと(seqno)で、別の PDF には持ち越せない

■ なぜ要るか

  試した意匠図の PDF は、文字が塗りの輪郭になっている(機械で読める文字 0)。
  pdf_to_jww.py は閉路を1つずつ線に戻すので、**漢字の中の短い画を線と誤読し、Jw_cad で字が崩れて見えた**
  (2026-12-08、利用者が Jw_cad で開いて確認)。字は字として、まとめて扱わないといけない。

■ 成り立つ理由(試した図面で確かめたこと 2026-12-08)

  1. **1字 = 1つの塗りパス。**「面」は輪郭6本で1パス、「1」は1本で1パス。
     **字の並びは描画順(seqno)に連続する**(表題欄の図面名の5字、寸法「1100」の4字がそれぞれ連番)
  2. **書体は MS ゴシック。**同じ案件の JWW 13本の文字 1.5万件はすべて「ＭＳ ゴシック」
  3. **手本がある。**手元の、文字が生きている PDF(35本)には MS ゴシックが部分埋め込みされていて、
     `get_texttrace()` で字ごとに (文字コード, 字形番号) が取れる。埋め込みフォントから字形番号で輪郭を取り出すと、
     **文字コード付きの手本**になる(2,122 種)。**手本の輪郭はフォントの一部なので、リポジトリに置かない**
     (キャッシュは `~/.cache/pdf-to-jww/`。PDF があれば作り直せる)

■ 照合

  字の輪郭を外接矩形で正規化して 32×32 に塗り(非ゼロ巻き数)、手本と相関をとる。縦書き(90°・270°)も試す。
  **形がほぼ同じ字**(ー/一/－、ロ/口、0/O、半角/全角)は、行の em から見込む字の大きさで選ぶ。
  **読めない字が1つでも混じる行は文字にしない**(字の輪郭のまま残す。誤読した文字を混ぜない)。

■ Jw_cad の文字の置き方【要精査】

  ある構造図の JWW と、同じ図面の文字が生きている PDF を突き合わせて測った(2026-12-08)。
  始点 (x1, y1) は字の枠の左端。**基準線は y1 + 0.21×sy**(大きさの違う3種の文字で 0.203〜0.212 にそろった頁の値。
  位置合わせが合わない頁では 0.0〜0.25 にばらついた)。**印刷の em = 1.01×sy**。字送りは全角 sx・半角 sx/2 に間隔を足す。
  → Jw_cad の画面で、元の輪郭(確認用レイヤ)と文字が重なるかを人が見て確かめる。
"""
import collections
import glob
import unicodedata
import io
import json
import math
import os
import sys

import numpy as np

PT = 25.4 / 72.0
N = 32                  # 正規化した字の一辺(画素)
SS = 2                  # 超過サンプル
EM_PER_SY = 1.01        # 印刷の em ÷ JWW の文字高 sy(構造図の突合で 1.01〜1.02)
BASE_PER_SY = 0.21      # 基準線の高さ ÷ sy(始点 y1 から)【要精査】
FONT_KEY, FONT_EXCL = 'MS-Gothic', 'PGothic'
FONT_NAME = 'ＭＳ ゴシック'
CACHE = os.path.expanduser('~/.cache/pdf-to-jww/msgothic_refs.json')
GLYPH_MAX = 8.0         # 字の候補の外接矩形の一辺の上限(紙 mm)
SCORE_OK = 0.86         # 照合の相関の下限(これ未満は「読めない字」)
AR_TOL = 0.35           # 縦横比の対数の差の上限(手本の候補を絞る)
NEAR = 0.025            # 最高点からこの差以内の候補は「形がほぼ同じ」とみなし、大きさで選ぶ
DOT_D = (0.5, 1.5)      # 実点とみなす丸い塗りの直径(紙 mm)
SCORE_SINGLE = 0.92     # 1字だけの行を文字にする相関の下限
SCORE_LOW, MARGIN = 0.74, 0.15   # 相関が SCORE_OK 未満でも、これ以上で別の字との差が MARGIN 以上なら受け入れる
                                 # (「直」0.78 / 次点「庇」0.42、「B」0.77 / 「８」0.53。字の大きさによる形の崩れ 2026-12-08)
                                 # **注意: 手本に無い字が似た字として通る**(「千鳥配置」の「鳥」が「島」0.76 で通った 2026-12-09)。
                                 # だから低い相関で受け入れた字は必ず一覧にして目で確かめる(README.md「目で確かめる」)
# 形がほぼ同じで、大きさ・基準線からの高さ・字送りでしか分けられない組(互いに「別の字」として競わせない)
CONFUSE = [set(",'，、`’．.。ﾟ・･"), set("-ー一－ｰ―‐_"), set("0OoＯ０〇"), set("1lI|｜１Ｉ"), set("+＋十"),
           set("xX×ｘＸ"), set("ロ口□")] + [set(p) for p in "アァ イィ ウゥ エェ オォ ツッ ヤャ ユュ ヨョ ワヮ あぁ いぃ うぅ えぇ おぉ つっ やゃ ゆゅ よょ わゎ ｱｧ ｲｨ ｳｩ ｴｪ ｵｫ ﾂｯ ﾔｬ ﾕｭ ﾖｮ".split()] + [set("エ工"), set("カ力"), set("ニ二"), set("ハ八"), set("へヘ"), set("タ夕"), set("ト卜")]
BLOB = 0.88             # 正規化した像の塗りの割合がこれを超える字は「べた塗り」(形でなく大きさと高さで選ぶ)
BLOB_ERR = 0.6          # べた塗りの字を手本に当てるときの誤差の上限
# 数字に挟まれたら数字に、英字に挟まれたら英字に寄せる(形がほぼ同じ組)
# **B・D・S は寄せない**(「住戸B1」の B、鉄筋「D13」の D を数字にしてしまう)。寄せるのは隣がすべて数字のときだけ
TO_DIGIT = {'O': '0', 'o': '0', 'l': '1', 'I': '1', 'Ｏ': '０', 'Ｉ': '１'}
TO_ALPHA = {'0': 'O', '０': 'Ｏ'}
IOU_OK = 0.62           # 読んだ文字を手本で描き戻し、元の字と重ねたときの一致(IoU)の下限
# 形が単純で、破線・ハッチ・点線の切れ端と区別できない字。**これだけでできた行は文字にしない**
SIMPLE = set("-ー一－‐―_|｜lI.・。，,、'\"`ｰ/／\\＼:：;；~〜")


# ------------------------------------------------------------------ 輪郭
def contours_of(items, tf, nc=6):
    """pymupdf の items を閉じた多角形の列にする(ベジェは nc 分割)"""
    out, cur, last = [], [], None

    def push():
        if len(cur) >= 3:
            out.append(cur[:])
        cur.clear()
    for it in items:
        k = it[0]
        if k in ('re', 'qu'):
            push()
            if k == 're':
                r = it[1]; q = [r.tl, r.tr, r.br, r.bl]
            else:
                q = it[1]; q = [q.ul, q.ur, q.lr, q.ll]
            out.append([tf(p) for p in q]); last = None
            continue
        p0 = tf(it[1])
        if last is None or abs(p0[0] - last[0]) > 1e-4 or abs(p0[1] - last[1]) > 1e-4:
            push(); cur.append(p0)
        if k == 'l':
            cur.append(tf(it[2]))
        elif k == 'c':
            a, b, c, d = (tf(p) for p in it[1:5])
            for i in range(1, nc + 1):
                t = i / nc; m = 1 - t
                cur.append((m ** 3 * a[0] + 3 * m * m * t * b[0] + 3 * m * t * t * c[0] + t ** 3 * d[0],
                            m ** 3 * a[1] + 3 * m * m * t * b[1] + 3 * m * t * t * c[1] + t ** 3 * d[1]))
        last = cur[-1] if cur else None
    push()
    return out


def bbox_of(cs):
    xs = [p[0] for c in cs for p in c]; ys = [p[1] for c in cs for p in c]
    return (min(xs), min(ys), max(xs), max(ys))


_g = (np.arange(N * SS) + 0.5) / (N * SS)
_GX, _GY = np.meshgrid(_g, 1.0 - _g)          # 行0 が上(y 上向きの座標を画像にする)
PX, PY = _GX.ravel(), _GY.ravel()


def raster(cs, box):
    """外接矩形で正規化した N×N の濃淡(非ゼロ巻き数で塗る)"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    if w < 1e-6 or h < 1e-6:
        return np.ones((N, N), np.float32)        # 面積の無い形はべた塗り扱い(形の相関に使わない)
    wind = np.zeros(PX.size, np.int32)
    for c in cs:
        P = np.asarray(c, float)
        xa = (P[:, 0] - x0) / w; ya = (P[:, 1] - y0) / h
        xb = np.roll(xa, -1); yb = np.roll(ya, -1)
        for s in range(0, len(xa), 64):          # 辺を区切って記憶を抑える
            XA, YA, XB, YB = (v[s:s + 64, None] for v in (xa, ya, xb, yb))
            cr = (XB - XA) * (PY[None, :] - YA) - (PX[None, :] - XA) * (YB - YA)
            up = (YA <= PY[None, :]) & (YB > PY[None, :]) & (cr > 0)
            dn = (YB <= PY[None, :]) & (YA > PY[None, :]) & (cr < 0)
            wind += up.sum(0, dtype=np.int32) - dn.sum(0, dtype=np.int32)
    img = (wind != 0).astype(np.float32).reshape(N * SS, N * SS)
    return img.reshape(N, SS, N, SS).mean(axis=(1, 3))


def feat(img):
    f = img.ravel().astype(np.float32)
    f = f - f.mean()
    n = float(np.linalg.norm(f))
    return f / n if n > 1e-9 else f


# ------------------------------------------------------------------ 手本(埋め込み MS ゴシック)
def build_refs(pdfs, cache=CACHE, log=sys.stderr):
    """文字が生きている PDF の埋め込み MS ゴシックから、文字コード付きの輪郭(em 単位・基準線原点)を集める"""
    import pymupdf
    from fontTools.pens.basePen import BasePen
    from fontTools.ttLib import TTFont

    class Flat(BasePen):
        def __init__(s, gs):
            super().__init__(gs); s.cs = []

        def _moveTo(s, p):
            s.cs.append([p])

        def _lineTo(s, p):
            s.cs[-1].append(p)

        def _qCurveToOne(s, p1, p2):
            p0 = s.cs[-1][-1]
            for i in range(1, 5):
                t = i / 4; m = 1 - t
                s.cs[-1].append((m * m * p0[0] + 2 * m * t * p1[0] + t * t * p2[0],
                                 m * m * p0[1] + 2 * m * t * p1[1] + t * t * p2[1]))

        def _curveToOne(s, p1, p2, p3):
            p0 = s.cs[-1][-1]
            for i in range(1, 7):
                t = i / 6; m = 1 - t
                s.cs[-1].append((m ** 3 * p0[0] + 3 * m * m * t * p1[0] + 3 * m * t * t * p2[0] + t ** 3 * p3[0],
                                 m ** 3 * p0[1] + 3 * m * m * t * p1[1] + 3 * m * t * t * p2[1] + t ** 3 * p3[1]))

        def _closePath(s):
            pass

        def _endPath(s):
            pass

    refs, src, rej = {}, collections.Counter(), collections.Counter()
    for pdf in pdfs:
        try:
            doc = pymupdf.open(pdf)
        except Exception:
            continue
        fonts = {}
        for page in doc:
            fl = [f for f in page.get_fonts(full=True) if FONT_KEY in f[3] and FONT_EXCL not in f[3]]
            if not fl:
                continue
            for sp in page.get_texttrace():
                if FONT_KEY not in sp['font'] or FONT_EXCL in sp['font'] or sp['size'] <= 0:
                    continue
                for c in sp['chars']:
                    ch, gid = chr(c[0]), c[1]
                    # U+FFFD は「文字コードの対応が無い字形」。「階」の字形が FFFD で入っていた(2026-12-08)ので捨てる
                    if ch in refs or ch.isspace() or gid <= 0 or ch == '�' or not ch.isprintable():
                        continue
                    bw = (c[3][2] - c[3][0]) / sp['size']
                    for f in fl:
                        if f[0] not in fonts:
                            try:
                                _, ext, _, buf = doc.extract_font(f[0])
                                fonts[f[0]] = TTFont(io.BytesIO(buf)) if ext == 'ttf' and buf else None
                            except Exception:
                                fonts[f[0]] = None
                        ft = fonts[f[0]]
                        if ft is None:
                            continue
                        order = ft.getGlyphOrder()
                        if gid >= len(order):
                            continue
                        nm = order[gid]; gs = ft.getGlyphSet()
                        pen = Flat(gs)
                        try:
                            gs[nm].draw(pen)
                        except Exception:
                            continue
                        cs = [c2 for c2 in pen.cs if len(c2) >= 3]
                        if not cs:
                            continue
                        upem = ft['head'].unitsPerEm
                        adv = ft['hmtx'][nm][0] / upem
                        if abs(bw - adv) > 0.03:          # 字送りが合わない = フォントの取り違えか横の伸縮
                            rej['字送り不一致'] += 1
                            continue
                        refs[ch] = {'adv': round(adv, 4),
                                    'cs': [[(round(x / upem, 4), round(y / upem, 4)) for x, y in c2] for c2 in cs]}
                        src[os.path.basename(pdf)] += 1
                        break
        doc.close()
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, 'w', encoding='utf-8') as fh:
        json.dump({'_注': 'MS ゴシックの輪郭(フォントの一部)。リポジトリに置かない。PDF から作り直せる',
                   'pdfs': len(pdfs), 'refs': refs}, fh, ensure_ascii=False)
    print(f'[refs] {len(refs)} 字 ← {len(src)} PDF / 除外 {dict(rej)} → {cache}', file=log)
    return refs


def load_refs(cache=CACHE, pdf_glob=None):
    if os.path.exists(cache):
        with open(cache, encoding='utf-8') as fh:
            return json.load(fh)['refs']
    if not pdf_glob:
        raise SystemExit(f'手本のキャッシュ {cache} が無い。--refs-from "<PDF の glob>" で作る')
    return build_refs(sorted(glob.glob(pdf_glob, recursive=True)), cache)


class RefSet:
    def __init__(self, refs):
        self.chars = sorted(refs)
        self.adv = np.array([refs[c]['adv'] for c in self.chars])
        self.cs = [refs[c]['cs'] for c in self.chars]
        self.box = np.array([bbox_of(cs) for cs in self.cs])            # em 単位・基準線原点
        w = np.maximum(self.box[:, 2] - self.box[:, 0], 1e-3)
        h = np.maximum(self.box[:, 3] - self.box[:, 1], 1e-3)
        self.w, self.h = w, h
        self.lar = np.log(w / h)
        imgs = [raster(cs, tuple(b)) for cs, b in zip(self.cs, self.box)]
        self.F = np.stack([feat(im) for im in imgs])
        # **べた塗りの字**(「.」「・」「ー」「-」など)は外接矩形で正規化すると一様になり、形の相関が使えない。
        # 行の em と基準線から、大きさと高さで選ぶ(solve_run)
        self.blob = np.array([float(im.mean()) > BLOB for im in imgs])
        self.yc = (self.box[:, 1] + self.box[:, 3]) / 2                 # 字の縦の中心(基準線から、em 単位)
        self.idx = {c: i for i, c in enumerate(self.chars)}


# ------------------------------------------------------------------ 候補(PDF の小さな塗りパス)
def page_tf(page):
    W, H = page.rect.width * PT, page.rect.height * PT
    return (lambda p: (p.x * PT - W / 2, H / 2 - p.y * PT)), W, H


def candidates(page, drawings=None):
    tf, _, _ = page_tf(page)
    out = []
    for d in (drawings if drawings is not None else page.get_drawings()):
        if d.get('type') != 'f' or not d.get('fill'):
            continue
        fill = tuple(round(x, 3) for x in d['fill'])
        if fill == (1.0, 1.0, 1.0):
            continue
        r = d['rect']
        if r.width * PT > GLYPH_MAX or r.height * PT > GLYPH_MAX:
            continue
        cs = contours_of(d['items'], tf)
        if not cs:
            continue
        out.append({'seq': d['seqno'], 'fill': fill, 'cs': cs, 'box': bbox_of(cs), 'nsub': len(cs), 'items': d['items']})
    return out


# 回転: 文字の角度 θ(反時計回り)。ページ座標 → 文字の座標(行に沿って x、上に y)
ROT = {0: lambda x, y: (x, y), 90: lambda x, y: (y, -x), 270: lambda x, y: (-y, x)}
UNROT = {0: lambda x, y: (x, y), 90: lambda x, y: (-y, x), 270: lambda x, y: (y, -x)}


def local_box(box, th):
    x0, y0, x1, y1 = box
    pts = [ROT[th](x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def match_all(cands, RS, top=8):
    """候補ごと・角度ごとに、手本の上位を (相関, 手本番号) で返す"""
    keyed = {}
    for c in cands:      # 同じ形(位置を除いて 0.01mm で一致)は1回だけ塗る
        x0, y0 = c['box'][0], c['box'][1]
        k = tuple(tuple((round(x - x0, 2), round(y - y0, 2)) for x, y in cc) for cc in c['cs'])
        keyed.setdefault(k, []).append(c)
    for k, cs in keyed.items():
        c0 = cs[0]
        img = raster(c0['cs'], c0['box'])
        blob = float(img.mean()) > BLOB
        res = {}
        # 文字の座標で正規化した像 = ページの像を回したもの。90°(反時計)に描かれた字は時計回りに 90° 回して立てる
        for th, im in ((0, img), (90, np.rot90(img, -1)), (270, np.rot90(img, 1))):
            f = feat(im)
            lb = local_box(c0['box'], th)
            lar = math.log(max(lb[2] - lb[0], 1e-3) / max(lb[3] - lb[1], 1e-3))
            with np.errstate(all='ignore'):    # macOS の Accelerate が出す見かけだけの警告(値は 64bit 計算と 6e-8 で一致 2026-12-09)
                s = RS.F @ f
            s[np.abs(RS.lar - lar) > AR_TOL] = -1.0
            o = np.argsort(-s)[:top]
            res[th] = [(float(s[i]), int(i)) for i in o if s[i] > 0]
        for c in cs:
            c['m'] = res; c['blob'] = blob
    return cands


# ------------------------------------------------------------------ 行にまとめる
def glyph_geom(c, th, ri, RS):
    """候補 c を角度 th・手本 ri と読んだときの (原点 x, 基準線 y, em_x, em_y)。文字の座標"""
    lb = local_box(c['box'], th)
    rb = RS.box[ri]
    emx = (lb[2] - lb[0]) / RS.w[ri]
    emy = (lb[3] - lb[1]) / RS.h[ri]
    return lb[0] - rb[0] * emx, lb[1] - rb[1] * emy, emx, emy, lb


def runs_of(cands, all_seq):
    """描画順に連続し、位置が近い候補を行の種にする(白の塗りは間にあっても続いているとみなす)"""
    bys = {c['seq']: c for c in cands}
    order = sorted(bys)
    runs, cur = [], []
    prev = None
    for s in order:
        c = bys[s]
        if prev is not None:
            gap_ok = all(t in all_seq['white'] for t in range(prev['seq'] + 1, s))
            a, b = prev['box'], c['box']
            sz = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
            dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
            dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
            near = (dx < 4 * sz and dy < 0.5 * sz) or (dy < 4 * sz and dx < 0.5 * sz)
            if not (gap_ok and near):
                runs.append(cur); cur = []
        cur.append(c); prev = c
    if cur:
        runs.append(cur)
    return runs


def _variant(a, b):
    """同じ字の別の形(半角/全角)か、形がほぼ同じで大きさ・高さでしか分けられない組"""
    if unicodedata.normalize('NFKC', a) == unicodedata.normalize('NFKC', b):
        return True
    return any(a in g and b in g for g in CONFUSE)


def margin(m, RS):
    """最上位と、別の字(同じ字の別の形を除く)の最上位との相関の差"""
    if not m:
        return 0.0
    s0, i0 = m[0]
    return s0 - max([s for s, i in m[1:] if not _variant(RS.chars[i], RS.chars[i0])] or [0.0])


def accepted(m, RS):
    """候補の列 m [(相関, 手本番号)] の最上位を受け入れるか。相関が十分高いか、別の字との差が十分あるか"""
    if not m:
        return False
    s0, i0 = m[0]
    if s0 >= SCORE_OK:
        return True
    return s0 >= SCORE_LOW and margin(m, RS) >= MARGIN


def _pick(c, th, RS, emx=None, emy=None):
    """角度 th での最上位の読み"""
    m = c['m'].get(th) or []
    return m[0] if m else None


def vote_th(run):
    tot = {th: sum((c['m'].get(th) or [(0, 0)])[0][0] for c in run) for th in (0, 90, 270)}
    return max(tot, key=tot.get)


def split_run(run, th):
    """描画順の種を、文字の座標で「同じ行・前へ進む・離れすぎない」ところで切る(注記の次の行などを分ける)"""
    pieces, cur = [], [run[0]]
    for a, b in zip(run, run[1:]):
        la, lb = local_box(a['box'], th), local_box(b['box'], th)
        ha, hb = la[3] - la[1], lb[3] - lb[1]
        wa, wb = la[2] - la[0], lb[2] - lb[0]
        # べた塗りで、隣の字の高さの 1.6 倍より長い棒は字ではない(ある注記の前の 7mm の引出線 2026-12-09)
        if (a.get('blob') and wa > 1.6 * max(hb, 1e-6)) or (b.get('blob') and wb > 1.6 * max(ha, 1e-6)):
            pieces.append(cur); cur = [b]
            continue
        hmax = max(ha, hb, 1e-6)
        ov = min(la[3], lb[3]) - max(la[1], lb[1])           # 縦の重なり
        same_line = ov > 0.3 * min(ha, hb) or (min(ha, hb) < 0.25 * hmax and ov > -0.3 * hmax)   # 「ー」「.」は低い
        step = lb[0] - la[2]
        href = max(min(ha, hb), 0.3 * hmax)       # 低い方の字。「4100」の 12mm 先の縦の目盛り線を行に含めた(2026-12-09)
        if same_line and -0.3 * hmax < step < 4.0 * href:
            cur.append(b)
        else:
            pieces.append(cur); cur = [b]
    pieces.append(cur)
    return pieces


def split_by_size(run, RS, th, tol=0.15):
    """字ごとの em(見分けのつく字の手本の高さから)が tol を超えて変わるところで行を切る"""
    est = []
    for c in run:
        m = c['m'].get(th) or []
        if not c.get('blob') and accepted(m, RS) and RS.h[m[0][1]] > 0.25:
            est.append(glyph_geom(c, th, m[0][1], RS)[3])
        else:
            est.append(None)
    parts, cur, cur_em = [], [], None
    for c, e in zip(run, est):
        if e is not None and cur_em is not None and abs(math.log(e / cur_em)) > tol:
            parts.append(cur); cur = []; cur_em = None
        cur.append(c)
        if e is not None:
            cur_em = e if cur_em is None else cur_em
    if cur:
        parts.append(cur)
    return parts


GAP_RETRY = ('描き戻すと元の字と重ならない', '字が重なる(字送りが負)', '字の間が広すぎる', '基準線がそろわない')


def split_at_gaps(run, th):
    """字の間が字の高さの 0.45 倍を超える所(空白)で切る。別々の文字列が空白をはさんで並んでいる行を分ける"""
    hs = sorted(local_box(c['box'], th)[3] - local_box(c['box'], th)[1] for c in run)
    href = hs[len(hs) // 2] if hs else 1.0
    parts, cur = [], [run[0]]
    for a, b in zip(run, run[1:]):
        if local_box(b['box'], th)[0] - local_box(a['box'], th)[2] > 0.45 * href:
            parts.append(cur); cur = []
        cur.append(b)
    parts.append(cur)
    return parts


def _kind(ch):
    if ch is None:
        return None
    if ch.isdigit():
        return 'd'
    if ch.isascii() and ch.isalpha():
        return 'a'
    if 'ｦ' <= ch <= 'ﾟ':
        return 'hk'          # 半角カナ
    if 'ァ' <= ch <= 'ヶ' or ch == 'ー':
        return 'k'           # 全角カナ
    return 'o'


def context_fix(gl, RS, from_ref):
    """形がほぼ同じ字を、前後の字の種類で直す(2026-12-09 の最終点検で見つかった取り違え)

    1. 数字・小数点・O/o/l/I が続く区間に本物の数字があれば、区間の O/o/l/I はまとめて数字にする。
       1字ずつ見ると「1200」の「OO」は隣が O で寄せられなかった(「12OO」「41OO」など 25行)。
       **英字のすぐ後ろの O は残す**(「NO.1」)
    2. 棒: 前後が数字・英字なら「-」、前が半角カナなら「ｰ」、前が全角カナなら「ー」、それ以外(漢字・かなの後・行頭)は「一」
       (「令126条の2ｰ1項」「認定番号の CASｰ」「出口のーに至る」を直す)
    3. 点: 前後が英数字なら半角の「.」(「DRG．NO.」)
    """
    def put(i, ch):
        if ch in RS.idx and gl[i]['ri'] is not None and not gl[i]['c'].get('vis') and gl[i]['ch'] != ch:
            keep = gl[i].get('alts')
            gl[i] = {**from_ref(gl[i]['c'], RS.idx[ch], gl[i]['s']), **({'alts': keep} if keep is not None else {})}
    chs = lambda: [g['ch'] for g in gl]
    # 1. 数字の区間
    c = chs(); i = 0
    while i < len(c):
        if c[i].isdigit() or c[i] in TO_DIGIT or c[i] in '.,':
            j = i
            while j < len(c) and (c[j].isdigit() or c[j] in TO_DIGIT or c[j] in '.,'):
                j += 1
            if any(x.isdigit() for x in c[i:j]):
                for k in range(i, j):
                    if c[k] in TO_DIGIT and not (k == i and k > 0 and _kind(c[k - 1]) == 'a'):
                        put(k, TO_DIGIT[c[k]])
            i = j
        else:
            i += 1
    # 2. 棒 と 3. 点
    BARS = set('-ー一－ｰ―‐')
    c = chs()
    for i, ch in enumerate(c):
        pv = c[i - 1] if i > 0 else None
        nx = c[i + 1] if i + 1 < len(c) else None
        if ch in BARS:
            kp, kn = _kind(pv), _kind(nx)
            if kp in ('d', 'a') or (kp is None and kn in ('d', 'a')):
                want = '-' if (kn in ('d', 'a', None)) else ch
            elif kp == 'hk':
                want = 'ｰ'
            elif kp == 'k':
                want = 'ー'
            else:
                want = '一' if ch in 'ー一' else ch
            if want != ch and _variant(want, ch):
                put(i, want)
        elif ch in '.．' and (_kind(pv) in ('d', 'a') or _kind(nx) in ('d', 'a')):
            put(i, '.')


def _cls(ch):
    if ch.isdigit():
        return 'd'
    if ('A' <= ch <= 'Z') or ('a' <= ch <= 'z') or ('Ａ' <= ch <= 'Ｚ') or ('ａ' <= ch <= 'ｚ'):
        return 'a'
    return 'o'


def solve_run(run, RS, th):
    """1行を読む。返り値: dict(ok, th, text, glyphs, ...)。ok=False は「読めない字を含む」

    glyphs の要素は dict(c=候補, ch=字, ri=手本番号 or None(目視で読んだ手本に無い字), s=相関, adv=字送り(em), box=em 単位の外接矩形)
    """
    n = len(run)

    def fail(why, **kw):
        return {'ok': False, 'th': th, 'why': why, 'n': n, **kw}
    # 1回目: 見分けのつく字(近い候補が1つ)から行の em と基準線を出す
    sure = []
    for c in run:
        if c.get('blob') or c.get('vis'):
            continue
        m = c['m'].get(th) or []
        if accepted(m, RS) and not any(s >= m[0][0] - NEAR for s, i in m[1:]):
            ox, by, ex, ey, lb = glyph_geom(c, th, m[0][1], RS)
            sure.append((ex, ey, RS.w[m[0][1]], RS.h[m[0][1]], by))
    if not any(s[3] > 0.25 for s in sure):
        return fail('見分けのつく字が無い', linework=True)     # 棒・点だけの並び = 破線・ハッチの疑い
    emy = float(np.median([s[1] for s in sure if s[3] > 0.25]))
    wide = [s[0] for s in sure if s[2] > 0.25]
    emx = float(np.median(wide)) if wide else emy               # 細い字だけの行(「11」など)は縦横同じとみなす
    base = float(np.median([s[4] for s in sure if s[3] > 0.25]))

    def err(c, i):
        lb = local_box(c['box'], th)
        w, h = lb[2] - lb[0], lb[3] - lb[1]
        q = 0.05     # 座標の刻み(0.042mm)。細い棒の太さの比がぶれるのを抑える
        return (abs(math.log((w + q) / (RS.w[i] * emx + q))) +
                abs(math.log((h + q) / (RS.h[i] * emy + q))) +
                2.0 * abs((lb[1] + lb[3]) / 2 - (base + RS.yc[i] * emy)) / emy)

    def from_ref(c, i, sc):
        return {'c': c, 'ch': RS.chars[i], 'ri': int(i), 's': sc, 'adv': float(RS.adv[i]), 'box': tuple(RS.box[i])}
    # 2回目: 全字を読む。形がほぼ同じ候補は、大きさと基準線からの高さで選ぶ(。/ﾟ、ー/一、半角/全角 など)
    blob_ix = np.flatnonzero(RS.blob)
    gl = []
    for c in run:
        if c.get('vis') and c['vis'] not in RS.idx:
            # 目視で読んだ、手本に無い字。字送りは全角 1em・半角 0.5em、字は枠の中央にあるとみなす
            ch = c['vis']
            adv = 1.0 if unicodedata.east_asian_width(ch) in 'WFA' else 0.5   # MS ゴシックは「曖昧」(◆ … ○)も全角
            lb = local_box(c['box'], th)
            ox = (lb[0] + lb[2]) / 2 - adv * emx / 2
            gl.append({'c': c, 'ch': ch, 'ri': None, 's': 1.0, 'adv': adv,
                       'box': ((lb[0] - ox) / emx, (lb[1] - base) / emy, (lb[2] - ox) / emx, (lb[3] - base) / emy)})
            continue
        if c.get('vis'):
            gl.append(from_ref(c, RS.idx[c['vis']], 1.0))
            continue
        if c.get('blob'):
            e = [(err(c, i), i) for i in blob_ix]
            e0, j = min(e) if e else (9, -1)
            if e0 > BLOB_ERR:
                return fail('読めない字(べた塗り)', score_min=0.0)
            g = from_ref(c, j, 0.9)
            g['alts'] = [int(i) for ei, i in e if ei <= e0 + 0.15 and i != j and _variant(RS.chars[i], RS.chars[j])]
            gl.append(g)
            continue
        m = c['m'].get(th) or []
        if not accepted(m, RS):
            return fail('読めない字', score_min=round(min(((c2['m'].get(th) or [(0, 0)])[0][0] for c2 in run)), 3))
        top = RS.chars[m[0][1]]
        near = [(s, i) for s, i in m if s >= m[0][0] - NEAR or (_variant(RS.chars[i], top) and s >= m[0][0] - 0.12)]
        near.sort(key=lambda t: err(c, t[1]))
        gl.append(from_ref(c, near[0][1], near[0][0]))

    def neighbor(i, step):          # 「.」「,」を飛ばした隣(「0.494」の 0 は「.」の先の 4 で数字とわかる)
        j = i + step
        while 0 <= j < len(gl) and gl[j]['ch'] in '.,，．':
            j += step
        return gl[j]['ch'] if 0 <= j < len(gl) else None
    # 数字に挟まれた O・l・B は数字に、英字に挟まれた 0 は英字に寄せる(形がほぼ同じ組)
    for i, g in enumerate(gl):
        if g['ri'] is None or g['c'].get('vis'):
            continue
        nb = [x for x in (neighbor(i, -1), neighbor(i, 1)) if x]
        alt = None
        if g['ch'] in TO_DIGIT and nb and all(_cls(x) == 'd' or x in '±+＋' for x in nb) and any(_cls(x) == 'd' or x == '±' for x in nb):
            alt = TO_DIGIT[g['ch']]
        elif g['ch'] in TO_ALPHA and nb and all(_cls(x) == 'a' for x in nb):
            alt = TO_ALPHA[g['ch']]
        if alt and alt in RS.idx and any(j == RS.idx[alt] and sc >= g['s'] - 0.08 for sc, j in (g['c']['m'].get(th) or [])):
            gl[i] = from_ref(g['c'], RS.idx[alt], g['s'])
    context_fix(gl, RS, from_ref)
    # 大きさのそろい: 縦の寸法が十分な字の em が行の em から外れたら読み違い
    for g in gl:
        if g['ri'] is None:
            continue
        ox, by, ex, ey, lb = glyph_geom(g['c'], th, g['ri'], RS)
        if RS.h[g['ri']] > 0.25 and abs(math.log(ey / emy)) > 0.18:
            return fail('字の大きさがそろわない')

    # 原点と基準線(手本の em 寸法と行の em から)
    def layout(gl):
        org = []
        for g in gl:
            lb = local_box(g['c']['box'], th)
            org.append((lb[0] - g['box'][0] * emx, lb[1] - g['box'][1] * emy))
        # 字送り: 隣の原点の差 - 手本の字送り×em = 間隔(+空白)
        d = [org[i + 1][0] - org[i][0] - gl[i]['adv'] * emx for i in range(len(gl) - 1)]
        small = [v for v in d if v < 0.35 * emx]
        pitch = max(0.0, float(np.median(small))) if small else 0.0
        return org, d, pitch
    org, d, pitch = layout(gl)
    # **半角と全角は形が同じで字送りだけ違う**(1/１、(/( など)。隣との字送りが合う方を採る
    for _ in range(2):
        changed = False
        for i, g in enumerate(gl):
            if g['ri'] is None or g['c'].get('vis'):
                continue
            alt = [j for sc, j in (g['c']['m'].get(th) or []) if j != g['ri'] and _variant(RS.chars[j], g['ch'])
                   and sc >= g['s'] - 0.12 and abs(RS.adv[j] - RS.adv[g['ri']]) > 0.2]
            alt += [j for j in g.get('alts', []) if abs(RS.adv[j] - RS.adv[g['ri']]) > 0.2]   # べた塗り(「.」/「．」)
            if not alt:
                continue

            def resid(j, i=i, g=g):
                lb = local_box(g['c']['box'], th)
                o = lb[0] - RS.box[j][0] * emx
                unit = 0.5 * emx + pitch
                r = 0.0
                for v in ([org[i + 1][0] - o - RS.adv[j] * emx - pitch] if i + 1 < len(gl) else []) + \
                         ([o - org[i - 1][0] - gl[i - 1]['adv'] * emx - pitch] if i > 0 else []):
                    r += min(abs(v), abs(v - max(1, round(v / unit)) * unit) + 0.05 * emx)
                return r
            best = min([g['ri']] + alt, key=resid)
            if best != g['ri']:
                a2 = g.get('alts')
                gl[i] = from_ref(g['c'], best, g['s']); changed = True
                if a2 is not None:
                    gl[i]['alts'] = [j for j in a2 + [g['ri']] if j != best]
        if not changed:
            break
        org, d, pitch = layout(gl)
    for o, g in zip(org, gl):
        if g['ri'] is not None and RS.h[g['ri']] > 0.25 and abs(o[1] - base) > 0.15 * emy:
            return fail('基準線がそろわない')
    if all(g['ch'] in SIMPLE for g in gl) and all(g['c']['nsub'] == 1 for g in gl):
        return fail('棒・点だけ(破線・ハッチの疑い)', linework=True)
    if any(v < -0.25 * emx for v in d):
        return fail('字が重なる(字送りが負)')
    text = gl[0]['ch']
    cum, cnt = [0.0], [0]        # 各字の原点までの字送り(em 単位)と字数(空白を含む)
    for i, v in enumerate(d):
        extra = v - pitch
        sp, k = '', 0
        if extra > 0.35 * emx:
            full = gl[i]['adv'] > 0.75 and gl[i + 1]['adv'] > 0.75
            unit = (emx if full else 0.5 * emx) + pitch
            k = int(round(extra / unit))
            if k > 8:
                return fail('字の間が広すぎる')
            sp = ('\u3000' if full else ' ')
            text += sp * k
        text += gl[i + 1]['ch']
        cum.append(cum[-1] + gl[i]['adv'] + k * (1.0 if sp == '\u3000' else 0.5))
        cnt.append(cnt[-1] + 1 + k)
    if len(gl) >= 3 and cum[-1] > 0:
        # **字送りの em は字の並びの位置から決める。**字の幅から出した em は 0.5% 大きく、16字で 0.15mm ずれて
        # 小さな字の描き戻しが合わなかった(「はSGLからの計画レベルを示す。」2026-12-09)。
        # 原点 = o0 + a×字送り + 間隔×字数。間隔が負になるなら 0 として a だけ合わせる
        X = np.array([o[0] for o in org]); C = np.array(cum); K = np.array(cnt, float)
        A = np.stack([np.ones_like(C), C, K], 1)
        (o0, a, pt), *_ = np.linalg.lstsq(A, X, rcond=None)
        if pt < 0 or abs(np.linalg.det(A.T @ A)) < 1e-9:
            (o0, a), *_ = np.linalg.lstsq(A[:, :2], X, rcond=None); pt = 0.0
        if abs(math.log(a / emx)) < 0.05:          # 字の幅からの em と 5% 以内なら、並びから決めた値を採る
            emx, pitch = float(a), float(pt)
            org = [(float(o0), org[0][1])] + org[1:]
    return {'ok': True, 'th': th, 'text': text, 'glyphs': gl, 'emx': float(emx), 'emy': float(emy),
            'origin': org[0], 'base': base, 'pitch': pitch, 'n': len(run),
            'score_min': round(min(g['s'] for g in gl), 3), 'vis': sum(1 for g in gl if g['c'].get('vis'))}


def moji_entity(r, RS, layer, color):
    """行の読みから CDataMoji を作る(文字の座標 → ページ座標)"""
    th = r['th']
    sy = r['emy'] / EM_PER_SY
    sx = r['emx'] / EM_PER_SY
    lx, ly = r['origin'][0], r['base'] - BASE_PER_SY * sy
    x1, y1 = UNROT[th](lx, ly)
    # 字送りは読んだ字ごとの値(目視で読んだ手本に無い字は全角 1em・半角 0.5em)+ 空白
    adv = sum(g['adv'] for g in r['glyphs']) + sum(0.5 if ch == ' ' else 1.0 for ch in r['text'] if ch in (' ', '　'))
    length = adv * sx + max(0, len(r['text']) - 1) * r['pitch']
    x2, y2 = UNROT[th](lx + length, ly)
    return {'kind': 'CDataMoji', 'layer': layer, 'glayer': 0, 'color': color, 'style': 1, 'width': 0, 'flg': 0,
            'group': 0, 'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2, 'shu': 0, 'sx': sx, 'sy': sy,
            'pitch': r['pitch'], 'angle': float(th), 'font': FONT_NAME, 'text': r['text']}


# ------------------------------------------------------------------ 実点(寸法の●)
def find_dots(cands):
    """丸い塗り(直径 0.5〜1.5mm・輪郭1本)を実点にする。試した図面の寸法の●は2つのパス(縁取りの輪と塗り)が重なっていたので中心でまとめる"""
    dots = []
    for c in cands:
        if c['nsub'] != 1:
            continue
        x0, y0, x1, y1 = c['box']
        w, h = x1 - x0, y1 - y0
        if not (DOT_D[0] <= w <= DOT_D[1] and DOT_D[0] <= h <= DOT_D[1]) or abs(w - h) > 0.15 * max(w, h):
            continue
        P = np.asarray(c['cs'][0], float)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        # 丸さは**面積比**で見る。試した図面の●の輪郭は 0.042mm 刻みの階段状の多角形で、半径のばらつき(8%)では落ちた(2026-12-09)
        area = 0.5 * abs(float(np.dot(P[:, 0], np.roll(P[:, 1], -1)) - np.dot(P[:, 1], np.roll(P[:, 0], -1))))
        if len(P) < 8 or not (0.85 <= area / (math.pi * w * h / 4) <= 1.08):
            continue
        dots.append((cx, cy, (w + h) / 2, c))
    merged = []
    for cx, cy, d, c in sorted(dots, key=lambda t: (t[0], t[1])):
        for m in merged:
            if abs(m['x'] - cx) < 0.15 and abs(m['y'] - cy) < 0.15:
                m['seqs'].append(c['seq']); m['d'] = max(m['d'], d)
                break
        else:
            merged.append({'x': cx, 'y': cy, 'd': d, 'seqs': [c['seq']], 'fill': c['fill']})
    # ●の**縁取りの輪**(塗りの●と中心が同じ、少し大きい輪)も同じ実点に含める。
    # 塗りの●が無い所の細い輪(白抜きの○、面積比 0.29)は実点にしない(円として線に戻る)
    taken = {q for m in merged for q in m['seqs']}
    for c in cands:
        if c['seq'] in taken:
            continue
        x0, y0, x1, y1 = c['box']
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        for m in merged:
            if abs(m['x'] - cx) < 0.1 and abs(m['y'] - cy) < 0.1 and max(x1 - x0, y1 - y0) <= m['d'] + 0.3:
                m['seqs'].append(c['seq']); break
    return merged


# ------------------------------------------------------------------ 自己検算(読んだ文字を手本で描き戻して元の字と重ねる)
def text_contours(r, RS):
    """行の読み r を、手本の輪郭で描いたときのページ座標の輪郭(moji_entity と同じ置き方の逆)。
    手本に無い字(目視で読んだ字)は元の輪郭をそのまま使う"""
    th, emx, emy = r['th'], r['emx'], r['emy']
    x, out, gi = r['origin'][0], [], iter(r['glyphs'])
    for ch in r['text']:
        if ch in (' ', '\u3000'):
            x += (0.5 if ch == ' ' else 1.0) * emx + r['pitch']
            continue
        g = next(gi)
        if g['ri'] is None:
            out += g['c']['cs']
        else:
            for c in RS.cs[g['ri']]:
                out.append([UNROT[th](x + px * emx, r['base'] + py * emy) for px, py in c])
        x += g['adv'] * emx + r['pitch']
    return out


def iou(csa, csb, res=0.04):
    """2つの輪郭の組を同じ格子に塗って IoU をとる(偶奇で塗る。同じフォントどうしなので差は出ない)"""
    from PIL import Image, ImageDraw
    ba, bb = bbox_of(csa), bbox_of(csb)
    x0, y0 = min(ba[0], bb[0]) - 0.1, min(ba[1], bb[1]) - 0.1
    x1, y1 = max(ba[2], bb[2]) + 0.1, max(ba[3], bb[3]) + 0.1
    nx, ny = max(2, int((x1 - x0) / res)), max(2, int((y1 - y0) / res))
    if nx * ny > 4_000_000:
        return 0.0

    def paint(cs):
        acc = np.zeros((ny, nx), bool)
        for c in cs:
            im = Image.new('1', (nx, ny), 0)
            ImageDraw.Draw(im).polygon([((x - x0) / res, (y1 - y) / res) for x, y in c], fill=1)
            acc ^= np.asarray(im, bool)
        return acc
    A, B = paint(csa), paint(csb)
    u = (A | B).sum()
    return float((A & B).sum() / u) if u else 0.0


# ------------------------------------------------------------------ 全体
def page_text(page, RS, linework=None, labels=None, log=sys.stderr):
    """1頁の文字と実点を読む。返り値: dict(texts=[行の読み], bad=[読めなかった行], dots=[...], skip=set(seqno))

    linework(c): 候補 c が線で描ける図形(通り芯の丸など)なら True。1字だけの行を文字にしないために使う
    labels: {seqno: 字}。目視で読んだ字。字が '#' のものは「文字ではない記号・線」で、行から切り離して輪郭のまま残す
    """
    drawings = page.get_drawings()
    white = {d['seqno'] for d in drawings if d.get('fill') and tuple(round(x, 3) for x in d['fill']) == (1.0, 1.0, 1.0)}
    cands = candidates(page, drawings)
    dots = find_dots(cands)
    dot_seq = {s for m in dots for s in m['seqs']}
    gc = [c for c in cands if c['seq'] not in dot_seq]
    match_all(gc, RS)
    for c in gc:
        lab = (labels or {}).get(c['seq'])
        if lab == '#':
            c['sym'] = True
        elif lab:
            c['vis'] = lab
    texts, bad, syms, why = [], [], [], collections.Counter()

    def pieces(seed):
        for run in split_run(seed, vote_th(seed)):
            cur = []
            for c in run:
                if c.get('sym'):
                    syms.append(c)
                    if cur:
                        yield cur
                    cur = []
                else:
                    cur.append(c)
            if cur:
                yield cur
    for seed in runs_of(gc, {'white': white}):
        for run in pieces(seed):
            multi = sum(1 for c in run if c['nsub'] >= 2)
            if len(run) == 1 and (multi == 0 or (linework and linework(run[0]))):
                continue                           # 輪郭1本の単独・線で描ける図形 = 従来どおり pdf_to_jww に任せる
            r = solve_run(run, RS, vote_th(run))
            if not r['ok'] and r['why'] == '字の大きさがそろわない':
                parts = split_by_size(run, RS, vote_th(run))
                if len(parts) > 1:
                    for part in parts:
                        rr = solve_run(part, RS, vote_th(part))
                        if rr['ok'] and (len(part) > 1 or rr['score_min'] >= SCORE_SINGLE):
                            rr['iou'] = iou(text_contours(rr, RS), [cc for g in rr['glyphs'] for cc in g['c']['cs']])
                            if rr['iou'] >= IOU_OK:
                                rr['fill'] = collections.Counter(g['c']['fill'] for g in rr['glyphs']).most_common(1)[0][0]
                                texts.append(rr)
                                continue
                        bad.append({'run': part, **(rr if not rr['ok'] else {**rr, 'ok': False, 'why': '大きさで切った後に読めない'})})
                        why[bad[-1]['why']] += 1
                    continue
            if r['ok'] and len(run) == 1 and r['score_min'] < SCORE_SINGLE and not (
                    run[0]['nsub'] >= 2 and r['score_min'] >= 0.88 and margin(run[0]['m'].get(r['th']) or [], RS) >= MARGIN):
                r = {'ok': False, 'th': r['th'], 'why': '1字だけで相関が低い', 'n': 1}
            if r['ok']:
                r['iou'] = iou(text_contours(r, RS), [cc for g in r['glyphs'] for cc in g['c']['cs']])
                if r['iou'] < IOU_OK:
                    r = {'ok': False, 'th': r['th'], 'why': '描き戻すと元の字と重ならない', 'n': len(run), 'text': r['text']}
            if not r['ok'] and r['why'] in GAP_RETRY:
                parts = split_at_gaps(run, r['th'])
                if len(parts) > 1:
                    for part in parts:
                        if len(part) == 1 and part[0]['nsub'] == 1:
                            continue                   # 輪郭1本の1字は pdf_to_jww に任せる
                        rr = solve_run(part, RS, r['th'])
                        if rr['ok']:
                            rr['iou'] = iou(text_contours(rr, RS), [cc for g in rr['glyphs'] for cc in g['c']['cs']])
                            if rr['iou'] >= IOU_OK and (len(part) > 1 or rr['score_min'] >= 0.88):
                                rr['fill'] = collections.Counter(g['c']['fill'] for g in rr['glyphs']).most_common(1)[0][0]
                                rr['split'] = '空白で切った'
                                texts.append(rr)
                                continue
                            rr = {**rr, 'ok': False, 'why': '空白で切った後も重ならない'}
                        if rr.get('linework'):
                            continue
                        bad.append({'run': part, **rr}); why[rr['why']] += 1
                    continue
            if r['ok']:
                r['fill'] = collections.Counter(g['c']['fill'] for g in r['glyphs']).most_common(1)[0][0]
                texts.append(r)
            elif r.get('linework'):
                continue                           # 破線・ハッチの切れ端。pdf_to_jww に任せる
            else:
                # **文字らしい行だけ**を「読めず輪郭のまま」にする(半分以上の字が手本に当たる)。
                # それ以外(図面の短い線の並び)は pdf_to_jww の線の判定に任せる
                hi = sum(1 for c in run if (c['m'].get(r['th']) or [(0, 0)])[0][0] >= SCORE_OK)
                if hi >= max(2, 0.5 * len(run)) or (len(run) == 1 and multi):
                    bad.append({'run': run, **r}); why[r['why']] += 1
    skip = set(dot_seq)
    for r in texts:
        skip |= {g['c']['seq'] for g in r['glyphs']}
    for b in bad:
        skip |= {c['seq'] for c in b['run']}
    print(f'[text] 候補 {len(cands)} / 実点 {len(dots)} / 文字にした行 {len(texts)}'
          f'(字 {sum(len(r["glyphs"]) for r in texts)}・うち目視 {sum(r["vis"] for r in texts)})/ 読めず輪郭のまま {len(bad)} 行'
          f'(字 {sum(len(b["run"]) for b in bad)}) {dict(why)} / 目視で記号とした {len(syms)}', file=log)
    return {'texts': texts, 'bad': bad, 'syms': syms, 'dots': dots, 'skip': skip, 'why': dict(why), 'n_cands': len(cands)}


def dim_check(texts, dots, scale):
    """**読みの検算**: 寸法の数字(数字とカンマだけの行)と、その下の寸法線の両端の実点の間の距離 × 縮尺を比べる。
    **検算にだけ使う。**合わないものは【要精査】として一覧に出し、距離から数字を埋めることはしない(逆算になる)"""
    import re
    out = {'調べた': 0, '合う': 0, '合わない': [], '端の実点が見つからない': 0}
    P = [(m['x'], m['y']) for m in dots]
    for r in texts:
        t = r['text'].replace(',', '')
        if not re.fullmatch(r'\d{2,6}', t):
            continue
        th, emy = r['th'], r['emy']
        L = [ROT[th](x, y) for x, y in P]                     # 文字の座標に写した実点
        x0 = r['origin'][0]
        x1 = x0 + sum(g['adv'] for g in r['glyphs']) * r['emx'] + (len(r['glyphs']) - 1) * r['pitch']
        xc = (x0 + x1) / 2
        # 寸法線は文字の下(基準線から 0〜1.5em)。同じ高さの実点のうち、文字の中心の左右で最も近いもの
        row = [(x, y) for x, y in L if r['base'] - 1.5 * emy <= y <= r['base'] + 0.1 * emy]
        best = None
        for yy in sorted({round(y, 2) for x, y in row}, key=lambda v: r['base'] - v):
            xs = sorted(x for x, y in row if abs(y - yy) < 0.05)
            lt = [x for x in xs if x < xc]; rt = [x for x in xs if x > xc]
            if lt and rt:
                best = (max(lt), min(rt)); break
        out['調べた'] += 1
        if not best:
            out['端の実点が見つからない'] += 1
            continue
        mm = (best[1] - best[0]) * scale
        if abs(mm - int(t)) <= 0.03 * scale:             # 座標の刻み 1/600 インチ(0.042mm)の 1.5 倍に収まるか
            out['合う'] += 1
        else:
            out['合わない'].append({'読み': r['text'], '実点の間(実寸mm)': round(mm), 'xy': [round(v, 2) for v in UNROT[th](x0, r['base'])]})
    return out


def load_labels(path, page_no):
    """目視の読み。{"page": 20, "読み": [{"字": "例", "seq": [12345, ...], ...}, ...]}。字 '#' は記号・線"""
    with open(path, encoding='utf-8') as fh:
        d = json.load(fh)
    if d.get('page') not in (None, page_no):
        raise SystemExit(f"目視の読みは {d.get('page')} 頁のもの(指定は {page_no} 頁)")
    return {int(q): r['字'] for r in d['読み'] if r.get('字') for q in r['seq']}


def simplify(c, tol=0.01):
    """閉じた多角形の頂点を間引く(Douglas-Peucker、紙 mm)。座標の刻みは 0.042mm なので 0.01mm は見た目に出ない"""
    if len(c) <= 4:
        return c
    P = np.asarray(c, float)
    far = int(np.argmax(np.hypot(P[:, 0] - P[0, 0], P[:, 1] - P[0, 1])))

    def dp(a, b):
        if b <= a + 1:
            return [a]
        seg = P[b % len(P)] - P[a]
        L = math.hypot(seg[0], seg[1])
        q = P[a + 1:b]
        d = (np.abs(seg[0] * (q[:, 1] - P[a, 1]) - seg[1] * (q[:, 0] - P[a, 0])) / L) if L > 1e-12 else np.hypot(q[:, 0] - P[a, 0], q[:, 1] - P[a, 1])
        k = int(np.argmax(d))
        if d[k] <= tol:
            return [a]
        return dp(a, a + 1 + k) + dp(a + 1 + k, b)
    keep = dp(0, far) + dp(far, len(P))
    return [tuple(P[i]) for i in keep]


def contour_lines(cs, layer, color, tol=0.01):
    out = []
    for c in cs:
        c = simplify(c, tol)
        for i in range(len(c)):
            a, b = c[i], c[(i + 1) % len(c)]
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6:
                out.append({'kind': 'CDataSen', 'layer': layer, 'color': color, 'style': 1,
                            'x1': a[0], 'y1': a[1], 'x2': b[0], 'y2': b[1]})
    return out


if __name__ == '__main__':
    import argparse
    import pymupdf
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pdf'); ap.add_argument('--page', type=int, required=True)
    ap.add_argument('--refs-from', help='手本を作る PDF の glob(キャッシュが無いとき)')
    ap.add_argument('--ref-cache', default=CACHE)
    ap.add_argument('--probe', help='読みの一覧(JSON)の出力先')
    ap.add_argument('--labels', help='目視の読み(JSON)。load_labels の形')
    a = ap.parse_args()
    RS = RefSet(load_refs(a.ref_cache, a.refs_from))
    pg = pymupdf.open(a.pdf)[a.page - 1]
    res = page_text(pg, RS, labels=load_labels(a.labels, a.page) if a.labels else None)
    if a.probe:
        rows = [{'text': r['text'], 'th': r['th'], 'em': round(r['emy'], 3), 'pitch': round(r['pitch'], 3),
                 'score_min': r['score_min'], 'xy': [round(v, 2) for v in UNROT[r['th']](*r['origin'])]} for r in res['texts']]
        bad = [{'why': b['why'], 'n': b['n'], 'th': b['th'], 'xy': [round(b['run'][0]['box'][0], 2), round(b['run'][0]['box'][1], 2)],
                'best': [(c.get('vis') or RS.chars[(c['m'].get(b['th']) or [(0, 0)])[0][1]]) + f"{(c['m'].get(b['th']) or [(0, 0)])[0][0]:.2f}" for c in b['run']],
                'seq': [c['seq'] for c in b['run']]}
               for b in res['bad']]
        json.dump({'texts': rows, 'bad': bad, 'dots': len(res['dots'])}, open(a.probe, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
