"""Bounded Discord-only accessibility helper. Text input is owned by the controller.

Reads the composer and matching UI labels, not the conversation transcript. For
post-send evidence it compares only new article text with the supplied literal.
"""
import json
import re
import sys
import gi

gi.require_version('Atspi','2.0')
from gi.repository import Atspi


def nodes(pid):
    Atspi.set_timeout(200,200)
    desktop=Atspi.get_desktop(0)
    apps=[desktop.get_child_at_index(i) for i in range(min(desktop.get_child_count(),256))]
    apps=[a for a in apps if a and a.get_process_id()==pid and (a.get_name() or '').casefold()=='discord']
    if len(apps)!=1:raise ValueError('Discord accessibility is unavailable; open it with accessibility enabled')
    windows=[apps[0].get_child_at_index(i) for i in range(min(apps[0].get_child_count(),16))]
    if len(windows)!=1:raise ValueError('Discord accessibility window is ambiguous')
    queue=[(windows[0],0)];result=[];articles=[];count=0
    while queue:
        node,depth=queue.pop(0);count+=1
        if count>2048 or depth>32:raise ValueError('Discord controls exceed the bounded observation')
        if not node:continue
        state=node.get_state_set()
        if state.contains(Atspi.StateType.DEFUNCT):continue
        if node.get_role()==Atspi.Role.PASSWORD_TEXT:continue
        if node.get_role_name()=='article':articles.append(node);continue
        result.append(node)
        children=node.get_child_count()
        if children>512:raise ValueError('Too many Discord controls')
        queue.extend((node.get_child_at_index(i),depth+1) for i in range(children))
    return result,articles


def text(node):
    iface=node.get_text_iface()
    if not iface:return ''
    count=Atspi.Text.get_character_count(iface)
    if count>4096:raise ValueError('Discord text exceeds the bounded observation')
    return Atspi.Text.get_text(iface,0,count)


def literal(node,depth=0):
    """Expand Chromium's embedded text objects, preserving actual user content.

    Slate's empty paragraph exposes FEFF + a layout newline, not an empty AT-SPI
    string. Unresolved objects (attachments/custom emoji) fail closed.
    """
    if depth>8:raise ValueError('Discord input structure exceeds budget')
    value=text(node)
    if '\ufffc' in value:
        children=node.get_child_count()
        if children!=value.count('\ufffc') or children>32:raise ValueError('Discord input contains an unsupported embedded object')
        parts=[node.get_child_at_index(i) for i in range(children)]
        if children>1 and value in {'\ufffc'*children,'\ufffc'*children+'\n'} and all(n.get_attributes().get('tag')=='div' for n in parts):
            return '\n'.join(literal(n,depth+1) for n in parts)
        for i in range(children):value=value.replace('\ufffc',literal(node.get_child_at_index(i),depth+1),1)
    elif node.get_role_name()=='section' and node.get_attributes().get('tag')=='div':
        if value in {'\ufeff\n','\ufeff'}:return ''
        if value.endswith('\n'):value=value[:-1]  # Chromium paragraph layout terminator.
    return value


def name(node):return (node.get_name() or '').strip()
def norm(value):return ' '.join(value.split()).casefold()


def within(node,ancestor):
    for _ in range(32):
        if not node:return False
        if node.path==ancestor.path:return True
        node=node.get_parent()
    return False


def composer(rows,recipient):
    if any(n.get_role_name()=='dialog' and n.get_state_set().contains(Atspi.StateType.SHOWING) for n in rows):
        raise ValueError('Discord has a modal dialog; message input is not the active context')
    labels={'message @'+norm(recipient),'mensaje a @'+norm(recipient),'enviar mensaje a @'+norm(recipient)}
    found=[n for n in rows if n.get_role_name() in {'entry','text'} and norm(name(n)) in labels and n.get_state_set().contains(Atspi.StateType.SHOWING)]
    if len(found)!=1:raise ValueError('The current Discord recipient is not verified')
    return found[0]


def searchbox(rows):
    dialogs=[n for n in rows if n.get_role_name()=='dialog']
    if len(dialogs)!=1:raise ValueError('Discord quick switcher is not open')
    found=[n for n in rows if n.get_role_name() in {'entry','text','combo box'} and n.get_state_set().contains(Atspi.StateType.EDITABLE) and within(n,dialogs[0])
           and not re.match(r'(?i)message @|mensaje a @',name(n))]
    if len(found)!=1:raise ValueError('Discord search field is ambiguous')
    return found[0]


def activate(node):
    iface=node.get_action_iface()
    if not iface:raise ValueError('Discord navigation control is unavailable')
    indices=[i for i in range(Atspi.Action.get_n_actions(iface)) if Atspi.Action.get_action_name(iface,i).lower() in {'jump','press','click','activate','select'}]
    if len(indices)!=1 or not Atspi.Action.do_action(iface,indices[0]):raise ValueError('Discord navigation was refused')


def focus(node):
    iface=node.get_component_iface()
    if not iface or not Atspi.Component.grab_focus(iface):raise ValueError('Discord did not focus its input')


def message_contains(article,expected):
    queue=[article];texts=[];seen=0
    while queue:
        node=queue.pop(0);seen+=1
        if seen>80: return False
        if not node or node.get_role()==Atspi.Role.PASSWORD_TEXT:continue
        attrs=node.get_attributes()
        if any(x in attrs.get('class','').casefold() for x in ('sending','failed','errored')):return False
        # Compare the content element, excluding author/time/accessibility labels.
        if 'messagecontent' in attrs.get('class','').casefold() or attrs.get('xml-roles')=='paragraph' or node.get_role_name()=='paragraph':
            value=literal(node)
            if value==expected:return True
        queue.extend(node.get_child_at_index(i) for i in range(min(node.get_child_count(),32)))
    return False


def perform(pid,args):
    if set(args)-{'operation','recipient','expected','before'}:raise ValueError('Invalid Discord helper fields')
    operation=args.get('operation');recipient=args.get('recipient','')
    if not isinstance(recipient,str) or not recipient or len(recipient)>80:raise ValueError('Invalid recipient')
    rows,articles=nodes(pid)
    if operation in {'find','search'}:
        suffixes=(' (direct message)',' (mensaje directo)')
        found=[n for n in rows if n.get_role_name()=='link' and any(norm(name(n))==norm(recipient)+s for s in suffixes)]
        if len(found)>1:raise ValueError('Several Discord conversations have that name; specify a unique recipient')
        if operation=='find':
            try:
                composer(rows,recipient)
                return {'status':'opening','recipient':recipient}
            except ValueError:pass
        if len(found)==1 and operation=='find':
            activate(found[0]);return {'status':'opening','recipient':recipient}
        buttons=[n for n in rows if n.get_role_name()=='button' and norm(name(n)) in
                 {'find or start a conversation','buscar o iniciar una conversación','busca o inicia una conversación'}]
        if len(buttons)!=1:raise ValueError('Discord conversation search is unavailable')
        activate(buttons[0]);return {'status':'search_required'}
    if operation=='choose':
        dialogs=[n for n in rows if n.get_role_name()=='dialog']
        if len(dialogs)!=1:raise ValueError('Discord search dialog changed')
        candidates=[]
        for n in rows:
            if n.get_role_name() not in {'option','list item'} or not within(n,dialogs[0]):continue
            match=re.fullmatch(r'(.+?),\s*(?:User|Usuario),\s*(.+)',name(n),re.I)
            if match and norm(recipient) in {norm(match[1]),norm(match[2])}:candidates.append(n)
        if not candidates:return {'status':'waiting'}
        if len(candidates)!=1:raise ValueError('Discord search results are ambiguous; nothing sent')
        label=re.fullmatch(r'(.+?),\s*(?:User|Usuario),\s*(.+)',name(candidates[0]),re.I)
        activate(candidates[0]);return {'status':'opening','recipient':label[1],'username':label[2]}
    if operation in {'focus_search','check_search'}:
        node=searchbox(rows)
        if operation=='focus_search':
            if literal(node):raise ValueError('Discord search already contains text; it was preserved')
            focus(node)
        elif not node.get_state_set().contains(Atspi.StateType.FOCUSED) or literal(node)!=args.get('expected',''):
            raise ValueError('Discord search focus or contents changed')
        return {'ok':True}
    if operation=='state':
        try:
            node=composer(rows,recipient)
            return {'recipient_verified':True,'draft':literal(node),'message_refs':[n.path for n in articles]}
        except ValueError:
            try:return {'recipient_verified':False,'search':literal(searchbox(rows))}
            except ValueError:return {'recipient_verified':False}
    if operation in {'focus_composer','check_composer','verify'}:
        node=composer(rows,recipient);draft=literal(node)
        if operation=='focus_composer':
            if draft:raise ValueError('Discord already contains a draft; it was preserved')
            focus(node)
        if operation=='check_composer':
            if draft!=args.get('expected') or not node.get_state_set().contains(Atspi.StateType.FOCUSED):
                raise ValueError('Discord recipient, draft or input focus changed; nothing submitted')
        result={'recipient_verified':True,'draft':draft,'message_refs':[n.path for n in articles]}
        if operation=='verify':
            before=set(args.get('before',[]))
            result['new_message_observed']=any(n.path not in before and message_contains(n,args.get('expected')) for n in articles[-20:])
        return result
    raise ValueError('Unsupported Discord helper operation')


if __name__=='__main__':
    try:
        raw=sys.stdin.buffer.read(8193)
        if len(raw)>8192:raise ValueError('Discord request too large')
        result={'ok':True,'data':perform(int(sys.argv[1]),json.loads(raw))}
    except Exception:
        # No UI text, account data, message content or credential in error output.
        result={'ok':False,'error':{'code':'DISCORD_UI_UNAVAILABLE_OR_CHANGED'}}
    print(json.dumps(result))
