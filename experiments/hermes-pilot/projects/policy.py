"""Controller-side validation; no provider, project store or conversation state."""
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from maintenance.controller import clean

FORMAT = 'argos-project-v1'
FIELDS = {'objective', 'requirements', 'decisions', 'verification', 'aliases'}
ENVELOPE = 'Local code edits and tests in this folder only; no network, installations, publishing, hardware or other projects. Engineering requests native review; it cannot approve completion.'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def text(value, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or '\x00' in value:
        raise ValueError('Missing or oversized text')
    if clean(value) != value:
        raise PermissionError('Do not store credentials in project text')
    return value.strip()


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def brief(value):
    if not isinstance(value, dict) or set(value) - FIELDS:
        raise ValueError('Unexpected brief fields')
    result = {'objective': text(value.get('objective'), 3000)}
    for field in FIELDS - {'objective'}:
        rows = value.get(field, [])
        if not isinstance(rows, list) or len(rows) > 20:
            raise ValueError('Use at most twenty entries per brief field')
        result[field] = list(dict.fromkeys(text(row, 120 if field == 'aliases' else 1200) for row in rows))
    if len(json.dumps(result)) > 16000:
        raise ValueError('Keep the selected project brief below 16 KB')
    return result


def scope(path, config):
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or any(p.startswith('.') for p in path.parts):
        raise PermissionError('Use an absolute, visible project folder')
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise PermissionError('Symlink project scopes are not authorized')
    path = path.resolve()
    roots = [Path(p).resolve() for p in config['project_roots']]
    if not any(path != root and path.is_relative_to(root) for root in roots):
        raise PermissionError('Project is outside the configured project roots')
    protected = [Path(config['operational_root']).resolve(), Path(config['pilot_root']).resolve()]
    if any(path == p or path.is_relative_to(p) or p.is_relative_to(path) for p in protected):
        raise PermissionError('ARGOS, its controller and their ancestor folders are protected')
    return path


def folder_identity(path):
    """Btrfs st_dev is a mount-lifetime ID, not durable authorization identity."""
    import subprocess
    path=Path(path);info=path.stat()
    try:
        reply=subprocess.run(['/usr/bin/findmnt','--json','--target',str(path),'--output','FSTYPE,UUID'],capture_output=True,text=True,check=True,timeout=2)
        filesystems=json.loads(reply.stdout)['filesystems']
        fs=filesystems[0]
    except (OSError,subprocess.SubprocessError,ValueError,KeyError,IndexError):
        raise PermissionError('Cannot verify the project filesystem identity') from None
    if fs.get('fstype')!='btrfs':return [info.st_dev,info.st_ino]
    uuid=fs.get('uuid') or ''
    if not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',uuid):raise PermissionError('Btrfs project filesystem UUID is unavailable')
    try:
        result=subprocess.run(['/usr/bin/btrfs','inspect-internal','rootid',str(path)],capture_output=True,text=True,check=True,timeout=2).stdout.strip()
        if not result.isdigit() or len(result)>18:raise ValueError()
    except (OSError,subprocess.SubprocessError,ValueError):raise PermissionError('Cannot verify the Btrfs project subvolume') from None
    after=path.stat()
    if (info.st_dev,info.st_ino)!=(after.st_dev,after.st_ino):raise PermissionError('Project folder changed while verifying identity')
    return {'kind':'btrfs-v1','filesystem_uuid':uuid.casefold(),'subvolume_id':int(result),'inode':info.st_ino}


def proposal(args, config):
    if set(args) - {'action', 'name', 'slug', 'path', 'brief', 'register'}:
        raise ValueError('Unexpected project proposal fields')
    name = text(args.get('name'), 120)
    slug = args.get('slug') or re.sub('[^a-z0-9]+', '-', normalize(name)).strip('-')[:50]
    if not isinstance(slug, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,49}', slug):
        raise ValueError('Use a stable project slug of at most fifty lowercase letters/digits/hyphens')
    path = scope(args.get('path') or str(Path(config['project_roots'][0]) / slug), config)
    register = args.get('register', False)
    if type(register) is not bool:
        raise ValueError('register must be boolean')
    if register and not path.is_dir():
        raise ValueError('The folder to register does not exist')
    return {'name': name, 'slug': slug, 'path': str(path), 'brief': brief(args.get('brief')),
            'register': register, 'envelope': ENVELOPE}


def task_requirements(args):
    title = text(args.get('title'), 160)
    goal = text(args.get('goal'), 3000)
    criteria = args.get('verification')
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 12:
        raise ValueError('Provide one to twelve concrete verification criteria')
    return title, goal, [text(row, 800) for row in criteria]


def scope_request(args, config):
    """Adapt the model-facing operation. Only canonical scope fields reach native create."""
    fields = dict(args)
    names = [text(fields.pop(k), 120) for k in ('name', 'title', 'project') if k in fields]
    if not names or len(set(map(normalize, names))) != 1:
        raise ValueError('projects.propose needs one project name in name and a brief with objective. Use task_create for an existing project.')
    fields['name'] = names[0]
    if fields.pop('present', True) is not True:
        raise ValueError('Project scope always opens for review. Set first_task.present for artifact delivery.')
    task = None
    if 'first_task' in fields:
        raw = fields.pop('first_task')
        if not isinstance(raw, dict) or raw.keys() - {'title', 'goal', 'verification', 'capability', 'present'}:
            raise ValueError('first_task accepts title, goal, verification and optional capability and present')
        title, goal, verification = task_requirements(raw)
        task = {'title':title, 'goal':goal, 'verification':verification}
        if 'capability' in raw:
            from adaptive.specialized import context
            capability = text(raw['capability'], 100)
            context(capability, check=False)  # Native admission verifies the actual files.
            task['capability'] = capability
        if 'present' in raw:
            if type(raw['present']) is not bool:
                raise ValueError('first_task.present must be boolean')
            task['present'] = raw['present']
    if fields.keys() - {'action','name','slug','path','brief','register'}:
        raise ValueError('projects.propose accepts name, brief, optional slug/path/register, and optional first_task. Put task details inside first_task.')
    return proposal(fields, config), task
