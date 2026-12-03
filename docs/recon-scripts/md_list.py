import sys,re
from bs4 import BeautifulSoup
h=open(sys.argv[1],encoding='utf-8',errors='replace').read()
s=BeautifulSoup(h,'lxml')
print('forms',[ (f.get('id'),f.get('action')) for f in s.find_all('form')])
print('hidden',[(i.get('name'),len(i.get('value',''))) for i in s.find_all('input',type='hidden')])
print('selects',[(x.get('name'),len(x.find_all('option'))) for x in s.find_all('select')])
links=s.find_all('a',href=re.compile(r'BS_ViewMasDirections\.aspx\?id=',re.I))
print('detail links',len(links), 'unique', len({a['href'] for a in links}))
for a in links[:5]: print(a['href'],'|',a.get_text(strip=True)[:100])
pdfs=s.find_all('a',href=re.compile(r'\.pdf',re.I)); print('pdf links',len(pdfs)); print([a['href'] for a in pdfs[:3]])
