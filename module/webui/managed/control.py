"""Kernel-bound identities and private Unix endpoint receipts for owned ALAS."""
import json
import os
import socket
import stat
import struct
import subprocess
import sys
import uuid
from pathlib import Path


def private(path, kind):
    info = path.lstat()
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('control path violates ownership or permissions')
    return info


def read_private(path):
    private(path, stat.S_ISREG)
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding='utf-8') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('control receipt is not private')
        return json.load(stream)


def write_private(path, fields):
    temporary = path.with_name('.control-' + uuid.uuid4().hex)
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(fields, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(str(temporary), str(path))
        fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary.exists():
            temporary.unlink()


def identity(pid):
    if type(pid) is not int or pid <= 1:
        raise ValueError('invalid kernel process identity')
    env = dict(os.environ, LC_ALL='C')
    result = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'uid=', '-o', 'lstart='],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=3, env=env, encoding='utf-8')
    parts = result.stdout.strip().split(None, 1)
    if result.returncode or len(parts) != 2:
        raise ProcessLookupError('process identity is unavailable')
    return {'pid': pid, 'uid': int(parts[0]), 'start': parts[1]}


def peer(stream):
    if sys.platform == 'darwin':
        pid, = struct.unpack('=i', stream.getsockopt(0, 2, 4))  # LOCAL_PEERPID
        _, uid = struct.unpack_from('=II', stream.getsockopt(0, 1, 256))  # LOCAL_PEERCRED
    elif sys.platform.startswith('linux'):
        pid, uid, _ = struct.unpack('=iii', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    else:
        raise ValueError('kernel Unix peer identity is unavailable on this platform')
    actual = identity(pid)
    if uid != actual['uid'] or uid != os.getuid():
        raise ValueError('control peer has unexpected UID')
    return actual


def endpoint(config):
    root = Path(config['root'])
    if (not root.is_absolute() or root.resolve() != root or
            root.parent != Path('/tmp').resolve() or not root.name.startswith('ag-')):
        raise ValueError('control endpoint is outside its socket directory')
    private(root, stat.S_ISDIR)
    return root / 's'
