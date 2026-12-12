# -*- coding: utf-8 -*-
"""JWW を書き出す【候補】— テンプレート差し替え方式。

**Jw_cad で開けたのは、PDF から起こした図面1枚(2026-12-08〜09、Windows の Jw_cad で人が確認)まで。**
下の「読んで書き戻すと1バイトも違わない」検査は、Jw_cad が読めることの保証にならない
(書き手と読み手が同じ理解を共有しているだけ)。最終の確かめは、人が Windows の Jw_cad で開くこと。

■ 方式(../jww-reader/README.md「書き出しについて」の方針どおり)
  既存の JWW(雛形)の**ヘッダをバイト列のまま複写**し、エンティティリストだけを差し替える。
  ヘッダの意味は読まない(縮尺・用紙・レイヤ名は雛形のまま)。**レイヤの状態(表示・非表示)だけは
  write(..., layer_state=) で書き換えられる**(固定長の欄を上書きするだけ。2026-12-09)。
  **メモ・縮尺・レイヤ名・グループ名は write(..., header_opts=) で書き換えられる【候補】**(set_header。2026-12-12。
  jwwread で読み戻して確かめた。Jw_cad で開けるかは未確認)。末尾(ブロック定義の空カウント
  + 埋め込み画像数)も雛形のまま複写する。**雛形はブロック定義・画像を持たないもの**(末尾6バイト)に限る。

■ エンティティリスト(MFC CArchive の直列化。jwwread.py と同じ理解)
  要素数: 0xFFFF 未満は WORD、以上は WORD 0xFFFF + DWORD(CArchive::WriteCount)
  クラス: 初出は WORD 0xFFFF + スキーマ番号 WORD + 名前長 WORD + 名前。既出は WORD (0x8000|番号)、
          番号が 0x7FFF 以上なら WORD 0x7FFF + DWORD (0x80000000|番号)(CArchive::WriteClass)
  番号表: 1 から始まり、クラスの初出とオブジェクト1個ごとに1つ進む
  **スキーマ番号は雛形にあるクラスのものしか知らない。**雛形に無いクラスは書かない(KeyError で止める)

■ 確かめ方(既存の JWW を損失なく読み、書き戻して1バイトも違わないこと)

    python3 jww_write.py --roundtrip <a.jww> [<b.jww> ...]

  2026-12-08 に実案件の JWW 331本すべてで一致を確認した(要素数 0xFFFF 超 11本・クラス番号
  0x7FFF 超 13本・Unicode 文字列 20本・Ver230 7本を含む。寸法図形・ソリッド・ブロック参照も通る。図面は社内限りのため同梱しない)。

■ 使い方(ライブラリ)

    import jww_write
    jww_write.write('<out.jww>', '<雛形.jww>', entities)

  entities は jwwread.read() の 'entities' と同じ形の辞書の列(kind / layer / glayer / color / style / …)。
  省略した共通欄は group=0, style=1, color=2, width=0, layer=0, glayer=0, flg=0。
"""
import struct
import sys

CLASSES = ('CDataSen', 'CDataEnko', 'CDataMoji', 'CDataSolid', 'CDataTen',
           'CDataSunpou', 'CDataBlock', 'CDataList')


# ------------------------------------------------------------------ 読み(損失なし)
class _Rd:
    def __init__(s, b, p=0):
        s.b = b; s.p = p

    def _u(s, fmt, n):
        v = struct.unpack_from(fmt, s.b, s.p)[0]; s.p += n; return v

    def dw(s): return s._u('<I', 4)
    def w(s):  return s._u('<H', 2)
    def by(s): return s._u('<B', 1)
    def d(s):  return s._u('<d', 8)

    def st(s):
        """MFC CString。返り値は (文字列, 'a'|'u', 元のバイト列|None)。

        **ANSI は元のバイト列も返す。**cp932 は往復で元に戻らない字がある(IBM 拡張 0xFA41 は読んで書くと
        NEC 選定 IBM 拡張 0xEEF0 になる。2026-12-08、実案件の構造図で実測)"""
        n = s.by(); enc = 'a'
        if n == 0xFF:
            n = s.w()
            if n == 0xFFFE:
                enc = 'u'
                n = s.by()
                if n == 0xFF:
                    n = s.w()
                    if n == 0xFFFF:
                        n = s.dw()
                v = s.b[s.p:s.p + n * 2]; s.p += n * 2
                return v.decode('utf-16-le', 'surrogatepass'), enc, None
            if n == 0xFFFF:
                n = s.dw()
        v = bytes(s.b[s.p:s.p + n]); s.p += n
        return v.decode('cp932', 'surrogateescape'), enc, v


def _head(r, hdr15):
    h = {'group': r.dw(), 'style': r.by(), 'color': r.w(), 'width': r.w(),
         'layer': r.w(), 'glayer': r.w()}
    h['flg'] = r.w() if hdr15 else 0
    return h


def _rd_sen(r, hdr15):
    e = _head(r, hdr15); e['kind'] = 'CDataSen'
    e.update(zip(('x1', 'y1', 'x2', 'y2'), (r.d(), r.d(), r.d(), r.d())))
    return e


def _rd_moji(r, hdr15):
    e = _head(r, hdr15); e['kind'] = 'CDataMoji'
    e.update(zip(('x1', 'y1', 'x2', 'y2'), (r.d(), r.d(), r.d(), r.d())))
    e['shu'] = r.dw(); e['sx'] = r.d(); e['sy'] = r.d(); e['pitch'] = r.d(); e['angle'] = r.d()
    e['font'], e['font_enc'], e['font_raw'] = r.st()
    e['text'], e['text_enc'], e['text_raw'] = r.st()
    return e


def _rd_ten(r, hdr15):
    e = _head(r, hdr15); e['kind'] = 'CDataTen'
    e['x1'] = r.d(); e['y1'] = r.d(); e['kariten'] = r.dw()
    if e['style'] == 100:
        e['code'] = r.dw(); e['angle'] = r.d(); e['scale'] = r.d()
    return e


def _rd_body(r, cls, e, hdr15, ver):
    if cls == 'CDataSen':
        e.update(zip(('x1', 'y1', 'x2', 'y2'), (r.d(), r.d(), r.d(), r.d())))
    elif cls == 'CDataEnko':
        e.update(zip(('cx', 'cy', 'rad', 'a0', 'asweep', 'tilt', 'flat'),
                     (r.d(), r.d(), r.d(), r.d(), r.d(), r.d(), r.d())))
        e['full'] = r.dw()
    elif cls == 'CDataMoji':
        e.update(zip(('x1', 'y1', 'x2', 'y2'), (r.d(), r.d(), r.d(), r.d())))
        e['shu'] = r.dw(); e['sx'] = r.d(); e['sy'] = r.d(); e['pitch'] = r.d(); e['angle'] = r.d()
        e['font'], e['font_enc'], e['font_raw'] = r.st()
        e['text'], e['text_enc'], e['text_raw'] = r.st()
    elif cls == 'CDataSolid':
        e['v'] = [r.d() for _ in range(8)]
        if e['color'] == 10:
            e['rgb'] = r.dw()
    elif cls == 'CDataTen':
        e['x1'] = r.d(); e['y1'] = r.d(); e['kariten'] = r.dw()
        if e['style'] == 100:
            e['code'] = r.dw(); e['angle'] = r.d(); e['scale'] = r.d()
    elif cls == 'CDataSunpou':
        e['sen'] = _rd_sen(r, hdr15); e['moji'] = _rd_moji(r, hdr15)
        if ver >= 420:
            e['sxf'] = r.w()
            e['senho'] = [_rd_sen(r, hdr15), _rd_sen(r, hdr15)]
            e['ten'] = [_rd_ten(r, hdr15), _rd_ten(r, hdr15)]
            e['tenho'] = [_rd_ten(r, hdr15), _rd_ten(r, hdr15)]
    elif cls == 'CDataBlock':
        e.update(zip(('x1', 'y1', 'sx', 'sy', 'angle'), (r.d(), r.d(), r.d(), r.d(), r.d())))
        e['list_no'] = r.dw()
    else:
        raise NotImplementedError(f'未対応クラス: {cls}')


def _find_list(b):
    """エンティティリスト先頭の最初のクラス登録の位置(jwwread._find_entity_list と同じ条件)。
    ヘッダは歩かず先頭から走査する。**誤検出は parse() の末尾検算(読み切った残りが雛形の想定どおり)で落ちる**"""
    i = 0
    while True:
        j = b.find(b'CData', i)
        if j < 0:
            raise ValueError('エンティティリストの先頭が見つかりません')
        k = j - 6
        if k >= 0:
            tag, _schema, nl = struct.unpack_from('<HHH', b, k)
            if tag == 0xFFFF and 8 <= nl <= 16 and b[j:j + nl].decode('ascii', 'replace') in CLASSES:
                return k
        i = j + 1


def parse(path_or_bytes):
    """JWW を損失なく読む。返り値: header(bytes)・entities・trailing(bytes)・schemas・version"""
    b = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else open(path_or_bytes, 'rb').read()
    assert b[:8] == b'JwwData.', 'JWW ではありません'
    ver = struct.unpack_from('<I', b, 8)[0]
    hdr15 = ver >= 351
    k = _find_list(b)
    if struct.unpack_from('<H', b, k - 6)[0] == 0xFFFF:
        head = k - 6; n = struct.unpack_from('<I', b, k - 4)[0]
    else:
        head = k - 2; n = struct.unpack_from('<H', b, k - 2)[0]
    r = _Rd(b, k)
    cmap = {}; idx = 0; ents = []; schemas = {}
    for _ in range(n):
        t = r.w()
        if t == 0x7FFF:
            dw = r.dw()
            if dw == 0xFFFFFFFF:
                sc = r.w(); nl = r.w(); nm = r.b[r.p:r.p + nl].decode(); r.p += nl
                idx += 1; cmap[idx] = nm; cls = nm; schemas.setdefault(nm, sc)
            else:
                cls = cmap[dw & 0x7FFFFFFF]
        elif t == 0xFFFF:
            sc = r.w(); nl = r.w(); nm = r.b[r.p:r.p + nl].decode(); r.p += nl
            idx += 1; cmap[idx] = nm; cls = nm; schemas.setdefault(nm, sc)
        else:
            cls = cmap[t & 0x7FFF]
        e = _head(r, hdr15); e['kind'] = cls
        _rd_body(r, cls, e, hdr15, ver)
        ents.append(e)
        idx += 1
    return {'version': ver, 'header': bytes(b[:head]), 'entities': ents,
            'trailing': bytes(b[r.p:]), 'schemas': schemas}


# ------------------------------------------------------------------ 書き
def _wlen(out, n):
    if n < 0xFF:
        out += struct.pack('<B', n)
    elif n < 0xFFFE:
        out += struct.pack('<BH', 0xFF, n)
    else:
        out += struct.pack('<BHI', 0xFF, 0xFFFF, n)


def _wstr(out, s, enc=None, raw=None):
    """enc 省略時は cp932 で書けるなら ANSI、書けなければ Unicode(MFC の Unicode マーカー付き)。
    raw(読んだときの元のバイト列)があり、文字が変わっていなければ raw をそのまま書く"""
    if raw is not None and enc == 'a' and raw.decode('cp932', 'surrogateescape') == s:
        _wlen(out, len(raw)); out += raw
        return
    if enc is None:
        try:
            s.encode('cp932'); enc = 'a'
        except UnicodeEncodeError:
            enc = 'u'
    if enc == 'u':
        out += b'\xff\xfe\xff'
        v = s.encode('utf-16-le', 'surrogatepass')
        _wlen(out, len(v) // 2); out += v
    else:
        v = s.encode('cp932', 'surrogateescape')
        _wlen(out, len(v)); out += v


def _whead(out, e, hdr15):
    out += struct.pack('<IBHHHH', e.get('group', 0), e.get('style', 1), e.get('color', 2),
                       e.get('width', 0), e.get('layer', 0), e.get('glayer', 0))
    if hdr15:
        out += struct.pack('<H', e.get('flg', 0))


def _wd(out, *v):
    out += struct.pack('<%dd' % len(v), *v)


def _wsen(out, e, hdr15):
    _whead(out, e, hdr15); _wd(out, e['x1'], e['y1'], e['x2'], e['y2'])


def _wmoji_body(out, e):
    _wd(out, e['x1'], e['y1'], e['x2'], e['y2'])
    out += struct.pack('<I', e.get('shu', 0))
    _wd(out, e['sx'], e['sy'], e.get('pitch', 0.0), e.get('angle', 0.0))
    _wstr(out, e.get('font', 'ＭＳ ゴシック'), e.get('font_enc'), e.get('font_raw'))
    _wstr(out, e['text'], e.get('text_enc'), e.get('text_raw'))


def _wten_body(out, e):
    _wd(out, e['x1'], e['y1']); out += struct.pack('<I', e.get('kariten', 0))
    if e.get('style', 1) == 100:
        out += struct.pack('<I', e['code']); _wd(out, e['angle'], e['scale'])


def _wbody(out, e, hdr15, ver):
    cls = e['kind']
    if cls == 'CDataSen':
        _wd(out, e['x1'], e['y1'], e['x2'], e['y2'])
    elif cls == 'CDataEnko':
        _wd(out, e['cx'], e['cy'], e['rad'], e.get('a0', 0.0), e['asweep'], e.get('tilt', 0.0), e.get('flat', 1.0))
        out += struct.pack('<I', e.get('full', 0))
    elif cls == 'CDataMoji':
        _wmoji_body(out, e)
    elif cls == 'CDataSolid':
        v = e['v'] if 'v' in e else [e[k] for k in ('x1', 'y1', 'x2', 'y2', 'x3', 'y3', 'x4', 'y4')]
        _wd(out, *v)
        if e.get('color') == 10:
            out += struct.pack('<I', e['rgb'])
    elif cls == 'CDataTen':
        _wten_body(out, e)
    elif cls == 'CDataSunpou':
        _wsen(out, e['sen'], hdr15)
        _whead(out, e['moji'], hdr15); _wmoji_body(out, e['moji'])
        if ver >= 420:
            out += struct.pack('<H', e.get('sxf', 0))
            for s in e['senho']:
                _wsen(out, s, hdr15)
            for t in list(e['ten']) + list(e['tenho']):
                _whead(out, t, hdr15); _wten_body(out, t)
    elif cls == 'CDataBlock':
        _wd(out, e['x1'], e['y1'], e['sx'], e['sy'], e['angle'])
        out += struct.pack('<I', e['list_no'])
    else:
        raise NotImplementedError(f'未対応クラス: {cls}')


def build(header, entities, trailing, schemas, version):
    """ヘッダ(bytes)+ 要素列 + 末尾(bytes)を JWW のバイト列にする"""
    hdr15 = version >= 351
    out = bytearray(header)
    n = len(entities)
    if n < 0xFFFF and hdr15:          # Ver3.51 未満(実測 Ver230)は件数によらず常にエスケープする(jwwread と同じ)
        out += struct.pack('<H', n)
    else:
        out += struct.pack('<HI', 0xFFFF, n)
    cmap = {}; count = 1
    for e in entities:
        cls = e['kind']
        ci = cmap.get(cls)
        if ci:
            if ci < 0x7FFF:
                out += struct.pack('<H', 0x8000 | ci)
            else:
                out += struct.pack('<HI', 0x7FFF, 0x80000000 | ci)
        else:
            if cls not in schemas:
                raise KeyError(f'{cls} のスキーマ番号が雛形に無い(雛形に無いクラスは書かない)')
            nm = cls.encode('ascii')
            out += struct.pack('<HHH', 0xFFFF, schemas[cls], len(nm)) + nm
            cmap[cls] = count; count += 1
        count += 1                      # オブジェクトも番号を1つ消費する
        _whead(out, e, hdr15)
        _wbody(out, e, hdr15, version)
    out += trailing
    return bytes(out)


def _lay_offsets(header):
    """ヘッダ中の (グループ, レイヤ) の状態欄の位置。レイアウトは jwwread.read() と同じ理解
    ('JwwData.' / 版 / メモ / 図面サイズ / 書込みグループ の後に、グループごと 状態・書込みレイヤ・縮尺・保護、
    続けてレイヤごと 状態・保護)。この範囲は Ver3.51 未満でも同じ"""
    r = _Rd(header, 8)
    r.dw(); r.st(); r.dw(); r.dw()
    base = r.p
    return {(g, l): base + g * 148 + 20 + l * 8 for g in range(16) for l in range(16)}, base


def set_layer_state(header, states):
    """ヘッダのレイヤの状態だけを書き換えた bytes を返す(固定長の DWORD なので長さは変わらない)。
    states は {(グループ, レイヤ): 状態}。状態は 0 非表示 / 1 表示のみ / 2 編集可能(jwwread と同じ)。
    **書込みレイヤ(状態3)は書き換えない**(書込みレイヤを非表示にした図面は Jw_cad の扱いが読めないため)"""
    off, base = _lay_offsets(header)
    b = bytearray(header)
    for (g, l), v in states.items():
        if v not in (0, 1, 2):
            raise ValueError(f'状態は 0/1/2 のみ: {v}')
        o = off[(g, l)]
        cur = struct.unpack_from('<I', b, o)[0]
        wl = struct.unpack_from('<I', b, base + g * 148 + 4)[0]
        if cur == 3 or wl == l:
            raise ValueError(f'書込みレイヤ (グループ{g}, レイヤ{l}) は書き換えない')
        struct.pack_into('<I', b, o, v)
    return bytes(b)


def _walk_names(header):
    """ヘッダ中のレイヤ名(16×16)・グループ名(16)の範囲と中身。レイアウトは jwwread.read() と同じ理解
    (縮尺の欄の後に DWORD 14・5・2、double 3、DWORD 2、double 5 を挟んで、レイヤ名 256 → グループ名 16 の CString)。
    **Ver3.51 以上だけ**(それ未満はヘッダ後半のレイアウトが違い、jwwread もレイヤ名を読まない)"""
    r = _Rd(header, 8)
    ver = r.dw()
    if ver < 351:
        raise ValueError(f'Ver{ver} はレイヤ名の位置が違うので書き換えない')
    r.st(); r.dw(); r.dw()
    r.p += 16 * 148
    r.p += 14 * 4 + 5 * 4 + 4 + 4 + 8 * 3 + 4 + 4 + 8 * 5
    start = r.p
    lay = [r.st() for _ in range(256)]
    glay = [r.st() for _ in range(16)]
    return start, r.p, lay, glay


def set_header(header, memo=None, layer_names=None, group_names=None, scale=None):
    """ヘッダのメモ・縮尺・レイヤ名・グループ名を書き換えた bytes を返す【候補】(2026-12-12)。
    memo: 文字列 / scale: 分母(全グループ同じ)か {グループ: 分母} / layer_names: {(グループ, レイヤ): 名前} /
    group_names: {グループ: 名前}。渡さなかったものは雛形のまま(元のバイト列で書き戻す)。
    **メモとレイヤ名は可変長の CString なので、後ろのバイトがずれる。**MFC の直列化は絶対位置を持たないので
    ずれてよい(状態欄の位置は _lay_offsets がメモを読んで求め直す)。確かめは jwwread で読み戻すことと、Jw_cad で開くこと"""
    b = bytes(header)
    if memo is not None:
        r = _Rd(b, 12); r.st()
        out = bytearray(); _wstr(out, memo)
        b = b[:12] + bytes(out) + b[r.p:]
    if scale is not None:
        _, base = _lay_offsets(b)
        bb = bytearray(b)
        for g in range(16):
            v = scale.get(g) if isinstance(scale, dict) else scale
            if v:
                struct.pack_into('<d', bb, base + g * 148 + 8, float(v))
        b = bytes(bb)
    if layer_names or group_names:
        s, e, lay, glay = _walk_names(b)
        out = bytearray()
        for i, (v, enc, raw) in enumerate(lay):
            nm = (layer_names or {}).get((i // 16, i % 16))
            _wstr(out, nm) if nm is not None else _wstr(out, v, enc, raw)
        for g, (v, enc, raw) in enumerate(glay):
            nm = (group_names or {}).get(g)
            _wstr(out, nm) if nm is not None else _wstr(out, v, enc, raw)
        b = b[:s] + bytes(out) + b[e:]
    return b


def write(out_path, template_path, entities, layer_state=None, header_opts=None):
    """雛形のヘッダ・末尾で entities を書き出す。返り値は書いたバイト数。
    layer_state を渡すと、ヘッダのレイヤの状態だけ書き換える(set_layer_state)。
    header_opts(dict)を渡すと set_header(memo / scale / layer_names / group_names)も当てる。それ以外のヘッダは雛形のまま"""
    t = parse(template_path)
    if len(t['trailing']) != 6:
        raise ValueError(f"雛形の末尾が {len(t['trailing'])} バイト(ブロック定義か画像を持つ)。末尾6バイトの雛形を使う")
    header = set_header(t['header'], **header_opts) if header_opts else t['header']
    header = set_layer_state(header, layer_state) if layer_state else header
    data = build(header, entities, t['trailing'], t['schemas'], t['version'])
    with open(out_path, 'wb') as f:
        f.write(data)
    return len(data)


def _roundtrip(paths):
    ok = True
    for p in paths:
        b = open(p, 'rb').read()
        t = parse(b)
        nb = build(t['header'], t['entities'], t['trailing'], t['schemas'], t['version'])
        if nb == b:
            print(f"【OK】一致 {len(b):,} バイト / 要素 {len(t['entities']):,} / 末尾 {len(t['trailing'])} : {p}")
        else:
            ok = False
            i = next((i for i in range(min(len(b), len(nb))) if b[i] != nb[i]), min(len(b), len(nb)))
            print(f"【NG】不一致 元 {len(b):,} / 書き戻し {len(nb):,} バイト、最初の差 offset {i:,} : {p}")
    return ok


if __name__ == '__main__':
    if len(sys.argv) >= 3 and sys.argv[1] == '--roundtrip':
        sys.exit(0 if _roundtrip(sys.argv[2:]) else 1)
    print(__doc__)
