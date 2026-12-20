"""Normal BourseView/Mofid sign-in with credentials held outside the repository."""

import ctypes
import os
import threading
from ctypes import wintypes
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests


CREDENTIAL_TARGET = "StockDashboard/BourseView"
LOGIN_URL = "https://bv.emofid.com/gateway/auth/mofid/login"


class BourseViewAuthError(RuntimeError):
    pass


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def _credential_api():
    if os.name != "nt":
        raise BourseViewAuthError("برای دریافت گزارش تفصیلی، اطلاعات ورود بورس‌ویو را در محیط برنامه تنظیم کنید.")
    api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_Credential))]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    return api


def read_bourseview_credentials():
    username, password = os.environ.get("BOURSEVIEW_USERNAME"), os.environ.get("BOURSEVIEW_PASSWORD")
    if username and password:
        return username, password
    api = _credential_api()
    pointer = ctypes.POINTER(_Credential)()
    if not api.CredReadW(CREDENTIAL_TARGET, 1, 0, ctypes.byref(pointer)):
        raise BourseViewAuthError("دسترسی گزارش تفصیلی بورس‌ویو تنظیم نشده است؛ اطلاعات ورود را در Credential Manager یا متغیرهای محیطی تنظیم کنید.")
    try:
        item = pointer.contents
        return item.UserName, ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-8")
    finally:
        api.CredFree(pointer)


def store_bourseview_credentials(username, password):
    """Store only in the current Windows user's protected credential vault."""
    if not username or not password:
        raise ValueError("Both account fields are required")
    api = _credential_api()
    blob = password.encode("utf-8")
    buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    item = _Credential(Type=1, TargetName=CREDENTIAL_TARGET, UserName=username,
                       CredentialBlobSize=len(blob), CredentialBlob=buffer, Persist=2)
    if not api.CredWriteW(ctypes.byref(item), 0):
        raise BourseViewAuthError("ذخیرهٔ امن دسترسی بورس‌ویو در ویندوز ناموفق بود.")


class _Forms(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.current = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.current = {"action": attrs.get("action", ""), "inputs": {}, "has_password": False}
            self.forms.append(self.current)
        elif tag == "input" and self.current is not None:
            if attrs.get("type", "").lower() == "password":
                self.current["has_password"] = True
            if attrs.get("name"):
                self.current["inputs"][attrs["name"]] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


def _safe_action(action, base, expected_host, expected_path):
    url = urljoin(base, action)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != expected_host or parts.path.lower() != expected_path.lower():
        raise BourseViewAuthError("آدرس ورود بورس‌ویو تغییر کرده است؛ اتصال حساب نیاز به بررسی دارد.")
    return url


class BourseViewAuth:
    def __init__(self, credentials=read_bourseview_credentials):
        self.credentials = credentials
        self.lock = threading.Lock()
        self.cookies = None

    def ensure(self, session, force=False):
        with self.lock:
            if self.cookies is None or force:
                username, password = self.credentials()
                try:
                    response = session.get(LOGIN_URL, params={"returnUrl": "https://bv.emofid.com/"}, timeout=(5, 20))
                    response.raise_for_status()
                    form = next((form for form in _Forms(response.text).forms if form["has_password"]), None)
                    if not form or not form["inputs"].get("__RequestVerificationToken"):
                        raise BourseViewAuthError("ورود بورس‌ویو به تأیید کاربر نیاز دارد.")
                    action = _safe_action(form["action"], response.url, "login.emofid.com", "/Login")
                    values = {**form["inputs"], "Username": username, "Password": password}
                    response = session.post(action, data=values, timeout=(5, 20))
                    response.raise_for_status()
                    forms = _Forms(response.text).forms
                    callback = next((form for form in forms if "code" in form["inputs"] and "state" in form["inputs"]), None)
                    if not callback:
                        raise BourseViewAuthError("ورود بورس‌ویو ناموفق بود یا به تأیید کاربر نیاز دارد.")
                    action = _safe_action(callback["action"], response.url, "bv.emofid.com", "/gateway/auth/mofid/callback")
                    response = session.post(action, data=callback["inputs"], timeout=(5, 20))
                    response.raise_for_status()
                    self.cookies = session.cookies.copy()
                except requests.RequestException:
                    raise BourseViewAuthError("ارتباط با سرویس ورود بورس‌ویو برقرار نشد.") from None
            session.cookies.update(self.cookies)
