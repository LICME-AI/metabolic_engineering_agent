"""Full, version-specific field coverage using the original knowledge page definitions."""
from collections import Counter, OrderedDict
from pathlib import Path
from contextlib import closing
import sqlite3,json,time

from app.kb.labels import COVERAGE_GROUPS,coverage_of,OPERATION_LABELS
from app.library.projection import digest
from .audited_catalog import attach, encode, fresh, require


def collect(directory,catalog,stamp,check):
    path=directory/'statistics.sqlite'
    handles=OrderedDict()
    counts=Counter(); records=Counter(); keys=[x[0] for x in COVERAGE_GROUPS]
    with closing(fresh(directory,path.name,stamp)) as db:
        attach(db,old=catalog['database'])
        db.execute('create table coverage(row_number integer primary key,'+','.join('f_'+k+' int' for k in keys)+')')
        sql='insert into coverage values('+','.join('?' for _ in range(1+len(keys)))+')'
        done=0;started=time.monotonic()
        for row in db.execute('select rowid as rn,shard,off,size,original_sha,rid from old.records not indexed order by rowid'):
            name=row['shard']
            if name not in handles:
                p=(Path(catalog['input_project'])/name).resolve()
                require(p.is_relative_to(Path(catalog['input_project']).resolve()),'Unexpected source')
                handles[name]=p.open('rb')
                if len(handles)>8:handles.popitem(last=False)[1].close()
            handles.move_to_end(name)
            file=handles[name];file.seek(row['off']);doc=json.loads(file.read(row['size']))['original']
            require(doc['id']==row['rid'] and digest(doc)==row['original_sha'],'Raw record changed')
            fields=doc.get('fields') or {}
            coverage=coverage_of(fields)
            db.execute(sql,(row['rn'], *(int(coverage[k]) for k in keys)))
            ops=[x['operation'] for x in fields.get('genetic_modifications') or [] if isinstance(x,dict) and
                 isinstance(x.get('operation'),str) and x['operation'].strip()]
            counts.update(ops);records.update(set(ops))
            done+=1
            if done%4000==0:db.commit();check()
            if done%50000==0:print('coverage',done,'elapsed',int(time.monotonic()-started),flush=True)
        for file in handles.values():file.close()
        require(done==816767,'Missing coverage')
        ops=[dict(name=v,label=OPERATION_LABELS.get(v,v),records=n,modifications=counts[v]) for v,n in records.most_common(40)]
        db.execute('insert into meta values(?,?)',('operations',encode(ops)))
        db.commit()
        return dict(records=done,dimensions=keys,distinct_operations=len(records))


def consolidate(directory,stamp):
    """Pre-compute bounded panels to avoid any production-time full scan."""
    with closing(sqlite3.connect(directory/'library.sqlite',uri=True)) as db:
        db.execute('pragma temp_store=memory');db.execute('pragma cache_size=-262144')
        for path in [directory/'library.sqlite',directory/'statistics.sqlite']:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as src:
                require(dict(src.execute('select * from meta'))['audit_sha256']==stamp,'Version mismatch')
        db.execute('attach database ? as statsrc',((directory/'statistics.sqlite').as_uri()+'?mode=ro&immutable=1',))
        cols=[dict(key=k,label=label) for k,label,_ in COVERAGE_GROUPS]
        measures=','.join('sum(c.f_'+v['key']+')' for v in cols)
        def field_summary(where):
            n,*values=db.execute('select count(*),'+measures+' from records r join statsrc.coverage c on r.rowid=c.row_number '+where).fetchone()
            return [dict(group=z['key'],label=z['label'],known=v,total=n) for z,v in zip(cols,values)]
        full=field_summary('')
        featured=field_summary('where r.featured=1')
        require(full[0]['total']==816767 and featured[0]['total']==66,'Coverage size')
        db.execute("insert into meta select key,value from statsrc.meta where key='operations'")
        for name,result in [('field_coverage',full),('field_coverage_featured',featured)]:
            db.execute('insert into meta values(?,?)',(name,encode(result)))
        for group,expr in [('host','r.host_key'),('product','r.product_key'),('paper','r.paper')]:
            sql=('select '+expr+',count(*) n,min(r.paper),min(coalesce(r.species_name,r.host)),min(r.product),'+measures+
                 ' from records r not indexed cross join statsrc.coverage c on c.row_number=r.rowid where '+expr+' is not null group by 1 order by n desc,1 limit 50')
            rows=[]
            for k,n,p,host,product,*stats in db.execute(sql):
                label=(db.execute('select title from papers where id=?',(p,)).fetchone()[0] if group=='paper'
                       else host if group=='host' else product)
                rows.append(dict(key=k,label=label or '未记录',records=n,cells=[dict(known=v,total=n) for v in stats]))
            db.execute('insert into meta values(?,?)',('heat_'+group,encode(dict(group=group,columns=cols,rows=rows,limited_to=50,
                   caveat='展示记录数较多的 50 组。按原始提取字段是否有值计数。'))))
        db.commit()
        return full
