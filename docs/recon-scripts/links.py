import sys,re,collections
from bs4 import BeautifulSoup
s=BeautifulSoup(open(sys.argv[1],encoding='utf-8',errors='replace').read(),'lxml')
m=s.find(id='annual') or s.find(attrs={'role':'main'}) or s
print('title',s.title.get_text(strip=True),'| main id',m.get('id'))
pat=collections.Counter(); ex={}
for a in m.find_all('a',href=True):
    k=re.sub(r'\d+','N',re.sub(r'[0-9A-F]{16,}','HEX',a['href']))[:90]; pat[k]+=1; ex.setdefault(k,(a['href'][:140],a.get_text(' ',strip=True)[:70]))
for k,c in pat.most_common(25): print(c,k,ex[k])
print('hidden',[(i.get('name'),len(i.get('value',''))) for i in s.find_all('input',type='hidden')])
print('selects',[(x.get('name'),[o.get_text(strip=True) for o in x.find_all('option')][:15]) for x in s.find_all('select')])
