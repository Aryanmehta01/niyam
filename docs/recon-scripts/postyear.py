import sys,urllib.parse
from bs4 import BeautifulSoup
s=BeautifulSoup(open(sys.argv[1],encoding='utf-8',errors='replace').read(),'lxml')
d={i['name']:i.get('value','') for i in s.find('form').find_all('input',type='hidden') if i.get('name')}
d['hdnYear']=sys.argv[2]
if len(sys.argv)>4: d['hdnMonth']=sys.argv[4]
btn=s.find(id='btn'); d[btn.get('name','btn')]=btn.get('value','')
open(sys.argv[3],'w').write(urllib.parse.urlencode(d))
print(btn)
