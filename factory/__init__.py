import sys as _sys
from .config import TEMPLATES as _T

if str(_T) not in _sys.path:
    _sys.path.insert(0, str(_T))
