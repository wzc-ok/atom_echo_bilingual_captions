"""Provider credentials scoped to the current Windows user and this application."""

import sys
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CloudCredentials:
    api_key: str = field(default="", repr=False)
    workspace_id: str = ""


def _windows_api():
    if sys.platform == "win32":
        try:
            from win32ctypes.pywin32 import pywintypes, win32cred
        except ImportError:
            pass
        else:
            return win32cred, pywintypes.error
    raise OSError("Windows 凭据管理器不可用，可以取消记住并在本次使用")


def read_saved(backend):
    cred, api_error = _windows_api()
    try:
        record = cred.CredRead(f"OpenELAB/AtomTranslate/{backend}", cred.CRED_TYPE_GENERIC)
    except api_error as exc:
        if exc.winerror == 1168:  # ERROR_NOT_FOUND
            return None
        raise OSError(f"读取 Windows 凭据失败（{exc.winerror}）") from None
    if not record:
        return None
    try:
        return CloudCredentials(record["CredentialBlob"].decode("utf-16-le"), record["UserName"] or "")
    except (KeyError, UnicodeError):
        raise OSError("已保存的云端凭据无法读取") from None


def save_credentials(backend, values):
    """Replace a provider's key and workspace together, or delete that entry."""
    cred, api_error = _windows_api()
    target = f"OpenELAB/AtomTranslate/{backend}"
    try:
        if values is None:
            cred.CredDelete(target, cred.CRED_TYPE_GENERIC)
        else:
            cred.CredWrite({
                "TargetName": target,
                "Type": cred.CRED_TYPE_GENERIC,
                "Persist": cred.CRED_PERSIST_LOCAL_MACHINE,
                "UserName": values.workspace_id,
                "CredentialBlob": values.api_key,
            })
    except api_error as exc:
        if values is None and exc.winerror == 1168:
            return
        raise OSError(f"更新 Windows 凭据失败（{exc.winerror}）") from None
