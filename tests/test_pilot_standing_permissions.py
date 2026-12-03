"""Standing grants retain concrete selectors and cannot become desktop-wide consent."""
import json,threading,unittest
from unittest.mock import patch
import test_pilot_desktop as fixture

class StandingPermissionTests(unittest.TestCase):
    setUp=fixture.DesktopTests.setUp
    def prepared(self):
        d=self.desktop
        d.config['state']=str(self.path/'scopes');d.access.grants=type(d.access.grants)(d)
        row={'ref':'old-ref','role':'text','name':'Draft','actions':['replace_text'],'text':''}
        scope={'id':'scope','app':'editor','compositor':{'class':'editor','title':'Conversation A'},'views':{'snapshot':{'elements':[row]}},'released':False,'child':None,'home':self.path/'scope'}
        d.scopes['scope']=scope
        return d,scope,row
    def test_references_can_change_but_application_and_selector_cannot(self):
        d,s,row=self.prepared();g=d.access.grants
        with patch.object(g,'identity',return_value='app-A'),patch.object(d.access,'validate_window',return_value={'title':'Conversation A'}):
            grant=g.issue(s,[{'role':'text','name':'Draft','operation':'replace_text'}])
            self.assertEqual(g.allows(s,{**row,'ref':'new-ref'},'replace_text'),grant['id'])
            self.assertIsNone(g.allows(s,{**row,'name':'Other control'},'replace_text'))
            self.assertIsNone(g.allows(s,row,'click'))
        with patch.object(g,'identity',return_value='other-process-identity'):
            self.assertIsNone(g.find(s))
    def test_recipient_context_and_duplicate_selectors_fail_closed(self):
        d,s,row=self.prepared();g=d.access.grants
        with patch.object(g,'identity',return_value='app-A'):
            g.issue(s,[{'role':'text','name':'Draft','operation':'replace_text'}])
            with patch.object(d.access,'validate_window',return_value={'title':'Conversation B'}):self.assertIsNone(g.allows(s,row,'replace_text'))
            s['views']['snapshot']['elements'].append({**row,'ref':'second'})
            with patch.object(d.access,'validate_window',return_value={'title':'Conversation A'}):self.assertIsNone(g.allows(s,row,'replace_text'))
    def test_consequential_buttons_and_links_cannot_be_granted(self):
        d,s,row=self.prepared();g=d.access.grants
        with patch.object(g,'identity',return_value='app-A'):
            for selector in [{'role':'button','name':'Submit','operation':'click'},{'role':'link','name':'Send message','operation':'click'},{'role':'menu item','name':'Eliminar archivo','operation':'click'}]:
                with self.assertRaises(PermissionError):g.issue(s,[selector])
        self.assertEqual(g.values,{})
    def test_persistent_revocation_survives_reload_and_cancels_inflight_work(self):
        d,s,row=self.prepared();g=d.access.grants
        with patch.object(g,'identity',return_value='app-A'):grant=g.issue(s,[{'role':'text','name':'Draft','operation':'replace_text'}],True)
        s['grant_id']=grant['id'];event=threading.Event();done=threading.Event();done.set();d.jobs['job']={'standing_grant':grant['id'],'cancel':event,'done':done}
        g.revoke(grant['id']);self.assertTrue(event.is_set());self.assertTrue(s['released'])
        reloaded=type(g)(d)
        with patch.object(reloaded,'identity',return_value='app-A'):self.assertIsNone(reloaded.find(s))
        self.assertEqual(g.file.stat().st_mode&0o777,0o600)
        g.file.chmod(0o644);self.assertEqual(type(g)(d).values,{})

if __name__=='__main__':unittest.main()
