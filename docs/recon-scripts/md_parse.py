import sys,re,json,collections
from bs4 import BeautifulSoup
h=open(sys.argv[1],encoding='utf-8',errors='replace').read()
s=BeautifulSoup(h,'lxml')
t=s.find('table',class_='tablebg')
cat=date=None;rows=[]
for tr in t.find_all('tr'):
    th=tr.find('td',class_='tableheader')
    if th:
        x=th.get_text(strip=True)
        if re.match(r'^[A-Z][a-z]{2} \d{2}, \d{4}$',x): date=x
        else: cat=x
        continue
    a=tr.find('a',href=re.compile('id='))
    if not a: continue
    p=tr.find('a',href=re.compile(r'\.pdf',re.I))
    rows.append(dict(id=re.search(r'id=(\d+)',a['href']).group(1),title=a.get_text(strip=True),cat=cat,date=date,pdf=p['href'] if p else None,size=p.get_text(' ',strip=True) if p else None))
json.dump(rows,open(sys.argv[2],'w'),indent=1)
print(len(rows))
print(collections.Counter(r['cat'] for r in rows))
print(sorted(collections.Counter(r['date'][-4:] for r in rows).items()))
print(rows[0])
print('withdrawn-ish',sum('ithdrawn' in r['title'] for r in rows))

