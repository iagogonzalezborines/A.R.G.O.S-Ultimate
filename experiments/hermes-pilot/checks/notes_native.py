"""Bounded document metadata in the existing Hermes SessionDB, never another database."""
import hashlib,json,re,secrets,sys,unicodedata
from hermes_state import SessionDB

PREFIX='argos.notes.document.'
def revision(doc):return hashlib.sha256(json.dumps(doc,sort_keys=True).encode()).hexdigest()
def text(value,limit):
 if not isinstance(value,str) or not 0<len(value.strip())<=limit:raise ValueError('Invalid note text')
 if re.search(r'(?i)(?:nvapi-|sk-|ghp_)[\w-]{20,}|-----BEGIN .*PRIVATE KEY',value):raise ValueError('Credentials do not belong in notes')
 return value.strip()
def request(db,args):
 action=args.get('action');allowed={'learn':{'title','text','project','request_id'},'recall':{'title','project'},'list':set(),'read':{'id'},'start':{'title','project','request_id'},'append':{'id','text','request_id'},'correct':{'id','entry_id','text','expected_revision','request_id'}}
 if action not in allowed or set(args)-allowed[action]-{'action'}:raise ValueError('Unsupported note operation')
 if action=='list':return {'documents':[{'id':d['id'],'title':d['title'],'project':d.get('project'),'entries':len(d['entries'])} for _,v in db.list_meta_prefix(PREFIX) for d in [json.loads(v)]][:100]}
 key=args.get('id') or db.get_meta('argos.notes.active')
 learning=action=='learn'
 if learning or action=='recall':
  title=text(args.get('title'),100)
  name=' '.join(unicodedata.normalize('NFKC',title).casefold().split())
  scope=args.get('project')
  if scope is not None and not re.fullmatch(r'p_[A-Za-z0-9_-]{1,80}',str(scope)):raise ValueError('Use a native project ID')
  key=hashlib.sha256(json.dumps(['lesson',scope,name],ensure_ascii=False).encode()).hexdigest()[:24]
  action='append' if learning else 'read'
 if action=='start':
  rid=text(args.get('request_id'),128);key=hashlib.sha256(rid.encode()).hexdigest()[:24]
  old=db.get_meta(PREFIX+key)
  if old:doc=json.loads(old)
  else:
   if len(db.list_meta_prefix(PREFIX))>=100:raise ValueError('Notebook limit reached')
   doc={'id':key,'title':text(args.get('title','Notas'),100),'project':args.get('project'),'entries':[]}
   db.set_meta(PREFIX+key,json.dumps(doc))
  db.set_meta('argos.notes.active',key)
 else:
  if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{24}',key):raise ValueError('Start or select a notebook first')
  raw=db.get_meta(PREFIX+key)
  if raw is None and learning:
   if len(db.list_meta_prefix(PREFIX))>=100:raise ValueError('Notebook limit reached')
   doc={'id':key,'title':title,'project':scope,'entries':[],'kind':'lesson'}
  elif raw is None:raise ValueError('Notebook not found')
  else:doc=json.loads(raw)
  if args['action'] in {'learn','recall'} and doc.get('kind')!='lesson':raise ValueError('Lesson identity unavailable')
  if action!='read':
   rid=text(args.get('request_id'),128)
   if any(rid in e['requests'] for e in doc['entries']):return {'id':key,'revision':revision(doc),'added':False}
   value=text(args.get('text'),2000)
   if action=='append':
    if len(doc['entries'])>=128:raise ValueError('Notebook entry limit reached')
    doc['entries'].append({'id':secrets.token_hex(8),'text':value,'requests':[rid]})
   else:
    if args.get('expected_revision')!=revision(doc):raise ValueError('Note changed; read it before correcting')
    entries=[e for e in doc['entries'] if e['id']==args.get('entry_id')]
    if len(entries)!=1:raise ValueError('Entry not found')
    entries[0]['text']=value;entries[0]['requests'].append(rid)
   encoded=json.dumps(doc,ensure_ascii=False)
   if len(encoded.encode())>65536:raise ValueError('Notebook size limit reached')
   db.set_meta(PREFIX+key,encoded)
 public={'id':key,'title':doc['title'],'project':doc.get('project'),'revision':revision(doc),'entry_count':len(doc['entries'])}
 if action=='read':public.update(entries=[{'id':e['id'],'text':e['text']} for e in doc['entries']],document='# '+doc['title']+'\n\n'+'\n'.join(str(i+1)+'. '+e['text'] for i,e in enumerate(doc['entries'])))
 return {**public,'added':action=='append','last_entry':doc['entries'][-1]['text'] if action=='append' else None}
if __name__=='__main__':
 db=SessionDB()
 try:print(json.dumps({'ok':True,'result':request(db,json.load(sys.stdin))},ensure_ascii=False))
 except (ValueError,KeyError) as e:print(json.dumps({'ok':False,'error':str(e)}))
 finally:db.close()
