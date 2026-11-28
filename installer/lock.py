"""One installation writer or running agent per installation."""
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive(root):
    import msvcrt
    from os import SEEK_SET
    path = Path(root)/'.install'
    if path.is_symlink() or path.is_junction():
        raise ValueError('Refusing linked installer storage.')
    path.mkdir(exist_ok=True)
    lock = path/'agent.lock'
    if lock.is_symlink() or lock.is_junction():
        raise ValueError('Refusing linked installation lock.')
    with lock.open('a+b') as f:
        f.seek(0,SEEK_SET)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as e:
            raise RuntimeError('Agent or another installer is using this installation. Stop it and retry.') from e
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
