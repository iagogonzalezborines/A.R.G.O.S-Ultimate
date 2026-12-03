"""Actual Hermes metadata persistence, corrections and duplicate-delivery checks."""
import json,tempfile
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'source'))
from hermes_state import SessionDB
from notes_native import request

def main():
 checks=[]
 def check(name,condition):checks.append({'name':name,'ok':bool(condition)});assert condition,name
 with tempfile.TemporaryDirectory(prefix='argos-notes-native-') as directory:
  file=Path(directory)/'state.db';db=SessionDB(db_path=file);db.set_meta('unrelated.preference','untouched')
  doc=request(db,{'action':'start','title':'Acceptance','request_id':'begin'})
  again=request(db,{'action':'start','title':'Acceptance','request_id':'begin'});check('start retry selects the same native document',doc['id']==again['id'])
  request(db,{'action':'append','id':doc['id'],'text':'First observation.','request_id':'entry1'})
  request(db,{'action':'append','id':doc['id'],'text':'First observation.','request_id':'entry1'})
  value=request(db,{'action':'read','id':doc['id']});check('append retry cannot duplicate entries',value['entry_count']==1)
  request(db,{'action':'correct','id':doc['id'],'entry_id':value['entries'][0]['id'],'expected_revision':value['revision'],'text':'Corrected observation.','request_id':'correction1'})
  rejected=False
  try:request(db,{'action':'correct','id':doc['id'],'entry_id':value['entries'][0]['id'],'expected_revision':value['revision'],'text':'Stale replacement.','request_id':'stale'})
  except ValueError:rejected=True
  check('stale correction cannot overwrite newer notes',rejected);db.close();db=SessionDB(db_path=file)
  value=request(db,{'action':'read'});check('restart preserves selected document and correction','Corrected observation.' in value['document'] and value['id']==doc['id'])
  learn={'action':'learn','title':'Soporte de mesa','text':'El usuario midió 18 mm de ancho.','request_id':'camera-lesson'}
  learned=request(db,learn);request(db,learn)
  request(db,{**learn,'project':'p_fixture','text':'En este proyecto mide 26 mm.'})
  check('teaching leaves current notebook selected',request(db,{'action':'read'})['id']==doc['id'])
  db.close();db=SessionDB(db_path=file)
  recovered=request(db,{'action':'recall','title':' SOPORTE  DE MESA '})
  check('named lesson survives restart and redelivery',recovered['id']==learned['id'] and recovered['entry_count']==1 and '18 mm' in recovered['document'])
  scoped=request(db,{'action':'recall','title':'Soporte de mesa','project':'p_fixture'})
  check('project-specific and personal lessons remain distinct',scoped['id']!=learned['id'] and '26 mm' in scoped['document'])
  check('existing metadata remains unchanged',db.get_meta('unrelated.preference')=='untouched')
  for args in [{'action':'read','id':'../../credentials'},{'action':'set_meta','key':'anything','value':'bad'},{'action':'append','text':'nvapi-'+'A'*30,'request_id':'secret'}]:
   try:request(db,args)
   except ValueError:check('invalid fields/path/secret rejected',True)
   else:raise AssertionError('Invalid note mutation accepted')
  db.close()
 print(json.dumps({'passed':True,'checks':checks,'storage':'Existing Hermes SessionDB metadata API, disposable test DB only'}))
if __name__=='__main__':main()
