# -*- coding: utf-8 -*-
"""PDF → JWW 振り分けアプリ【候補】(2026-12-12) — 判断のつかない要素を、人が区分ごとにレイヤへ振り分ける

    python3 pdf2jww_app.py <作業フォルダ>                 # ブラウザが開く
    python3 pdf2jww_app.py <作業フォルダ> --port 8766 --no-open
    python3 pdf2jww_app.py <作業フォルダ> --pdf <pdf> --page 20 --template <雛形.jww> \\
        --profile pdf2jww_app/layers_generic.json [--text --refs-from "<文字が生きている PDF の glob>"]   # 初回
  (pymupdf が要る。文字データにするなら fontTools・Pillow・numpy も:
   uv run --with pymupdf --with fonttools --with pillow --with numpy python3 pdf2jww_app.py …)

  作業フォルダは pdf2jww_layers.py init で作る(設定.json)。画面からの操作はすべて 振り分け.json に1操作ずつ残り、
  JWW は「中間 + 対応表 + 振り分け」から毎回作り直す(pdf2jww_layers.py export と同じ関数)。

■ 画面
  左: 区分の一覧(未分類の多い順)。押すと図面で光り、その区分がまとめて選ばれる
  中: 図面(PDF を薄く下敷き)。クリック = 1要素 / ダブルクリック = つながったまとまり / ドラッグ = 矩形で選ぶ
      Shift = 足す / Alt(Option) = 外す / ホイール = 拡大縮小 / 右ドラッグ・Space+ドラッグ = 移動
  右: 置き先(対応表のレイヤ)。キー1つで選んだものをそのレイヤへ。Backspace = 未分類に戻す
  下: 未分類の残り / 元に戻す・やり直し(Ctrl+Z / Ctrl+Shift+Z)/ JWW に書き出す

■ 安全
  127.0.0.1 にだけ bind し、API は起動時の乱数トークンを要求する(図面は他人の著作物や秘密の資料のことがある)。
"""
import argparse
import datetime
import getpass
import gzip
import io
import json
import math
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pdf2jww_layers as M  # noqa: E402

STATIC = os.path.join(HERE, 'pdf2jww_app')
TOKEN = secrets.token_urlsafe(16)
LOCK = threading.Lock()
S = {}          # work, cfg, P, A, ops(d), who


def r3(v):
    return round(v, 3)


def geometry(A):
    """画面に送る要素の形。0 線 [x1,y1,x2,y2] / 1 円弧 [cx,cy,r,a0,sweep] / 2 点 [x,y] / 3 文字 [x1,y1,角度,sx,sy,字送り,文字列,幅]"""
    out = []
    for j in range(A.n):
        e = A.e(j); k = e['kind']
        if k == 'CDataSen':
            out.append([0, r3(e['x1']), r3(e['y1']), r3(e['x2']), r3(e['y2'])])
        elif k == 'CDataEnko':
            sw = 2 * math.pi if e.get('full') else e['asweep']
            out.append([1, r3(e['cx']), r3(e['cy']), r3(e['rad']), round(0.0 if e.get('full') else e['a0'], 5), round(sw, 5)])
        elif k == 'CDataTen':
            out.append([2, r3(e['x1']), r3(e['y1'])])
        else:
            out.append([3, r3(e['x1']), r3(e['y1']), round(e.get('angle', 0.0), 3), r3(e['sx']), r3(e['sy']),
                        r3(e.get('pitch', 0.0)), e['text'], r3(M.text_width(e))])
    return out


def state_payload():
    A = S['A']; P = S['P']
    cur, src, _ = A.state(S['ops']['ops'])
    idx = P['_index']
    code = {None: 0, '機械': 1, '人': 2, 'かけら': 3}
    return {'t': [idx[c] if c else -1 for c in cur], 's': [code[s] for s in src],
            'nops': len(S['ops']['ops']), 'nredo': len(S['ops']['redo']),
            'last': S['ops']['ops'][-1].get('label') if S['ops']['ops'] else None}


def init_payload():
    A = S['A']; P = S['P']
    rules = list(M.RULES)
    return {
        'pdf': A.cache['pdf'], 'page': A.cache['page'], 'paper': [A.W, A.H], 'who': S['who'],
        'profile': {'name': P['名前'], 'state': P.get('状態'), 'roles': P['機械の置き先'],
                    'targets': [{k: t[k] for k in ('key', 'g', 'l', 'name', 'group')} for t in P['_targets']]},
        'cats': A.cats, 'cat': [A.cat_id[c] for c in A.cat], 'comp': A.comp,
        'rule': [rules.index(a) if a else -1 for a in A.auto], 'rules': rules,
        'geo': geometry(A), 'summary': {k: v for k, v in A.summary(()).items() if not k.startswith('区分')},
        'state': state_payload(),
    }


def underlay_png(dpi=150):
    import pymupdf
    doc = pymupdf.open(S['cfg']['pdf'])
    page = doc[S['cfg']['page'] - 1]
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return pix.tobytes('png')


def do_op(body):
    A = S['A']; P = S['P']
    to = body.get('to') or ''
    if to and to not in P['_index']:
        raise ValueError(f'対応表に無い置き先: {to}')
    sel = body.get('sel') or {}
    if 'idx' in sel:                         # 個別の選択は番号ではなく形の座標で残す
        sel = {'pick': [A.pick_of(int(j)) for j in sel['idx'] if 0 <= int(j) < A.n]}
    elif 'rect' in sel:
        sel = {'rect': [round(float(v), 3) for v in sel['rect']], **({'cat': sel['cat']} if sel.get('cat') else {})}
    elif 'cat' in sel:
        sel = {'cat': sel['cat']}
    else:
        raise ValueError('選び方が無い(idx / rect / cat)')
    if body.get('only_unassigned') and to:      # 未分類に戻すときは絞らない(絞ると何も戻らない)
        sel['only_unassigned'] = True
    op = {'sel': sel, 'to': to, 'by': S['who'], 'at': datetime.datetime.now().isoformat(timespec='seconds'),
          'label': body.get('label') or ''}
    S['ops']['ops'].append(op)
    S['ops']['redo'] = []
    M.save_ops(S['work'], S['ops'])


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        elif isinstance(body, str):
            body = body.encode('utf-8')
        gz = 'gzip' in (self.headers.get('Accept-Encoding') or '') and len(body) > 2048 and not ctype.startswith('image/')
        if gz:
            body = gzip.compress(body, 5)
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        if gz:
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return self.headers.get('X-Token') == TOKEN or q.get('t', [''])[0] == TOKEN

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path in ('/', '/index.html', '/app.js', '/style.css'):
            name = 'index.html' if path in ('/', '/index.html') else path[1:]
            ctype = {'html': 'text/html', 'js': 'text/javascript', 'css': 'text/css'}[name.rsplit('.', 1)[1]] + '; charset=utf-8'
            with open(os.path.join(STATIC, name), encoding='utf-8') as f:
                return self._send(200, f.read(), ctype)
        if not self._auth():
            return self._send(403, {'error': 'トークンが違う(起動時に表示された URL から開く)'})
        try:
            if path == '/api/init':
                with LOCK:
                    return self._send(200, init_payload())
            if path == '/api/underlay':
                return self._send(200, underlay_png(), 'image/png')
        except Exception as ex:          # 画面に理由を出す
            return self._send(500, {'error': f'{type(ex).__name__}: {ex}'})
        return self._send(404, {'error': 'not found'})

    def do_POST(self):
        if not self._auth():
            return self._send(403, {'error': 'トークンが違う'})
        path = urllib.parse.urlparse(self.path).path
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'{}')
        try:
            with LOCK:
                if path == '/api/op':
                    do_op(body)
                    return self._send(200, state_payload())
                if path == '/api/undo':
                    if S['ops']['ops']:
                        S['ops']['redo'].append(S['ops']['ops'].pop())
                        M.save_ops(S['work'], S['ops'])
                    return self._send(200, state_payload())
                if path == '/api/redo':
                    if S['ops']['redo']:
                        S['ops']['ops'].append(S['ops']['redo'].pop())
                        M.save_ops(S['work'], S['ops'])
                    return self._send(200, state_payload())
                if path == '/api/export':
                    out = os.path.join(S['work'], os.path.splitext(S['A'].cache['pdf'])[0] + f"_p{S['A'].cache['page']}_振り分け.jww")
                    rec = S['A'].export(S['ops']['ops'], S['cfg'], out, who=S['who'])
                    return self._send(200, {'path': out, **{k: rec[k] for k in ('出力', 'バイト', '未分類', '出どころ', '置き先別')}})
        except Exception as ex:
            return self._send(500, {'error': f'{type(ex).__name__}: {ex}'})
        return self._send(404, {'error': 'not found'})


def main():
    try:                    # Windows のコンソール(cp932)で「〜」などを出すと落ちるので置き換えて出す
        sys.stdout.reconfigure(errors='replace'); sys.stderr.reconfigure(errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('work', help='作業フォルダ(pdf2jww_layers.py init で作ったもの)')
    ap.add_argument('--port', type=int, default=8766)
    ap.add_argument('--no-open', action='store_true')
    ap.add_argument('--who', default=None, help='操作した人の名前(既定はログイン名)')
    g = ap.add_argument_group('作業フォルダが無いときに作る(pdf2jww_layers.py init と同じ)')
    g.add_argument('--pdf'); g.add_argument('--page', type=int); g.add_argument('--template'); g.add_argument('--profile')
    g.add_argument('--text', action='store_true', help='文字を文字データに戻す【候補】(MS ゴシックの手本が要る)')
    g.add_argument('--labels'); g.add_argument('--refs-from'); g.add_argument('--ref-cache'); g.add_argument('--scale', type=float)
    a = ap.parse_args()
    S['work'] = os.path.abspath(a.work)
    if not os.path.exists(os.path.join(S['work'], '設定.json')):
        if not (a.pdf and a.page and a.template and a.profile):
            raise SystemExit('設定.json が無い。初回は --pdf --page --template --profile を付けて起動する')
        M.init_work(S['work'], a.pdf, a.page, a.template, a.profile, a.text, a.labels, a.refs_from, a.ref_cache, a.scale)
    elif a.pdf:
        print('[注意] 設定.json があるので --pdf などは使わない(作り直すなら 設定.json を消す)', flush=True)
    S['cfg'] = M.load_cfg(S['work'])
    S['P'] = M.load_profile(S['cfg']['profile'])
    S['who'] = a.who or getpass.getuser()
    print('[起動] 中間表を読む(無ければ PDF から変換する。数十秒かかる)', flush=True)
    cache = M.load_cache(S['work'], S['cfg'], log=lambda s: print(s, flush=True))
    S['A'] = M.Analysis(cache, S['P'])
    S['ops'] = M.load_ops(S['work'])
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), H)
    url = f'http://127.0.0.1:{a.port}/?t={TOKEN}'
    print(f'[起動] {url}\n        止めるときは Ctrl+C', flush=True)
    if not a.no_open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
