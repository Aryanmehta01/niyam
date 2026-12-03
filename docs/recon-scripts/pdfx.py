import sys,time,re
from pypdf import PdfReader
for f in sys.argv[1:]:
    t=time.time(); r=PdfReader(f); pages=[p.extract_text() or '' for p in r.pages]; tx='\n'.join(pages)
    print('==',f,'pages',len(pages),'chars',len(tx),'sec',round(time.time()-t,1),'outline',len(r.outline or []),'meta',dict(r.metadata or {}).get('/Producer'))
    open(f+'.txt','w').write(tx)
    print('empty pages',sum(len(p.strip())<50 for p in pages),'(cid:',tx.count('(cid:'),'replacement chars',tx.count('�'))
    if 'MD' in f:
        print(pages[0][:900]); print('-----mid'); k=len(pages)//2; print(pages[k][:1500])
