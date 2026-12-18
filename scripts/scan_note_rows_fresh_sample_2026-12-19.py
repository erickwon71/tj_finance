import sys,os,re,random;sys.path.insert(0,".")
from loguru import logger; logger.remove()
from sqlalchemy import text
from collector.db import engine
from fin2.verification import machine_pass_scope as mps
from fin2.extract.report_lines import extract_report_lines
i,n,src,out=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]
rc=[l.strip().split(",")[0] for l in open(src) if l.strip()][i::n]
random.seed(i)
with engine.connect() as c, open(out,"w") as f:
    for r in rc:
        try:
            p=mps._source_path(c,r)
            row=c.execute(text("select corp_code,fiscal_year,fiscal_period from filings where rcept_no=:r"),{"r":r}).first()
            lines=extract_report_lines(p,rcept_no=r,corp_code=row[0],report_fiscal_year=row[1],report_fiscal_period=row[2],include_notes=True)
            nn=[l for l in lines if l.statement=="note"]
            if not nn: f.write(f"{r},0,0,0,0,0\n"); f.flush(); continue
            raw=open(p,'rb').read()
            try: s=raw.decode('utf-8')
            except: s=raw.decode('cp949',errors='ignore')
            plain=re.sub(r'<[^>]+>',' ',s)
            cand=[l for l in nn if l.value_won not in (None,0)]
            smp=random.sample(cand,min(15,len(cand)))
            ok=0
            for l in smp:
                v=abs(l.value_won); fnd=False
                for div in (1,10,1000,1000000):
                    if v%div==0 and f"{v//div:,}" in plain: fnd=True;break
                ok+=fnd
            tc=len({l.table_seq for l in nn if l.basis=='consolidated'}); ts=len({l.table_seq for l in nn if l.basis=='separate'})
            f.write(f"{r},{len(nn)},{tc},{ts},{len(smp)},{ok}\n")
        except Exception as e:
            f.write(f"{r},-1,0,0,0,0\n")
        f.flush()
