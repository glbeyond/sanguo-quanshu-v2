"""按文件内容缓存 YAML 解析结果；返回独立副本，避免调用方之间互相影响。"""
import collections
import pickle
import threading
import yaml

_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
_LOCK = threading.Lock()
_CACHE = collections.OrderedDict()
_SIZE = 0
_MAX_SIZE = 160 * 1024 * 1024
_MAX_ITEMS = 4096


def loads(text):
    global _SIZE
    with _LOCK:
        cached = _CACHE.get(text)
        if cached is not None:
            _CACHE.move_to_end(text)
    if cached is not None:
        return pickle.loads(cached[0])
    data = yaml.load(text, Loader=_LOADER)
    packed = pickle.dumps(data, protocol=pickle.HIGHEST_PROTOCOL)
    size = len(packed) + len(text) * 2
    if size <= _MAX_SIZE:
        with _LOCK:
            if text not in _CACHE:
                _CACHE[text] = (packed, size)
                _SIZE += size
            while _CACHE and (_SIZE > _MAX_SIZE or len(_CACHE) > _MAX_ITEMS):
                _, old = _CACHE.popitem(last=False)
                _SIZE -= old[1]
    return data
