#!/usr/bin/env python3
"""Git merge driver for .po and .pot files: joins them entry by entry instead of line by line (docs/areas/merging.md sets it up).
`cargo i18n update` afterwards puts the source lines right."""
import re, sys
def read(p):
    t = open(p, encoding='utf-8').read()
    out, order = {}, []
    for b in re.split(r'\n[ \t]*\n', t.strip('\n')):
        if not b.strip(): continue
        ls = [l for l in b.split('\n') if not l.startswith('#')]
        obsolete = not ls
        if obsolete: ls = [l[3:] if l.startswith('#~ ') else l for l in b.split('\n')]
        body = '\n'.join(ls)
        def field(n):
            m = re.search(r'^' + n + r' ((?:"(?:[^"\\]|\\.)*"\s*)+)', body, re.M)
            return ''.join(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))) if m else None
        i = field('msgid')
        k = (obsolete, field('msgctxt'), i) if i is not None else ('raw', b, None)
        s = re.search(r'^msgstr.*', body, re.M | re.S)
        if k not in out: order.append(k)
        out[k] = (b, s.group(0).strip() if s else '')
    return out, order
o, a, b = sys.argv[1:4]
(O, _), (A, oa), (B, ob) = read(o), read(a), read(b)
empty = lambda s: not re.sub(r'msgstr(\[\d+\])?|""|\s', '', s)
res = {}
for k in oa:
    v = A[k]
    if k in B and B[k][1] != v[1] and (empty(v[1]) or (k in O and O[k][1] == v[1] and not empty(B[k][1]))): v = B[k]
    res[k] = v
order, at = list(oa), None
pos = {k: i for i, k in enumerate(oa)}
ins = {}
for k in ob:
    if k in res: at = k
    elif k not in O or k in A: ins.setdefault(at, []).append(k); res[k] = B[k]
final = list(ins.get(None, []))
for k in order: final.append(k); final += ins.get(k, [])
hdr = [k for k in final if k[-1] == '']
final = hdr + [k for k in final if k[-1] != '']
open(a, 'w', encoding='utf-8').write('\n\n'.join(res[k][0] for k in final) + '\n')
