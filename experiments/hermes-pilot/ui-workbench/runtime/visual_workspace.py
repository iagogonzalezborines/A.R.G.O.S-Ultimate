"""Validate transient presentation requests; no task or project state authority."""
import re
OPERATIONS={'inspect','hide','show','present','distribute','primary','move','swap','only','return','close','fullscreen','fullscreen_all','panel_move','viewer','resize'}
def command(args):
    allowed={'action','operation','id','display','ref','other','enabled','panel','viewer_operation','compositor_workspace','width','height','expected_sha256'}
    if not isinstance(args,dict) or set(args)-allowed or args.get('action')!='visual' or args.get('operation') not in OPERATIONS:raise ValueError('Invalid visual workspace request')
    scope={'inspect':set(),'hide':set(),'show':set(),'distribute':set(),'primary':set(),'fullscreen_all':set(),
           'present':{'ref','display','compositor_workspace','expected_sha256'},'move':{'id','display','compositor_workspace'},
           'swap':{'id','other'},'only':{'id'},'return':{'id'},'close':{'id'},'fullscreen':{'id','enabled'},
           'panel_move':{'panel','display','compositor_workspace'},'viewer':{'panel','viewer_operation'},'resize':{'id','width','height'}}
    if set(args)-({'action','operation'}|scope[args['operation']]):raise ValueError('Unsupported fields for visual operation')
    if 'expected_sha256' in args and (not isinstance(args['expected_sha256'],str) or not re.fullmatch('[a-f0-9]{64}',args['expected_sha256'])):raise ValueError('Use the observed artifact hash')
    if 'compositor_workspace' in args and (args['operation'] not in {'move','panel_move','present'} or type(args['compositor_workspace']) is not int or not 1<=args['compositor_workspace']<=999):raise ValueError('Use an observed ordinary compositor workspace')
    if args['operation'] in {'panel_move','viewer'}:
        if not re.fullmatch(r'[-_a-zA-Z0-9]{1,64}',args.get('panel','')):raise ValueError('Use an existing panel ID')
        if args['operation']=='viewer' and args.get('viewer_operation') not in {'back','front','top','side','iso','reset','fit','zoom_in','zoom_out','pan_left','pan_right','orthographic','perspective','wireframe','technical','grid','hide_grid','dimensions','snapshot'}:raise ValueError('Unsupported viewer operation')
    elif 'panel' in args or 'viewer_operation' in args:raise ValueError('Unexpected panel operation')
    for field in ('id','other'):
        if field in args and (not isinstance(args[field],str) or not (field=='id' and args[field]=='main') and not re.fullmatch('[a-f0-9]{16}',args[field])):raise ValueError('Use an observed surface ID')
    if 'enabled' in args and (args['operation']!='fullscreen' or type(args['enabled']) is not bool):raise ValueError('Fullscreen enabled must be boolean')
    if args.get('id')=='main' and args['operation'] not in {'move','fullscreen','resize'}:raise ValueError('Main surface supports placement, resize and fullscreen only')
    if args['operation']=='resize':
        if args.get('id')!='main' or set(args)!={'action','operation','id','width','height'} or any(type(args[k]) is not int or not 320<=args[k]<=7680 for k in ('width','height')):raise ValueError('Use bounded ARGOS window dimensions')
    elif 'width' in args or 'height' in args:raise ValueError('Unexpected resize fields')
    if 'display' in args and (not isinstance(args['display'],str) or not re.fullmatch('[a-f0-9]{20}',args['display'])):raise ValueError('Use an observed display key')
    if 'ref' in args:
        r=args['ref']
        if isinstance(r,dict) and set(r)=={'file'} and args['operation']=='present':
            if not isinstance(r['file'],str) or not 0<len(r['file'])<=2048:raise ValueError('Use a known allowed file')
            return {k:v for k,v in args.items() if k!='action'}
        if not isinstance(r,dict) or set(r)!={'project','task_id','path'} or any(not isinstance(v,str) for v in r.values()) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',r['project']) or not re.fullmatch('[A-Za-z0-9_-]{1,80}',r['task_id']) or not 0<len(r['path'])<=2048:raise ValueError('Use a concrete native task artifact')
    if args['operation']=='present' and 'ref' not in args:raise ValueError('Choose an actual project artifact')
    if args['operation'] in {'move','swap','only','return','close','fullscreen'} and 'id' not in args:raise ValueError('Choose an observed surface')
    if args['operation']=='move' and 'display' not in args and 'compositor_workspace' not in args:raise ValueError('Choose a display')
    if args['operation']=='swap' and 'other' not in args:raise ValueError('Choose the second surface')
    return {k:v for k,v in args.items() if k!='action'}


def direct(text,visual):
    """Only complete presentation commands; no inferred authorization or LLM route."""
    text=' '.join(text.casefold().strip(' .!?').split())
    text=re.sub(r'^(?:(?:can|could|would) you (?:please )?|puedes |podrias |por favor |please )','',text)
    text=re.sub(r'(?:,? please| por favor| real quick)$','',text)
    english_input=r'(?:open|show)(?: me)? (?:an? |the |my )?(?:input(?: (?:box|tab|field|panel))?|text (?:input|box|chat)|chat input)(?: (?:so i can|to) paste (?:the |a )?(?:link|url|text))?'
    spanish_input=r'(?:abre|abrir|muestra|muestrame|muéstrame) (?:un |una |el |la )?(?:chat de texto|(?:cuadro|campo|panel|pestaña) (?:de texto|de entrada))(?: para pegar (?:el |un |la )?(?:enlace|url|texto))?'
    if re.fullmatch(english_input,text) or re.fullmatch(spanish_input,text):
        return {'action':'open','kind':'conversation'}
    panel=panel_direct(text,visual)
    if panel:return panel
    operations={
        'use all screens':'distribute','use all displays':'distribute','use all monitors':'distribute',
        'extend the workspace':'distribute','extend the display':'distribute',
        'usa todas las pantallas':'distribute','usa todos los monitores':'distribute',
        'extiende el workspace':'distribute','extiende el escritorio':'distribute',
        'oculta el workspace':'hide','oculta el espacio de trabajo':'hide','hide the workspace':'hide',
        'muestra el workspace':'show','muestra el espacio de trabajo':'show','show the workspace':'show',
        'vuelve a mostrarte':'show','solo pantalla principal':'primary','use the primary display':'primary'}
    if text in operations:return {'action':'visual','operation':operations[text]}
    if text in {'pon argos en la pantalla principal','move argos to the primary display'}:
        primary=next((d for d in visual.get('displays',[]) if d.get('primary')),None)
        if primary is None:raise ValueError('No se ha podido identificar la pantalla principal.')
        return {'action':'visual','operation':'move','id':'main','display':primary['key']}
    if text in {'full screen on every single one','fullscreen on every display','full screen on all displays','full screen on all screens','pantalla completa en todas las pantallas'}:return {'action':'visual','operation':'fullscreen_all'}
    if text in {'use the other display','use other display','use the other screen','usa la otra pantalla','usa el otro monitor'}:
        others=[d for d in visual.get('displays',[]) if d['key']!=visual.get('main',{}).get('display')]
        if len(others)!=1:raise ValueError(('¿Qué pantalla: ' if text.startswith('usa ') else 'Which display: ')+', '.join(str(d.get('ordinal',i+1)) for i,d in enumerate(others))+'?')
        return {'action':'visual','operation':'move','id':'main','display':others[0]['key']}
    fullscreen={'pantalla completa':True,'pon argos en pantalla completa':True,'maximiza argos':True,
                'maximize argos':True,'maximize the display':True,'maximize the screen':True,'full screen':True,'make argos fullscreen':True,'expand the display':True,
                'sal de pantalla completa':False,'exit fullscreen':False,'exit full screen':False}
    if text in fullscreen:return {'action':'visual','operation':'fullscreen','id':'main','enabled':fullscreen[text]}
    # Speech often transcribes the display number as “two” or “too”. Resolve it
    # only inside a complete placement request, never as a global text rewrite.
    placement=re.fullmatch(r'(?:put|place|move|pull|pon|mueve) (it|that|the diagram|the model|el diagrama|el modelo|eso) (?:on|to|en|a) (?:the )?(?:display|screen|monitor|pantalla) (one|two|too|three|uno|dos|tres|[1-9])',text)
    if placement:
        number={'one':1,'two':2,'too':2,'three':3,'uno':1,'dos':2,'tres':3}.get(placement[2],int(placement[2]) if placement[2].isdigit() else 0)
        rows=visual.get('displays',[])
        if number>len(rows):raise ValueError('La pantalla solicitada no está conectada.')
        panels=[p for p in visual.get('panels',[]) if p.get('focused')]
        if len(panels)==1:return {'action':'visual','operation':'panel_move','panel':panels[0]['id'],'display':rows[number-1]['key']}
        return None
    move=re.fullmatch(r'(?:move (?:argos|the workspace) to (?:display|screen|monitor)|mueve (?:argos|el workspace) a la pantalla) ([1-9])',text)
    if move:
        rows=visual.get('displays',[]);number=int(move[1])
        if number>len(rows):raise ValueError('La pantalla solicitada no está conectada.')
        return {'action':'visual','operation':'move','id':'main','display':rows[number-1]['key']}
    return None


def display_ref(value, visual):
    value=value.strip().removeprefix('the ')
    names={'one':1,'two':2,'too':2,'three':3,'first':1,'second':2,'third':3,'uno':1,'dos':2,'tres':3,'primera':1,'segunda':2,'tercera':3}
    value=re.sub(r'\s+(?:display|screen|monitor|pantalla)$','',value)
    value=re.sub(r'^(?:display|screen|monitor|pantalla)\s*','',value)
    number=names.get(value,int(value) if value.isdigit() else None)
    rows=visual.get('displays',[])
    matches=[r for i,r in enumerate(rows) if (number is not None and r.get('ordinal',i+1)==number) or value.replace('-','')==str(r.get('name','')).casefold().replace('-','')]
    if len(matches)!=1:raise ValueError('Choose a connected display / Elige una pantalla conectada.')
    return matches[0]['key']


def panel_ref(value, visual):
    value=re.sub(r'^(?:the |el |la )','',value.strip())
    aliases={'diagram':'artifact','diagrama':'artifact','model':'artifact','modelo':'artifact','file explorer':'files','archivos':'files','almacenamiento':'storage','resumen':'summary','fuentes':'sources','navegador':'browser','agentes':'agents','notes':'notes','notas':'notes'}
    rows=visual.get('panels',[])
    if value in {'it','that','eso','this panel','esta ventana'}:matches=[p for p in rows if p.get('focused')]
    else:
        exact=[p for p in rows if value in {str(p.get('id','')).casefold(),str(p.get('title','')).casefold()}]
        matches=exact or [p for p in rows if p.get('kind')==aliases.get(value,value)]
    if len(matches)!=1:raise ValueError('Which panel? / ¿Qué ventana?')
    return matches[0]['id']


def panel_direct(text,visual):
    # Complete positive commands only. Never infer scope from a keyword fragment.
    combined=re.fullmatch(r'(?:clear|clean|limpia|vac[ií]a)(?: the| el)? (?:workspace|espacio de trabajo)(?: and(?: then)?| y(?: luego)?) (?:maximize(?: it| argos| the display| the workspace)?|maximiza(?:lo| argos| el workspace)?|pon(?:lo| argos)? en pantalla completa)',text)
    if combined:
        scope=current_scope(visual,visual.get('panels',[]))
        return {'action':'layout','operations':[{'action':'clear',**scope}, {'action':'visual','operation':'fullscreen','id':'main','enabled':True}]}
    if text in {'clear every workspace and just maintain one','clear all workspaces and keep one','clear all workspaces and keep only one','limpia todos los espacios y conserva uno'}:
        return {'action':'layout','operations':[{'action':'clear'},{'action':'visual','operation':'primary'}]}
    if re.search(r'\b(?:and|then|except|unless|not|never|y|luego|excepto)\b|don.t',text):return None
    if text in {'use all three screens','use all three displays','usa las tres pantallas'}:
        if len(visual.get('displays',[]))!=3:raise ValueError('Three connected displays were not observed / No hay tres pantallas conectadas.')
        return {'action':'visual','operation':'distribute'}
    short_clear=re.fullmatch(r'(?:clear|limpia)(?: the)? ((?:dp-?\d+|hdmi-?\d+(?:-\d+)?))(?: only| solo)?',text)
    if short_clear:return {'action':'clear','display':display_ref(short_clear[1],visual)}
    clear=re.fullmatch(r'(?:clear|clean|limpia|vacía|vacia)(?: (?:the|el))? (?:workspace|screen|display|espacio de trabajo|pantalla)(?: (?:in|on|en))? (.+?)(?: only| solamente| solo)?',text)
    if clear:
        target=clear[1]
        if target in {'all','everywhere','all displays','all screens','todas las pantallas'}:return {'action':'clear'}
        return {'action':'clear','display':display_ref(target,visual)}
    if text in {'clear all displays','clear all workspaces','clear every workspace','clear all screens','limpia todas las pantallas','limpia todos los espacios'}:return {'action':'clear'}
    if text in {'arrange panels','arrange the panels','arrange all panels','organize the workspace','organise the workspace','organiza el workspace','organiza las ventanas'}:return {'action':'arrange'}
    resize=re.fullmatch(r'(?:resize argos to|redimensiona argos a) (\d{3,4}) (?:by|x|por) (\d{3,4})',text)
    if resize:return {'action':'visual','operation':'resize','id':'main','width':int(resize[1]),'height':int(resize[2])}
    move=re.fullmatch(r'(?:move|put|place|pull|mueve|pon|coloca) (.+?) (?:on|to|onto|a|en) (?:the )?((?:(?:display|screen|monitor|pantalla)\s*)?(?:[1-9]|one|two|too|three|first|second|third|uno|dos|tres|dp-?\d+|hdmi-?[^ ]+)(?: (?:display|screen|monitor|pantalla))?)',text)
    if move:
        display=display_ref(move[2],visual)
        if move[1] in {'argos','the workspace','el workspace'}:return {'action':'visual','operation':'move','id':'main','display':display}
        return {'action':'visual','operation':'panel_move','panel':panel_ref(move[1],visual),'display':display}
    action=re.fullmatch(r'(close|focus|show|restore|maximize|minimize|pin|unpin|cierra|enfoca|restaura|maximiza|minimiza|fija|desfija) (.+)',text)
    if action:
        op={'cierra':'close','enfoca':'focus','restaura':'restore','maximiza':'maximize','minimiza':'minimize','fija':'pin','desfija':'unpin','show':'restore'}.get(action[1],action[1])
        # External apps and arbitrary new content stay on their existing paths.
        try:ident=panel_ref(action[2],visual)
        except ValueError:
            if action[1] in {'show'}:return None
            if not visual.get('panels'):return None
            if action[2] in {'firefox','discord','steam','argos','the workspace','el workspace'}:return None
            raise
        return {'action':op,'id':ident}
    opening=re.fullmatch(r'(?:open|show|show me|abre|muestra|muestrame)(?: the| el| la)? (files|file explorer|archivos|storage|almacenamiento|agents|agentes|notes|notas)',text)
    if opening:
        kind={'file explorer':'files','archivos':'files','almacenamiento':'storage','agentes':'agents','notas':'notes'}.get(opening[1],opening[1])
        return {'action':'open','id':kind,'kind':kind,'title':opening[1].title()}
    return None


def current_scope(visual,windows):
    focused=next((w.get('surface','main') for w in windows if w.get('focused')), 'main')
    surface=next((s for s in [visual.get('main',{}),*visual.get('surfaces',[])] if s.get('id')==focused),None)
    if not surface or not surface.get('display'):raise ValueError('Which display should I clear? / ¿Qué pantalla debo limpiar?')
    scope={'display':surface['display']}
    workspace=surface.get('compositor_workspace',surface.get('workspace'))
    if workspace is not None:scope['compositor_workspace']=workspace
    return scope


def workspace_arguments(a, visual, windows):
    """Operation-specific validation before any local effect. No scope fallback."""
    fields={'inspect':set(),'read':{'id'},'edit':{'id','expected_revision','edits'},'clear':{'display','compositor_workspace'},'arrange':set(),
        'close':{'id'},'focus':{'id'},'restore':{'id'},'maximize':{'id'},'minimize':{'id'},'pin':{'id'},'unpin':{'id'},
        'move':{'id','x','y','width','height'},'open':{'id','kind','title','text','url','path','x','y','width','height'},
        'research_sources':{'title','sources','open_sources'},'research_result':{'title','text','speech'},'layout':{'operations'}}
    action=a.get('action','inspect')
    if action=='visual':
        command(a)
        if 'display' in a and a['display'] not in {d['key'] for d in visual.get('displays',[])}:raise ValueError('Choose an observed connected display')
        if 'panel' in a and not any(w['id']==a['panel'] for w in windows):raise ValueError('Panel is no longer available; inspect again')
        for field in ('id','other'):
            if field in a and a[field]!='main' and not any(s['id']==a[field] for s in visual.get('surfaces',[])):raise ValueError('Surface is no longer available; inspect again')
        return
    if action not in fields:raise ValueError('Unsupported workspace action')
    unexpected=set(a)-({'action'}|fields[action])
    if unexpected:raise ValueError('Unsupported fields for '+action+': '+', '.join(sorted(unexpected))+'. Allowed: '+', '.join(sorted(fields[action])))
    if action in {'read','edit','close','focus','restore','maximize','minimize','move','pin','unpin'} and not any(w['id']==a.get('id') for w in windows):raise ValueError('Panel is no longer available; inspect again')
    if action in {'read','edit'}:text_command(a)
    if action=='clear':clear_ids(a,visual,windows)
    if action=='layout':
        ops=a.get('operations')
        if not isinstance(ops,list) or not 1<=len(ops)<=12:raise ValueError('Use one to twelve explicit layout operations')
        if sum(isinstance(op,dict) and op.get('action')=='clear' for op in ops)>1:raise ValueError('A layout may clear once; split distinct clear requests explicitly')
        remaining=list(windows);location_changed=False
        for op in ops:
            if not isinstance(op,dict) or op.get('action') not in {'clear','arrange','close','focus','restore','maximize','minimize','move','pin','unpin','visual'} or op.get('action')=='visual' and op.get('operation') not in {'panel_move','fullscreen','move','primary','resize'}:raise ValueError('Only existing presentation controls belong in a layout')
            workspace_arguments(op,visual,remaining)
            if op['action']=='visual' and op['operation'] in {'move','panel_move','primary'}:location_changed=True
            if op['action'] in {'pin','unpin'}:
                remaining=[{**w,'pinned':op['action']=='pin'} if w['id']==op['id'] else w for w in remaining]
            if op['action']=='clear' and not (location_changed and ('display' in op or 'compositor_workspace' in op)):
                removed=set(clear_ids(op,visual,remaining));remaining=[w for w in remaining if w['id'] not in removed]
            elif op['action']=='close':remaining=[w for w in remaining if w['id']!=op['id']]


def text_command(a):
    action=a.get('action');allowed={'action','id'}|({'expected_revision','edits'} if action=='edit' else set())
    if action not in {'read','edit'} or set(a)-allowed or not isinstance(a.get('id'),str) or not re.fullmatch('[A-Za-z0-9_-]{1,64}',a['id']):raise ValueError('Invalid text panel operation')
    if action=='edit':
        if not isinstance(a.get('expected_revision'),str) or not re.fullmatch('[a-f0-9]{64}',a['expected_revision']):raise ValueError('Read the panel revision before editing')
        edits=a.get('edits')
        if not isinstance(edits,list) or not 1<=len(edits)<=8:raise ValueError('Use one to eight exact fragment edits')
        for edit in edits:
            if not isinstance(edit,dict) or set(edit)!={'old_text','new_text'} or not isinstance(edit['old_text'],str) or not 0<len(edit['old_text'])<=12000 or not isinstance(edit['new_text'],str) or len(edit['new_text'])>12000:raise ValueError('Use exact old_text and literal new_text fragments')
    return {k:v for k,v in a.items() if k!='action'}


def clear_ids(a,visual,windows):
    display=a.get('display');workspace=a.get('compositor_workspace')
    displays=visual.get('displays',[])
    if 'display' in a and display not in {d['key'] for d in displays}:raise ValueError('Choose an observed connected display')
    if 'compositor_workspace' in a:
        if type(workspace) is not int:raise ValueError('Choose an observed compositor workspace')
        observed=next((w for w in visual.get('compositor_workspaces',[]) if w['id']==workspace),None)
        if observed is None:raise ValueError('Choose an observed compositor workspace')
        if display and next(d for d in displays if d['key']==display).get('name')!=observed.get('monitor'):raise ValueError('Workspace and display do not match')
    surfaces=[visual.get('main',{})]+visual.get('surfaces',[])
    chosen={s.get('id') for s in surfaces if (not display or s.get('display')==display) and (workspace is None or s.get('compositor_workspace',s.get('workspace'))==workspace)}
    scoped=display is not None or workspace is not None
    return [w['id'] for w in windows if not w.get('pinned') and (not scoped or w.get('surface','main') in chosen)]
