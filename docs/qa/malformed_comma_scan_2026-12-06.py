# Read-only scan: which 2015+ filings have a table cell whose printed text is a comma-broken amount.
import re, sys, os
from multiprocessing import Pool
CELL = re.compile(rb'<T[DH]\b[^>]*>(.*?)</T[DH]>', re.S | re.I)
TAG = re.compile(rb'<[^>]+>')
BAD = re.compile(r'^\(?-?\d{1,3}(?:,\d+)+(?:\.\d+)?\)?$')
def bad_cells(text):
    out = []
    for c in CELL.findall(text):
        s = TAG.sub(b'', c).decode('utf-8', 'replace').strip().replace('\xa0', '').replace(' ', '')
        if not s or len(s) > 30 or not any(ch.isdigit() for ch in s):
            continue
        if not BAD.match(s):
            continue
        ip = s.lstrip('(-').split('.')[0].rstrip(')')
        groups = ip.split(',')
        if all(len(g) == 3 for g in groups[1:]) and len(groups[0]) <= 3:
            continue  # well-formed
        out.append(s)
    return out
def scan(line):
    rcept, path = line.rstrip('\n').split('\t')
    try:
        data = open(path, 'rb').read()
    except OSError:
        return rcept, 'missing', []
    try:
        data.decode('utf-8')
    except UnicodeDecodeError:
        data = data
    return rcept, 'ok', bad_cells(data)
if __name__ == '__main__':
    sp = os.environ['SP']
    rows = [l for l in open(f'{sp}/xml_2015plus.tsv', encoding='utf-8') if l.strip()]
    with Pool(4) as p, open(f'{sp}/malformed_comma_scan.tsv', 'w', encoding='utf-8') as out:
        for i, (rc, st, cells) in enumerate(p.imap_unordered(scan, rows, chunksize=64)):
            if cells:
                out.write(f'{rc}\t{len(cells)}\t{"|".join(sorted(set(cells))[:5])}\n')
            if i % 5000 == 0:
                print('progress', i, flush=True)
    print('done', flush=True)
