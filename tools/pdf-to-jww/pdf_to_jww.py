# -*- coding: utf-8 -*-
"""CAD から出したベクタ PDF の1頁を JWW に起こす【候補】。

**ある意匠図の1階平面図(A3・1:200)で、出力が Jw_cad で開け、通り芯の両端の距離を人が Jw_cad で測って
図面の寸法と一致した(2026-12-08)。**文字は輪郭のままだと化けて見えた → `--text`(下)で文字データにする。
書き出しは同じフォルダの jww_write.py(雛形のヘッダを複写する方式)。**スキャン PDF(画像)は対象外**(目で読む)。

■ 何をしているか(ある意匠事務所の1階平面図 PDF で実測 2026-12-08)

  この PDF には**線(ストローク)が1本も無い。**線1本が「線の両側に平行な縁2本 + 両端の小さな端部
  (三角・四角・丸)」の**塗りの閉路**になっている(4.3万パス・閉路 8.0万。うち 6辺の単純な線が 6.1万)。
  そこで閉路ごとに次のどれかにする。

    1. **線の輪郭**(縁2本が平行で間隔が一定 ≤ 0.6mm、両端の端部が太さ以内に収まる)→ 縁の中間 = 元の線に戻す。
       縁が曲線なら中間の曲線を円に当て、当たれば円弧(CDataEnko)、外れれば折れ線
    2. **輪になった線**(同じ形の閉路2つが一定の間隔で重なる。通り芯の丸など)→ 中間の閉じた線・円
    3. **点**(一辺 0.3mm 以下)→ 点(CDataTen)
    4. **それ以外**(アウトラインの文字・記号・塗りの面)→ **輪郭をそのまま線にする**(文字データにはしない)
       → **`--text` を付けると、文字は pdf_glyph_text.py で MS ゴシックの手本と照合して文字データ(CDataMoji)に戻し、
       寸法の●は実点にする【候補】(2026-12-09)。**字は1つの塗りパス単位で扱い、閉路ごとの線の判定に回さない
       (閉路ごとに回すと漢字の中の画を線と誤読し、Jw_cad で字が崩れて見えた 2026-12-08)
    5. **白の塗り**(下の線を隠す縁取り)→ 書かない。件数だけ出す

  **座標は丸めない。**頂点は 1/600 インチ(0.042mm、1:200 で実寸 8.5mm)刻みで、それが図面の精度である。
  JWW の座標は**紙の上の mm・原点は用紙の中心・y 上向き**(雛形の A3 図面で x が ±210 以内)。
  円弧は a0 から**反時計回り**に asweep(ラジアン)(同じ事務所の JWW の扉の弧の端点で確認。反時計のみ一致 178 / 時計のみ 0)。

■ 置き先(雛形のヘッダを書き換えないので、レイヤ名は雛形のまま。対応はここと変換記録に書く)

  レイヤグループ 0(縮尺は雛形のまま。試したのは 1:200 の雛形)
    レイヤ0 線(黒)  1 線(色)  2 文字・記号の輪郭(小さな閉路)/ --text では文字データ  3 面の輪郭(色の塗り・大きな閉路)
    4 実点(--text のときの寸法の●)  5 文字にした字の元の輪郭(確認用。**非表示で書く**)  6 一辺 0.3mm 以下の小さな閉路を点にしたもの
    (レイヤ5 を表示のまま書いた v2 は、Jw_cad で文字が二重に見えた。2026-12-09 から --text のときは非表示で書く。
     重なりを確かめるときは Jw_cad でレイヤ5 を表示に切り替える)
    (v1 は小さな閉路の点をレイヤ4 に置いていた。寸法の実点と見分けるため 6 に移した 2026-12-09)
  線色: 黒の線は太さの階級で 2(細)/ 1 / 5 / 6 / 7(太)。色の線・面は 青→6・水色→1・緑→3・赤橙→8・黄土→4・その他→5
  (**線色で太さを表している。**Jw_cad の印刷線幅の設定によって見た目の太さは変わる)

■ 使い方

    uv run --with pymupdf python3 pdf_to_jww.py <pdf> --page 20 \\
        --template <雛形.jww> --out <出力.jww> [--record <変換記録.json>]

  文字データにする【候補】(手本のキャッシュが無ければ、文字が生きている PDF の glob から作る。numpy・fontTools・Pillow が要る):

    uv run --with pymupdf --with numpy --with fonttools --with pillow python3 pdf_to_jww.py <pdf> --page 20 --template <雛形.jww> --out <出力.jww> --record <変換記録.json> \\
        --text [--refs-from "<PDF の置き場>/**/*.pdf"] [--labels <目視の読み.json>] [--scale 200]

  確かめ(出力 JWW を jwwread で読み直して描き、PDF の同じ頁と重ねる。PIL と numpy が要る):

    uv run --with pymupdf --with pillow --with numpy python3 pdf_to_jww.py <pdf> --page 20 \\
        --check <出力.jww> --check-out <dir> [--grid <紙 mm>]
"""
import argparse
import collections
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jww_write  # noqa: E402

PT = 25.4 / 72.0
WMAX = 0.6          # 線の太さの上限(mm)。試した図面の実在の最大は 0.529(208本)。1.0 だとアウトライン文字(X・1)を
                    # 太さ 0.76〜0.87 の線と誤読した(2026-12-08)
DOT = 0.3           # 一辺がこれ以下の閉路は点
GLYPH = 6.0         # 輪郭に回した閉路のうち、一辺がこれ以下は「文字・記号」、超えるものは「面」
TOL = 0.02          # 曲線を折れ線にするときの許容(紙 mm)
MAXSEG = 400        # これより辺の多い閉路は線の輪郭として調べない(文字列の輪郭など)
RMAX = 500.0        # 円弧にする半径の上限(紙 mm)。超えたら折れ線(1:200 の図面の円は紙で 100mm 未満)

L_LINE, L_COLOR, L_GLYPH, L_AREA, L_DOT, L_SRC, L_SMALL = 0, 1, 2, 3, 4, 5, 6
LAYER_NAMES = {L_LINE: '線(黒)', L_COLOR: '線(色)', L_GLYPH: '文字(文字データ)・読めなかった字と記号の輪郭', L_AREA: '面の輪郭',
               L_DOT: '実点(寸法の●。--text のとき)', L_SRC: '文字にした字の元の輪郭(確認用。消してよい)',
               L_SMALL: '一辺 0.3mm 以下の小さな閉路を点にしたもの(線の角・点線の点など)'}


# ------------------------------------------------------------------ 幾何
def mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def bez(s, t):
    p0, c1, c2, p3 = s[1], s[2], s[3], s[4]
    u = 1 - t
    a, b, c, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
    return (a * p0[0] + b * c1[0] + c * c2[0] + d * p3[0], a * p0[1] + b * c1[1] + c * c2[1] + d * p3[1])


def start(s):
    return s[1]


def end(s):
    return s[-1]


def seglen(s):
    if s[0] == 'l':
        return dist(s[1], s[2])
    return dist(s[1], s[2]) + dist(s[2], s[3]) + dist(s[3], s[4])


def rev(s):
    return ('l', s[2], s[1]) if s[0] == 'l' else ('c', s[4], s[3], s[2], s[1])


def chord_dev(s):
    """曲線の制御点が弦からどれだけ離れているか"""
    p0, p3 = s[1], s[4]
    L = dist(p0, p3)
    if L < 1e-9:
        return max(dist(p0, s[2]), dist(p0, s[3]))
    ux, uy = (p3[0] - p0[0]) / L, (p3[1] - p0[1]) / L
    return max(abs((q[0] - p0[0]) * uy - (q[1] - p0[1]) * ux) for q in (s[2], s[3]))


def circ3(a, b, c):
    ax, ay = a; bx, by = b; cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), dist((ux, uy), a)


def arc_of(s):
    """曲線を円弧に当てる。当たれば (中心, 半径, 始点角, 符号つき開き角)。y 上向きの座標で反時計回りが正"""
    p0, pm, p3 = s[1], bez(s, 0.5), s[4]
    c = circ3(p0, pm, p3)
    if c is None:
        return None
    (cx, cy), r = c
    if r > RMAX:                        # ほぼ直線の曲線を円に当てると半径が数十万 mm になる。円弧にしない
        return None
    tol = max(0.01, 0.002 * r)
    for t in (0.25, 0.75):
        if abs(dist(bez(s, t), (cx, cy)) - r) > tol:
            return None
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a3 = math.atan2(p3[1] - cy, p3[0] - cx)
    am = math.atan2(pm[1] - cy, pm[0] - cx)
    ccw = (a3 - a0) % (2 * math.pi)
    if (am - a0) % (2 * math.pi) <= ccw:
        sweep = ccw
    else:
        sweep = -((a0 - a3) % (2 * math.pi))
    if dist(p0, p3) < 1e-6:           # 1本の曲線で閉じた円(まず無い)
        sweep = 2 * math.pi
    return (cx, cy), r, a0, sweep


def flatten(s):
    dev = chord_dev(s)
    n = max(1, min(16, math.ceil(math.sqrt(dev / TOL)))) if dev > TOL else 1
    pts = [bez(s, i / n) for i in range(n + 1)]
    return [('l', pts[i], pts[i + 1]) for i in range(n)]


# ------------------------------------------------------------------ PDF → 閉路
def subpaths(items, tf):
    """pymupdf の items を閉路の列にする。re / qu はそれだけで1つの閉路"""
    out = []; cur = []
    for it in items:
        k = it[0]
        if k in ('re', 'qu'):
            if cur:
                out.append(cur); cur = []
            if k == 're':
                r = it[1]; q = [r.tl, r.tr, r.br, r.bl]
            else:
                q = it[1]; q = [q.ul, q.ur, q.lr, q.ll]
            q = [tf(p) for p in q]
            out.append([('l', q[i], q[(i + 1) % 4]) for i in range(4)])
            continue
        pts = [tf(p) for p in it[1:]]
        if cur and dist(end(cur[-1]), pts[0]) > 1e-4:
            out.append(cur); cur = []
        cur.append((k, *pts))
    if cur:
        out.append(cur)
    for sp in out:                     # 塗りは暗黙に閉じる
        if dist(end(sp[-1]), start(sp[0])) > 1e-4:
            sp.append(('l', end(sp[-1]), start(sp[0])))
    return out


def match_stroke(sp):
    """線の輪郭(縁 L・端部 C1・縁 R・端部 C2)として読めれば (中心線の区間列, 太さ)。読めなければ None"""
    n = len(sp)
    if n < 4 or n > MAXSEG:
        return None
    lens = [seglen(s) for s in sp]
    best = None
    for c1 in (1, 2):
        for c2 in (1, 2):
            if (n - c1 - c2) % 2 or n - c1 - c2 < 2:
                continue
            k = (n - c1 - c2) // 2
            for o in range(n):
                iL = [(o + i) % n for i in range(k)]
                iC1 = [(o + k + i) % n for i in range(c1)]
                iR = [(o + k + c1 + i) % n for i in range(k)]
                iC2 = [(o + 2 * k + c1 + i) % n for i in range(c2)]
                v = [start(sp[iL[0]])] + [end(sp[i]) for i in iL]
                u = [start(sp[iR[0]])] + [end(sp[i]) for i in iR]
                wd = [dist(v[j], u[k - j]) for j in range(k + 1)]
                w0, w1 = wd[0], wd[k]
                w = min(w0, w1)
                if w < 1e-4 or max(w0, w1) > WMAX or max(w0, w1) > 1.5 * w + 0.01:
                    continue
                if max(wd) > 4 * w + 0.01:                 # 折れ点の留め(マイタ)でも 4倍まで
                    continue
                if not cap_ok([sp[i] for i in iC1], w1) or not cap_ok([sp[i] for i in iC2], w0):
                    continue
                capA = sum(lens[i] for i in iC1); capB = sum(lens[i] for i in iC2)
                okr = True
                for i in range(k):
                    a, b = sp[iL[i]], sp[iR[k - 1 - i]]
                    if a[0] != b[0]:
                        okr = False; break
                    la, lb = lens[iL[i]], lens[iR[k - 1 - i]]
                    if abs(la - lb) > 2 * max(wd[i], wd[i + 1]) + 0.01:
                        okr = False; break
                    # **曲線の縁は間隔が一定であること**(区間の両端と中央)。アウトライン文字の「0」(曲線8本の閉じた楕円)
                    # を、楕円の両端を端部とみなして線と誤読していた(2026-12-08)
                    if a[0] == 'c':
                        wm = dist(bez(a, 0.5), bez(b, 0.5))
                        lo, hi = min(wd[i], wd[i + 1]), max(wd[i], wd[i + 1])
                        if hi > 1.3 * lo + 0.01 or wm > 1.3 * hi + 0.01 or wm < lo / 1.3 - 0.01:
                            okr = False; break
                    # **縁の組はすべて逆平行であること。**短い線で端部の半分を縁と取り違える読みをここで落とす
                    # (以前は両方が太さの2倍より長いときだけ見ていて、太さ 0.042mm の線が 1.7万本出た 2026-12-08)。
                    # 座標は 0.042mm 刻みなので、短い縁ほど向きの誤差を許す
                    if a[0] == 'l' and la > 0.01 and lb > 0.01:
                        ax, ay = a[2][0] - a[1][0], a[2][1] - a[1][1]
                        bx, by = b[2][0] - b[1][0], b[2][1] - b[1][1]
                        err = min(math.atan2(0.06, min(la, lb)) + 0.02, math.pi / 2)
                        if (ax * bx + ay * by) / (la * lb) > -math.cos(err):
                            okr = False; break
                if not okr:
                    continue
                # 端部が最も短い読みを採る。~~縁の間隔が最も広い読み~~ → 撤回(2026-12-08、短い線で縁と端部を
                # 入れ替えた読み(向きが 90° 回る)を採り、太さ 0.341mm の線が 1.8万本出た)
                score = capA + capB
                if best is None or score < best[0]:
                    best = (score, iL, iR, v, u, k, (w0 + w1) / 2)
    if best is None:
        return match_arc_stroke(sp)
    _, iL, iR, v, u, k, w = best
    c = [mid(v[j], u[k - j]) for j in range(k + 1)]
    out = []
    for i in range(k):
        a, b = sp[iL[i]], sp[iR[k - 1 - i]]
        if a[0] == 'l':
            out.append(('l', c[i], c[i + 1]))
        else:
            out.append(('c', c[i], mid(a[2], b[3]), mid(a[3], b[2]), c[i + 1]))
    return out, w


def cap_ok(cap, w):
    """端部か。端部の点(制御点を含む)がすべて、端部の弦の中点から太さ以内にある(三角・四角・丸の端部が通る)"""
    a, b = start(cap[0]), end(cap[-1])
    m = mid(a, b)
    return all(dist(q, m) <= w + 0.01 for s in cap for q in s[1:])


def _chain_pts(segs, m):
    """区間列を弧長で m 等分した点(曲線は細かく刻んでから測る)"""
    pts = []
    for s in segs:
        if s[0] == 'l':
            q = [s[1], s[2]]
        else:
            q = [bez(s, t / 16) for t in range(17)]
        if pts:
            q = q[1:]
        pts += q
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + dist(pts[i - 1], pts[i]))
    L = cum[-1]
    out = []; j = 0
    for i in range(m + 1):
        t = L * i / m
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0 if seg < 1e-12 else (t - cum[j]) / seg
        out.append((pts[j][0] + f * (pts[j + 1][0] - pts[j][0]), pts[j][1] + f * (pts[j + 1][1] - pts[j][1])))
    return out


def fit_circle(pts):
    """最小二乗(Kasa)で円に当てる。返り値 (cx, cy, r, 最大のずれ)"""
    n = len(pts)
    mx = sum(p[0] for p in pts) / n; my = sum(p[1] for p in pts) / n
    suu = suv = svv = suuu = svvv = suvv = svuu = 0.0
    for x, y in pts:
        u, v = x - mx, y - my
        suu += u * u; suv += u * v; svv += v * v
        suuu += u * u * u; svvv += v * v * v; suvv += u * v * v; svuu += v * u * u
    det = suu * svv - suv * suv
    if abs(det) < 1e-18:
        return None
    a = 0.5 * (suuu + suvv); b = 0.5 * (svvv + svuu)
    uc = (a * svv - b * suv) / det; vc = (b * suu - a * suv) / det
    cx, cy = uc + mx, vc + my
    r = math.sqrt(uc * uc + vc * vc + (suu + svv) / n)
    return cx, cy, r, max(abs(dist(p, (cx, cy)) - r) for p in pts)


def match_arc_stroke(sp):
    """縁が曲線で、**内外の縁の分割数が違う**線の輪郭(通り芯の丸は 曲線4本 + 端部 + 曲線8本 + 端部)。
    両縁を弧長の同じ割合で取った点の中点を円に当て、当たれば ('a', 中心x, 中心y, 半径, 始点角, 符号つき開き角)"""
    n = len(sp)
    if n < 6 or n > 60 or sum(1 for s in sp if s[0] == 'c') < 2:
        return None
    best = None
    for c1 in (1, 2):
        for c2 in (1, 2):
            for o in range(n):
                for kL in range(1, n - c1 - c2):
                    kR = n - c1 - c2 - kL
                    if kR < 1 or kR == kL:
                        continue
                    L = [sp[(o + i) % n] for i in range(kL)]
                    C1 = [sp[(o + kL + i) % n] for i in range(c1)]
                    R = [sp[(o + kL + c1 + i) % n] for i in range(kR)]
                    C2 = [sp[(o + kL + c1 + kR + i) % n] for i in range(c2)]
                    if any(s[0] != 'c' for s in L + R):
                        continue
                    w0 = dist(start(L[0]), end(R[-1])); w1 = dist(end(L[-1]), start(R[0]))
                    w = min(w0, w1)
                    if w < 1e-4 or max(w0, w1) > WMAX or max(w0, w1) > 1.5 * w + 0.01:
                        continue
                    if not cap_ok(C1, w1) or not cap_ok(C2, w0):
                        continue
                    m = 32
                    pl = _chain_pts(L, m); pr = _chain_pts(R, m)[::-1]
                    wd = [dist(a, b) for a, b in zip(pl, pr)]
                    if max(wd) > 1.5 * min(wd) + 0.01:
                        continue
                    cen = [mid(a, b) for a, b in zip(pl, pr)]
                    f = fit_circle(cen)
                    if f is None:
                        continue
                    cx, cy, r, dev = f
                    if r > RMAX or dev > max(0.01, 0.003 * r):
                        continue
                    score = sum(seglen(s) for s in C1 + C2)
                    if best is None or score < best[0]:
                        best = (score, cx, cy, r, cen, (w0 + w1) / 2)
    if best is None:
        return None
    _, cx, cy, r, cen, w = best
    ang = [math.atan2(p[1] - cy, p[0] - cx) for p in cen]
    sw = 0.0
    for i in range(1, len(ang)):
        d = ang[i] - ang[i - 1]
        d = (d + math.pi) % (2 * math.pi) - math.pi
        sw += d
    if abs(sw) >= 2 * math.pi - 0.05:
        sw = math.copysign(2 * math.pi, sw)
    return [('a', cx, cy, r, ang[0], sw)], w


def match_ring(A, B):
    """同じ形の閉路2つ(外周と内周)を、間隔が一定の輪とみて中心線にする"""
    m = len(A)
    if m != len(B) or m > MAXSEG:
        return None
    best = None
    for Bv in (B, [rev(s) for s in reversed(B)]):
        for o in range(m):
            Bo = [Bv[(o + i) % m] for i in range(m)]
            if any(Bo[i][0] != A[i][0] for i in range(m)):
                continue
            wd = [dist(start(A[i]), start(Bo[i])) for i in range(m)]
            if max(wd) > WMAX or max(wd) > 1.2 * min(wd) + 0.01 or min(wd) < 1e-4:
                continue
            if best is None or max(wd) < best[0]:
                best = (max(wd), Bo, sum(wd) / m)
    if best is None:
        return None
    _, Bo, w = best
    out = []
    for a, b in zip(A, Bo):
        if a[0] == 'l':
            out.append(('l', mid(a[1], b[1]), mid(a[2], b[2])))
        else:
            out.append(('c', mid(a[1], b[1]), mid(a[2], b[2]), mid(a[3], b[3]), mid(a[4], b[4])))
    return out, w


def bbox(sp):
    xs = [p[0] for s in sp for p in s[1:]]; ys = [p[1] for s in sp for p in s[1:]]
    return min(xs), min(ys), max(xs), max(ys)


# ------------------------------------------------------------------ 区間列 → JWW 要素
def to_entities(segs, layer, color, merge_arcs=True):
    """中心線(または輪郭)の区間列を CDataSen / CDataEnko にする。連続する同じ円の弧は1本にまとめる"""
    ents = []
    run = None                          # まとめ中の弧 [cx, cy, r, a_start, sweep]

    def flush():
        nonlocal run
        if run is None:
            return
        cx, cy, r, a, sw = run
        full = abs(sw) >= 2 * math.pi - 1e-3
        if full:
            a0, s = 0.0, 2 * math.pi
        elif sw > 0:
            a0, s = a, sw
        else:
            a0, s = a + sw, -sw
        a0 = math.atan2(math.sin(a0), math.cos(a0))
        ents.append({'kind': 'CDataEnko', 'layer': layer, 'color': color, 'style': 1,
                     'cx': cx, 'cy': cy, 'rad': r, 'a0': a0, 'asweep': s, 'tilt': 0.0, 'flat': 1.0,
                     'full': 1 if full else 0})
        run = None

    for s in segs:
        if s[0] == 'a':                 # match_arc_stroke の円弧(当て済み)
            flush(); run = [s[1], s[2], s[3], s[4], s[5]]
            continue
        if s[0] == 'c':
            if chord_dev(s) <= 0.005:
                s = ('l', s[1], s[4])
            else:
                a = arc_of(s)
                if a is not None:
                    (cx, cy), r, a0, sw = a
                    if (merge_arcs and run is not None and dist((cx, cy), run[:2]) <= max(0.02, 0.003 * r)
                            and abs(r - run[2]) <= max(0.02, 0.003 * r) and sw * run[4] > 0):
                        run[4] += sw
                    else:
                        flush(); run = [cx, cy, r, a0, sw]
                    continue
                flush()
                for t in flatten(s):
                    ents.append({'kind': 'CDataSen', 'layer': layer, 'color': color, 'style': 1,
                                 'x1': t[1][0], 'y1': t[1][1], 'x2': t[2][0], 'y2': t[2][1]})
                continue
        flush()
        ents.append({'kind': 'CDataSen', 'layer': layer, 'color': color, 'style': 1,
                     'x1': s[1][0], 'y1': s[1][1], 'x2': s[2][0], 'y2': s[2][1]})
    flush()
    return ents


def color_no(rgb):
    """塗りの色 → 線色番号(黒は別扱い)"""
    r, g, b = rgb
    if b > 0.8 and r < 0.2 and g < 0.2:
        return 6, '青'
    if b > 0.8 and r < 0.2 and 0.4 < g < 0.8:
        return 1, '水色'
    if g > 0.6 and r < 0.4 and b < 0.4:
        return 3, '緑'
    if r > 0.8 and g < 0.6 and b < 0.4:
        return 8, '赤橙'
    if r > 0.8 and g > 0.8 and b < 0.8:
        return 4, '黄土'
    return 5, 'その他'


WIDTH_CLASSES = ((0.10, 2), (0.15, 1), (0.25, 5), (0.40, 6), (99, 7))   # 太さ(mm)の上限 → 線色


def width_color(w):
    for lim, c in WIDTH_CLASSES:
        if w <= lim:
            return c
    return 7


def convert(pdf, page_no, text_opts=None):
    """text_opts: None なら従来どおり(文字も閉路ごとに線へ)。dict(refs_from, ref_cache, labels, scale) なら
    文字を手本と照合して文字データに戻す(pdf_glyph_text.py)"""
    import pymupdf
    doc = pymupdf.open(pdf)
    page = doc[page_no - 1]
    W, H = page.rect.width * PT, page.rect.height * PT

    def tf(p):
        return (p.x * PT - W / 2, H / 2 - p.y * PT)

    ents = []
    txt = None
    if text_opts is not None:
        import pdf_glyph_text as G
        RS = G.RefSet(G.load_refs(text_opts.get('ref_cache') or G.CACHE, text_opts.get('refs_from')))

        def linework(c):
            """1字だけの候補が線で描ける図形(通り芯の丸・線の切れ端)か"""
            sps = subpaths(c['items'], tf)
            if len(sps) == 2 and len(sps[0]) == len(sps[1]) and match_ring(sps[0], sps[1]):
                return True
            return all(match_stroke(sp) for sp in sps)
        labels = G.load_labels(text_opts['labels'], page_no) if text_opts.get('labels') else None
        txt = G.page_text(page, RS, linework=linework, labels=labels)
    rec = collections.Counter()
    widths = collections.Counter()
    colors = collections.Counter()
    unmatched = collections.Counter()
    drawings = page.get_drawings()
    skip = txt['skip'] if txt else set()
    for g in drawings:
        if g['seqno'] in skip:
            continue
        fill = g.get('fill')
        if fill is None:
            rec['塗りなしのパス(未対応・書かない)'] += 1
            continue
        fill = tuple(round(x, 3) for x in fill)
        sps = subpaths(g['items'], tf)
        if fill == (1.0, 1.0, 1.0):
            rec['白の塗り(書かない)・閉路'] += len(sps)
            continue
        black = fill == (0.0, 0.0, 0.0)
        cno, cname = (None, '黒') if black else color_no(fill)
        colors[cname] += len(sps)
        used = [False] * len(sps)
        res = [None] * len(sps)
        for i, sp in enumerate(sps):
            # **線として読めるかを先に試す。**点線の短い線分(0.3mm 未満)を点にしないため。
            # 長さがほぼ 0 の線(端部だけの閉路 = 実点)と、線として読めない小さな閉路だけを点にする
            m = match_stroke(sp)
            if m and (m[0][0][0] == 'a' or sum(seglen(s) for s in m[0]) >= 0.05):
                res[i] = ('stroke', m); used[i] = True
                continue
            x0, y0, x1, y1 = bbox(sp)
            if max(x1 - x0, y1 - y0) <= DOT:
                res[i] = ('dot', ((x0 + x1) / 2, (y0 + y1) / 2)); used[i] = True
        # 輪(外周と内周)。残った閉路の中で組を探す
        rest = [i for i in range(len(sps)) if not used[i]]
        for a in range(len(rest)):
            i = rest[a]
            if used[i]:
                continue
            bi = bbox(sps[i])
            for b in range(a + 1, len(rest)):
                j = rest[b]
                if used[j] or len(sps[j]) != len(sps[i]):
                    continue
                bj = bbox(sps[j])
                if max(abs(bi[t] - bj[t]) for t in range(4)) > 2 * WMAX:
                    continue
                m = match_ring(sps[i], sps[j])
                if m:
                    res[i] = ('ring', m); res[j] = ('pair', None); used[i] = used[j] = True
                    break
        for i, sp in enumerate(sps):
            r = res[i]
            if r is None:
                x0, y0, x1, y1 = bbox(sp)
                big = max(x1 - x0, y1 - y0) > GLYPH
                layer = L_AREA if (big or not black) else L_GLYPH
                col = cno if cno else (7 if big else 2)
                ents += to_entities(sp, layer, col, merge_arcs=False)
                key = '面の輪郭' if layer == L_AREA else '文字・記号の輪郭'
                rec[f'閉路→{key}'] += 1
                sig = ''.join(s[0] for s in sp)
                unmatched[(key, sig if len(sig) <= 12 else f'{len(sig)}辺')] += 1
            elif r[0] == 'dot':
                # 寸法の●(実点)と見分けられるよう、レイヤ6 に分ける(2026-12-09)
                ents.append({'kind': 'CDataTen', 'layer': L_SMALL, 'color': cno or 2, 'style': 1,
                             'x1': r[1][0], 'y1': r[1][1], 'kariten': 0})
                rec['閉路→点'] += 1
            elif r[0] in ('stroke', 'ring'):
                segs, w = r[1]
                col = width_color(w) if black else cno
                widths[round(w, 3)] += 1
                ents += to_entities(segs, L_LINE if black else L_COLOR, col)
                rec['閉路→線(輪郭の中間)' if r[0] == 'stroke' else '閉路2つ→輪の線'] += 1
    text_rec = None
    if txt:
        def col_of(fill):
            fill = tuple(round(x, 3) for x in fill)
            return 2 if fill == (0.0, 0.0, 0.0) else color_no(fill)[0]
        for r in txt['texts']:
            ents.append(G.moji_entity(r, RS, L_GLYPH, col_of(r['fill'])))
            for g in r['glyphs']:
                ents += G.contour_lines(g['c']['cs'], L_SRC, 3)
        for b in txt['bad']:                       # 読めなかった行は字の輪郭のまま(閉路ごとに線へ戻さない)
            for c in b['run']:
                ents += G.contour_lines(c['cs'], L_GLYPH, col_of(c['fill']))
        for m in txt['dots']:
            ents.append({'kind': 'CDataTen', 'layer': L_DOT, 'color': col_of(m['fill']), 'style': 1,
                         'x1': m['x'], 'y1': m['y'], 'kariten': 0})
        ious = sorted(r['iou'] for r in txt['texts'])
        text_rec = {'文字にした行': len(txt['texts']), '文字にした字': sum(len(r['glyphs']) for r in txt['texts']),
                    'うち目視で読んだ字': sum(r['vis'] for r in txt['texts']),
                    '読めず輪郭のまま(行)': len(txt['bad']), '読めず輪郭のまま(字)': sum(len(b['run']) for b in txt['bad']),
                    '読めなかった理由': txt['why'], '目視で記号・線とした': len(txt['syms']),
                    '実点(寸法の●)': len(txt['dots']),
                    '描き戻しの一致(IoU) 最小・中央': [round(ious[0], 3), round(ious[len(ious) // 2], 3)] if ious else None,
                    '寸法の数字と実点の間の距離': G.dim_check(txt['texts'], txt['dots'], text_opts.get('scale', 200.0)),
                    '手本': f'{len(RS.chars)} 字(埋め込み MS ゴシック)'}
    # 長さ 0 の線は書かない(輪郭の重複点などから 114本出た 2026-12-08)。件数は記録に出す
    n0 = len(ents)
    ents = [e for e in ents if e['kind'] != 'CDataSen' or math.hypot(e['x2'] - e['x1'], e['y2'] - e['y1']) >= 1e-6]
    if n0 != len(ents):
        rec['長さ0の線(書かない)'] = n0 - len(ents)
    kinds = collections.Counter(e['kind'] for e in ents)
    layers = collections.Counter(LAYER_NAMES[e['layer']] for e in ents)
    return ents, {
        'pdf': os.path.basename(pdf), 'page': page_no, 'paper_mm': [round(W, 2), round(H, 2)],
        'paths': len(drawings), '閉路の行き先': dict(rec), '要素': dict(kinds), 'レイヤ別要素': dict(layers),
        '線の太さ(mm)上位': [[k, v] for k, v in widths.most_common(15)],
        '色別の閉路': dict(colors),
        '輪郭に回した閉路の形 上位': [[f'{k[0]}:{k[1]}', v] for k, v in unmatched.most_common(20)],
        'レイヤ': {str(k): v for k, v in LAYER_NAMES.items()},
        '線色(黒の線・太さの上限mm→線色)': [[lim, c] for lim, c in WIDTH_CLASSES],
        **({'文字': text_rec} if text_rec else {}),
    }


# ------------------------------------------------------------------ 確かめ(独立した読み手 jwwread で読み直して重ねる)
def check(pdf, page_no, jww_path, out_dir, grid_mm=None, dpi=200):
    import time
    import numpy as np
    import pymupdf
    from PIL import Image, ImageDraw
    t0 = time.time()
    sys.path.insert(0, os.environ.get('JWW_READER') or os.path.join(HERE, '..', 'jww-reader'))
    import jwwread
    J = jwwread.read(jww_path)
    E = J['entities']
    print(f'[check] jwwread {len(E):,} 要素 {time.time() - t0:.1f}s', file=sys.stderr)
    doc = pymupdf.open(pdf); page = doc[page_no - 1]
    pix = page.get_pixmap(dpi=dpi)
    src = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
    W, H = page.rect.width * PT, page.rect.height * PT
    k = dpi / 25.4

    def px(x, y):
        return ((x + W / 2) * k, (H / 2 - y) * k)

    img = Image.new('L', (pix.width, pix.height), 255)
    d = ImageDraw.Draw(img)
    for e in E:
        if e['kind'] == 'CDataSen':
            d.line([px(e['x1'], e['y1']), px(e['x2'], e['y2'])], fill=0, width=1)
        elif e['kind'] == 'CDataEnko':
            cx, cy = px(e['cx'], e['cy']); r = e['rad'] * k
            # 円弧は自前で折れ線にして描く(PIL の arc は巨大な半径で止まる)。反時計回り・y 上向き
            a0 = 0.0 if e['full'] else e['a0']; sw = 2 * math.pi if e['full'] else e['asweep']
            n = max(4, min(2000, int(abs(sw) * r / 2) + 1))
            pts = [px(e['cx'] + e['rad'] * math.cos(a0 + sw * i / n), e['cy'] + e['rad'] * math.sin(a0 + sw * i / n))
                   for i in range(n + 1)]
            d.line(pts, fill=0, width=1)
        elif e['kind'] == 'CDataTen':
            d.point(px(e['x1'], e['y1']), fill=0)
    print(f'[check] 描画 {time.time() - t0:.1f}s', file=sys.stderr)
    ink_src = src.min(axis=2) < 200                 # 色の線も拾う(最も暗い成分で判定)
    ink_jww = np.asarray(img) == 0

    def grow(m, n):
        out = m.copy()
        for dy in range(-n, n + 1):
            for dx in range(-n, n + 1):
                out |= np.roll(np.roll(m, dy, 0), dx, 1)
        return out

    dark = src.min(axis=2) < 160            # 塗りの面の淡い色(段差スラブの黄土 = 最暗成分 180)を除いたインク
    miss = ink_src & ~grow(ink_jww, 2)      # PDF にあって JWW に無い
    extra = ink_jww & ~grow(ink_src, 2)     # JWW にあって PDF に無い
    n_src, n_jww, n_miss, n_extra = (int(m.sum()) for m in (ink_src, ink_jww, miss, extra))
    os.makedirs(out_dir, exist_ok=True)
    # 重ね図: PDF のインク=灰、JWW=青、PDF にだけある=赤、JWW にだけある=緑
    ov = np.full(src.shape, 255, np.uint8)
    ov[ink_src] = (190, 190, 190)
    ov[ink_jww] = (30, 80, 220)
    ov[grow(miss, 1)] = (230, 0, 0)
    ov[grow(extra, 1)] = (0, 170, 0)
    Image.fromarray(ov).save(os.path.join(out_dir, '重ね合わせ.png'))
    img.save(os.path.join(out_dir, 'JWWを読み直して描いたもの.png'))
    print(f'[check] 比較 {time.time() - t0:.1f}s', file=sys.stderr)
    res = {'jww': os.path.basename(jww_path), 'jwwread_declared': J['declared'], 'jwwread_entities': len(E),
           'trailing_bytes': J['trailing_bytes'], 'scale': J['scale'][0], 'dpi': dpi,
           'PDFのインク画素': n_src, 'JWWのインク画素': n_jww,
           'PDFにあってJWWに無い画素': n_miss, 'PDFにあってJWWに無い率': round(n_miss / max(1, n_src), 4),
           'JWWにあってPDFに無い画素': n_extra, 'JWWにあってPDFに無い率': round(n_extra / max(1, n_jww), 4),
           'PDFにあってJWWに無い率(淡い塗りの面を除く)': round(int((miss & dark).sum()) / max(1, int(dark.sum())), 4),
           '許容': f'2画素 = {2 / k:.3f}mm(紙)'}
    if grid_mm:
        res['通り芯の検算'] = grid_check(E, grid_mm)
    return res


def grid_check(E, expect_mm):
    """通り芯の丸(全円)の最上段の両端の中心間を測る。期待値は紙の mm(実寸 ÷ 縮尺)"""
    circ = [e for e in E if e['kind'] == 'CDataEnko' and e['full'] and 1.5 <= e['rad'] <= 5]
    if not circ:
        return {'判定': '【要精査】通り芯の丸が全円として出ていない'}
    rows = collections.defaultdict(list)
    for e in circ:
        rows[(round(e['rad'], 1), round(e['cy']))].append(e)
    rows = sorted(rows.items(), key=lambda kv: (-len(kv[1]), -kv[0][1]))
    out = []
    for (r, y), es in rows[:4]:
        xs = sorted(e['cx'] for e in es)
        out.append({'半径mm': r, 'y': y, '個数': len(es), '両端の中心間mm': round(xs[-1] - xs[0], 3),
                    '期待との差mm': round(xs[-1] - xs[0] - expect_mm, 3)})
    return {'期待mm': expect_mm, '段': out}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pdf')
    ap.add_argument('--page', type=int, required=True, help='1始まり')
    ap.add_argument('--template', help='雛形の JWW(縮尺・用紙が合うもの。末尾6バイト)')
    ap.add_argument('--out', help='出力 JWW')
    ap.add_argument('--record', help='変換記録 JSON')
    ap.add_argument('--check', help='出力済み JWW を読み直して PDF と重ねる')
    ap.add_argument('--check-out', help='重ね図の出力先')
    ap.add_argument('--grid', type=float, help='通り芯の丸の両端の中心間の期待値(紙 mm)')
    ap.add_argument('--text', action='store_true', help='文字を MS ゴシックの手本と照合して文字データに戻す【候補】(pdf_glyph_text.py)')
    ap.add_argument('--refs-from', help='手本を作る PDF の glob(手本のキャッシュが無いとき)')
    ap.add_argument('--ref-cache', help='手本のキャッシュ(既定 ~/.cache/pdf-to-jww/msgothic_refs.json)')
    ap.add_argument('--labels', help='目視の読み(JSON)。pdf_glyph_text.load_labels の形')
    ap.add_argument('--scale', type=float, default=200.0, help='縮尺の分母(寸法の検算に使う)')
    a = ap.parse_args()
    if a.check:
        res = check(a.pdf, a.page, a.check, a.check_out or os.path.dirname(a.check), a.grid)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        if a.record:
            json.dump(res, open(a.record, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        return
    topts = {'refs_from': a.refs_from, 'ref_cache': a.ref_cache, 'labels': a.labels, 'scale': a.scale} if a.text else None
    ents, rec = convert(a.pdf, a.page, topts)
    # 書く順: 点 → 面の輪郭 → 文字 → 線(Jw_cad に重なり順の意味はほぼ無いが、線を後ろに置く)
    order = {L_DOT: 0, L_SMALL: 1, L_AREA: 2, L_SRC: 3, L_GLYPH: 4, L_COLOR: 5, L_LINE: 6}
    ents.sort(key=lambda e: order[e['layer']])
    # 確認用の元の輪郭(レイヤ5)は非表示で書く。表示のままだと文字データと二重に見える(利用者の指摘 2026-12-09)
    hide = {(0, L_SRC): 0} if a.text else None
    n = jww_write.write(a.out, a.template, ents, layer_state=hide)
    rec['出力'] = {'jww': os.path.basename(a.out), 'bytes': n, '雛形': os.path.basename(a.template),
                 '非表示にしたレイヤ': [f'グループ{g}-レイヤ{l}' for g, l in (hide or {})]}
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    if a.record:
        json.dump(rec, open(a.record, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
