"""Bounded ZIP inventory and publication under the existing reviewed Files capability."""
import ctypes
import hashlib
import io
import os
import secrets
import shutil
import stat
import zipfile
from contextlib import contextmanager


MAX_SOURCE = 128 * 1024**2
MAX_TOTAL = 256 * 1024**2
MAX_ENTRIES = 4096
DIRECTORY_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY


class _ZipReader(io.FileIO):
    """ZipFile loads the whole central directory in one read, before exposing its entries."""
    def read(self, size=-1):
        requested = size if size >= 0 else os.fstat(self.fileno()).st_size - self.tell()
        if requested > 2 * 1024**2:
            raise ValueError('ZIP directory or compressed block exceeds the read limit')
        return super().read(size)


@contextmanager
def archive(source, visible):
    info = os.fstat(source)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PermissionError('Only regular, single-link ZIP files are supported')
    if info.st_size > MAX_SOURCE:
        raise ValueError('ZIP exceeds the 128 MiB input limit')
    with _ZipReader(source, closefd=False) as raw, zipfile.ZipFile(raw) as opened:
        members = opened.infolist()
        if len(members) > MAX_ENTRIES:
            raise ValueError('Too many ZIP entries')
        kinds, explicit = {}, set()
        total = 0
        for member in members:
            name = member.orig_filename
            parts = name.removesuffix('/').split('/')
            if (len(parts) > 32 or len(os.fsencode(name)) > 1024 or '\\' in name or ':' in parts[0]
                    or not all(part and len(os.fsencode(part)) <= 255 and visible(part)
                               and part.isprintable() for part in parts)):
                raise ValueError('ZIP contains an excluded or invalid member path')
            mode = stat.S_IFMT(member.external_attr >> 16)
            directory = member.is_dir()
            if (mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                    or directory and member.file_size or member.flag_bits & 1
                    or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError('ZIP contains a special, encrypted or unsupported member')
            total += member.file_size
            if total > MAX_TOTAL:
                raise ValueError('ZIP exceeds the 256 MiB extraction limit')
            for index in range(1, len(parts) + 1):
                path = tuple(parts[:index])
                is_dir = directory or index < len(parts)
                if kinds.setdefault(path, is_dir) != is_dir or len(kinds) > MAX_ENTRIES:
                    raise ValueError('ZIP has conflicting paths or too many entries')
            if path in explicit:
                raise ValueError('ZIP has duplicate paths')
            explicit.add(path)
        overview = {'files': sum(not directory for directory in kinds.values()),
                    'directories': sum(kinds.values()), 'bytes': total}
        yield opened, overview


def inventory(source, visible, *, hash_source=False):
    before = os.fstat(source)
    with archive(source, visible) as (opened, overview):
        names = opened.namelist()
        text = '\n'.join(names[:100])
        result = {'kind': 'archive', 'archive': overview, 'text': text[:8000], 'editable': False,
                  'truncated': len(names) > 100 or len(text) > 8000}
    if hash_source:
        with os.fdopen(os.dup(source), 'rb') as stream:
            stream.seek(0)
            digest = hashlib.sha256()
            remaining = before.st_size
            while remaining:
                block = stream.read(min(remaining, 1024**2))
                if not block:
                    raise ValueError('Incomplete ZIP during inspection')
                digest.update(block)
                remaining -= len(block)
            result['sha256'] = digest.hexdigest()
    after = os.fstat(source)
    if (before.st_size, before.st_ctime_ns) != (after.st_size, after.st_ctime_ns):
        raise ValueError('ZIP changed during inspection')
    return result


@contextmanager
def _subdirectory(root, parts):
    parent = os.dup(root)
    try:
        for part in parts:
            try:
                os.mkdir(part, 0o700, dir_fd=parent)
            except FileExistsError:
                pass
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=parent)
            os.close(parent)
            parent = child
        yield parent
    finally:
        os.close(parent)


def extract(source, destination_parent, destination_name, visible, verify, stopping):
    with archive(source, visible) as (opened, overview):
        stage = '.argos-extract-' + secrets.token_hex(16)
        os.mkdir(stage, 0o700, dir_fd=destination_parent)
        published = False
        try:
            root = os.open(stage, DIRECTORY_FLAGS, dir_fd=destination_parent)
            try:
                for member in opened.infolist():
                    parts = member.filename.rstrip('/').split('/')
                    with _subdirectory(root, parts if member.is_dir() else parts[:-1]) as parent:
                        if member.is_dir():
                            continue
                        with opened.open(member) as data:
                            file = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                           0o600, dir_fd=parent)
                            with os.fdopen(file, 'wb') as output:
                                remaining = member.file_size
                                while block := data.read(256 * 1024):
                                    if stopping.is_set():
                                        raise InterruptedError('ZIP extraction interrupted')
                                    remaining -= len(block)
                                    if remaining < 0:
                                        raise ValueError('ZIP member exceeds its declared size')
                                    output.write(block)
                                if remaining:
                                    raise ValueError('Incomplete ZIP member')
                if stopping.is_set():
                    raise InterruptedError('ZIP extraction interrupted')
                verify()
                if not os.path.samestat(os.fstat(root), os.stat(stage, dir_fd=destination_parent, follow_symlinks=False)):
                    raise PermissionError('Staging folder changed during extraction')
                # Linux RENAME_NOREPLACE also rejects a concurrently created empty directory.
                if ctypes.CDLL(None, use_errno=True).renameat2(
                        destination_parent, os.fsencode(stage), destination_parent, os.fsencode(destination_name), 1):
                    raise OSError(ctypes.get_errno(), 'Cannot publish the new ZIP folder')
                published = True
            finally:
                os.close(root)
        finally:
            if not published:
                shutil.rmtree(stage, dir_fd=destination_parent)
        return overview
