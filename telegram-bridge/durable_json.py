"""Small fail-closed storage for legacy ledgers while their readers coexist."""
from contextlib import contextmanager
from functools import wraps
import fcntl
import json
import os
import tempfile
import threading

_POSIX_ACL_XATTR='system.posix_acl_access'

_guard=threading.Lock()
_locks={}
_local=threading.local()

@contextmanager
def locked(path):
    path=os.path.realpath(path)
    with _guard: lock=_locks.setdefault(path,threading.RLock())
    with lock:
        active=getattr(_local,'active',set())
        if path in active:
            yield
            return
        with open(path+'.lock','a') as stream:
            os.chmod(path+'.lock',0o600)
            fcntl.flock(stream,fcntl.LOCK_EX)
            _local.active=active|{path}
            try: yield
            finally: _local.active=active

def transaction(path):
    def decorate(fn):
        @wraps(fn)
        def call(*args,**kwargs):
            with locked(path()): return fn(*args,**kwargs)
        return call
    return decorate

def read(path,default):
    try:
        with open(path,encoding='utf-8') as stream:
            result=json.load(stream,parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Неконечное число в реестре')))
    except FileNotFoundError:
        return default()
    if not isinstance(result,dict): raise ValueError('Некорректная структура реестра')
    return result

def restore_shared_read_mask(path):
    """Restore the POSIX ACL mask through the group-read mode bit.

    The file owner calls this during startup.  chmod updates the ACL mask while
    retaining named ACL entries, so configured readers become effective again.
    """
    try:
        current=os.stat(path,follow_symlinks=False).st_mode & 0o7777
    except FileNotFoundError:
        return False
    os.chmod(path,current | 0o040,follow_symlinks=False)
    return True

def save(path,data):
    # Serialization precedes replacement; invalid numeric values never replace
    # a valid financial history. The caller locks the entire read/modify/write.
    encoded=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)
    path=os.path.abspath(path)
    metadata=None
    try:
        stat_result=os.stat(path,follow_symlinks=False)
        try:
            acl=os.getxattr(path,_POSIX_ACL_XATTR,follow_symlinks=False)
        except OSError:
            acl=None
        metadata=(stat_result.st_mode & 0o7777,stat_result.st_gid,acl)
    except FileNotFoundError:
        pass
    fd,tmp=tempfile.mkstemp(prefix='.ledger-',dir=os.path.dirname(path))
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
        if metadata is not None:
            mode,gid,acl=metadata
            os.chmod(tmp,mode,follow_symlinks=False)
            if os.stat(tmp,follow_symlinks=False).st_gid != gid:
                os.chown(tmp,-1,gid,follow_symlinks=False)
            # chmod may recalculate the ACL mask, so restore the complete ACL last.
            if acl is not None:
                os.setxattr(tmp,_POSIX_ACL_XATTR,acl,follow_symlinks=False)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
