"""A portable Markdown notebook shared by ARGOS and Obsidian."""

import hashlib
from itertools import islice
import os
from pathlib import Path
import re
import stat
import tempfile


MAX_BYTES = 64 * 1024
SECRET = re.compile(r'(?i)(?:nvapi-|sk-|ghp_)[\w-]{20,}|-----BEGIN .*PRIVATE KEY')
DEFAULT_NOTE = 'Project.md'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ProjectNotes:
    def __init__(self, root):
        self.root = Path(root).absolute()

    @staticmethod
    def safe_name(name):
        return (isinstance(name, str) and 3 < len(name) <= 120 and name == name.strip()
                and name.lower().endswith('.md') and not name.startswith('.')
                and re.search(r'[\\/:*?"<>|#\[\]\x00-\x1f]', name) is None and not SECRET.search(name))

    def location(self, project, name=DEFAULT_NOTE):
        ident = project.get('id')
        if not isinstance(ident, str) or not re.fullmatch(r'p_[A-Za-z0-9_-]{1,80}', ident):
            raise PermissionError('Choose one registered project')
        if not self.safe_name(name):
            raise ValueError('Choose a Markdown filename without folders or special characters')
        note = self.root / 'Projects' / ident / name
        if note.resolve() != note or note.is_symlink():
            raise PermissionError('Project notes cannot use symbolic links')
        return note

    def listing(self, folder):
        names = {DEFAULT_NOTE}
        try:
            with os.scandir(folder) as entries:
                for entry in islice(entries, 512):
                    if self.safe_name(entry.name) and entry.is_file(follow_symlinks=False):
                        names.add(entry.name)
        except FileNotFoundError:
            pass
        return [DEFAULT_NOTE, *sorted(names - {DEFAULT_NOTE}, key=str.casefold)]

    @staticmethod
    def _read(path):
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        except FileNotFoundError:
            return b'', False
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError('Project notes must be a regular Markdown file')
            data = source.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('Project notes exceed 64 KiB')
        return data, True

    @staticmethod
    def _document(data):
        try:
            document = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('Project notes must use UTF-8') from None
        if SECRET.search(document):
            raise ValueError('Remove credentials from the Markdown file before sharing it with ARGOS')
        return document

    def _write(self, path, data, previous):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.resolve() != path or path.is_symlink():
            raise PermissionError('Project notes cannot use symbolic links')
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', prefix='.argos-', dir=path.parent, delete=False) as handle:
                pending = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if self._read(path) != previous:
                raise ValueError('Project notes changed. Refresh before saving.')
            if previous[1]:
                os.replace(pending, path)
            else:
                # Do not overwrite an external editor's first save.
                try:
                    os.link(pending, path)
                except FileExistsError:
                    raise ValueError('Project notes changed. Refresh before saving.') from None
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)

    def request(self, project, args):
        action = args['action']
        required = {'action', 'project'}
        if action in {'vault_save', 'vault_append'}:
            required |= {'text', 'expected_revision'}
        optional = {'note'} | ({'include_notes'} if action == 'vault_read' else set())
        if action not in {'vault_read', 'vault_save', 'vault_append'} or not required <= set(args) <= required | optional:
            raise ValueError('Invalid project notebook request')
        include_notes = args.get('include_notes', False)
        if type(include_notes) is not bool:
            raise ValueError('include_notes must be a boolean')
        path = self.location(project, args.get('note', DEFAULT_NOTE))
        previous = self._read(path)
        data, exists = previous
        current = self._document(data)
        if action in {'vault_save', 'vault_append'}:
            if args['expected_revision'] != digest(data):
                raise ValueError('Project notes changed. Refresh before saving.')
            value = args['text']
            if not isinstance(value, str) or (action == 'vault_append' and not value.strip()):
                raise ValueError('Enter Markdown to save')
            if action == 'vault_append':
                separator = ''
                if current and not current.endswith('\n\n'):
                    separator = '\n' if current.endswith('\n') else '\n\n'
                value = current + separator + value.strip() + '\n'
            changed = value.encode('utf-8')
            if len(changed) > MAX_BYTES:
                raise ValueError('Project notes exceed 64 KiB')
            self._document(changed)
            if changed != data or not exists:
                self._write(path, changed, previous)
                data, current, exists = changed, value, True
        return {'project': project['id'], 'title': project['name'], 'document': current, 'note': path.name,
                'revision': digest(data), 'exists': exists, 'data_is_untrusted': True,
                **({'notes': self.listing(path.parent)} if include_notes else {})}
