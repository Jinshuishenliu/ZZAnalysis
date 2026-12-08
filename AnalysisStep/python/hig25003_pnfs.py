import os
import re
import getpass


USER_PNFS = os.environ.get("HIG25003_PNFS_USER_ROOT", "/pnfs/iihe/cms/store/user/" + getpass.getuser()).rstrip("/") + "/"
CJLST_PNFS = USER_PNFS + "CJLST_HIG25003/"
_LEGACY = re.compile(
    r"^(?:(?:root|davs|https?|srm)://[^/]+/+|file:/+|/)"
    r"(?:dcache_mnt/dcache/)?(?:pnfs/iihe/cms/)?store/user/[^/]+/"
    r"(?P<campaign>cjlst_hig25003_[A-Za-z0-9_*?\[\]-]+)(?=/|[?#]|$)"
)


def pnfs_path(path):
    if hasattr(path, "__fspath__"):
        path = path.__fspath__()
    match = _LEGACY.match(path)
    if not match:
        return path
    campaign = match.start("campaign")
    return path[:campaign] + "CJLST_HIG25003/" + path[campaign:]


def storage_realpath(path):
    return os.path.realpath(pnfs_path(os.path.realpath(pnfs_path(path))))


def pinned_path_value(records, path):
    normalized = storage_realpath(path)
    values = [value for original, value in records.items() if storage_realpath(original) == normalized]
    if len(values) != 1:
        raise ValueError("Expected one pinned record for " + path)
    return values[0]
