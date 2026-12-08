"""PDF에서 장 제목의 실제 쪽을 찾아 HWPX 목차 숫자를 맞춘다. 바뀐 게 없으면 exit 0, 바꿨으면 exit 3."""
import re, sys, zipfile
import pymupdf
sys.path.insert(0, '.')
import content as C
src, pdf, dst = sys.argv[1:4]
d = pymupdf.open(pdf)
real = {t: next(i + 1 for i in range(2, len(d)) if any(l.strip() == t for l in d[i].get_text().splitlines())) for t in C.TOC}
z = zipfile.ZipFile(src); x = z.read('Contents/section0.xml').decode('utf-8')
changed = 0
for t, page in real.items():
    pat = re.compile(r'(' + re.escape(t) + r'(?:(?!</hp:t>).)*?<hp:tab[^>]*/>)(\d+)', re.S)
    m = pat.search(x); assert m, t
    if m.group(2) != str(page):
        x = x[:m.start(2)] + str(page) + x[m.end(2):]; changed += 1
with zipfile.ZipFile(dst, 'w') as out:
    for i in z.infolist():
        dd = x.encode('utf-8') if i.filename == 'Contents/section0.xml' else z.read(i.filename)
        out.writestr(zipfile.ZipInfo(i.filename, date_time=i.date_time), dd, compress_type=i.compress_type)
print('pages', len(d), real, 'changed', changed)
sys.exit(3 if changed else 0)
