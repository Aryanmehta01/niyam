import sys,re,collections
from bs4 import BeautifulSoup
s=BeautifulSoup(open(sys.argv[1],encoding='utf-8',errors='replace').read(),'lxml')
print('TITLE',s.title.get_text(strip=True)[:150])
for sel in ['#annual','#example-min','table.tablebg','td.tablecontent2','td.tablecontent1','td.tableheader','div#doublescroll','.page_title','#pnlDetails','#divContent']:
    e=s.select(sel); print(sel,len(e),[len(x.get_text()) for x in e][:6])
tb=s.find('table',class_='tablebg')
if tb:
    c=tb
    print('tags in tablebg',collections.Counter(t.name for t in c.find_all(True)).most_common(25))
    print('classes',collections.Counter(' '.join(t.get('class',[])) for t in c.find_all(True) if t.get('class')).most_common(20))
    print('ids',[t.get('id') for t in c.find_all(id=True)][:30])
    print('p align/style',collections.Counter((t.get('align'),(t.get('style') or '')[:40]) for t in c.find_all('p')).most_common(10))
    print('footnote anchors',len(c.find_all('a',href=re.compile('^#'))), [ (a.get('href'),a.get('name'),a.get_text()) for a in c.find_all('a',href=re.compile('^#'))[:4]])
    print('sup',len(c.find_all('sup')),'nested tables',len(c.find_all('table')),'imgs',len(c.find_all('img')))
    print('links pdf',[a['href'] for a in c.find_all('a',href=re.compile(r'rbidocs.*\.(pdf|PDF|xls|XLS|doc)'))][:6])
    for h in c.find_all(re.compile('^h[1-6]$'))[:12]: print(' ',h.name,h.get('class'),h.get_text(' ',strip=True)[:90])
