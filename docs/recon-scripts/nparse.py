import sys,re,json,collections
from bs4 import BeautifulSoup
s=BeautifulSoup(open(sys.argv[1],encoding='utf-8',errors='replace').read(),'lxml')
rows=[];date=None
for t in s.find_all('table',class_='tablebg'):
  for tr in t.find_all('tr'):
    th=tr.find('td',class_='tableheader')
    if th: date=th.get_text(strip=True); continue
    a=tr.find('a',href=re.compile(r'[Ii]d=\d+'))
    if not a: continue
    p=tr.find('a',href=re.compile(r'\.pdf',re.I)); sp=tr.find('span',id=re.compile('^SPDF'))
    rows.append(dict(id=re.search(r'[Ii]d=(\d+)',a['href']).group(1),href=a['href'],title=a.get_text(strip=True),date=date,pdf=p['href'] if p else None,size=sp.get_text(strip=True) if sp else None))
json.dump(rows,open(sys.argv[2],'w'),indent=1)
kb=sum(int(re.sub(r'\D','',r['size'])) for r in rows if r['size'] and 'kb' in r['size'].lower())
print(len(rows),'unique',len({r['id'] for r in rows}),'pdf kb',kb,'months',sorted(collections.Counter(r['date'][:3] for r in rows if r['date']).items(),key=lambda x:-x[1]))
if rows: print(rows[0]['date'],rows[0]['title'][:80],'...',rows[-1]['date'],rows[-1]['title'][:80])
