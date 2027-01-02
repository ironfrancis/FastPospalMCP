from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

LOGIN_HOST = "https://beta.pospal.cn"
DEFAULT_SCREEN_SIZE = "1920*1080"
SESSION_FILE = Path(".pospal_session.json")


class PospalAuthError(Exception):
    """登录或会话失效。"""


class PospalApiError(Exception):
    """API 返回业务错误。"""


class PospalOutcomeUnknown(PospalApiError):
    """提交后无法确认结果。写操作应先核对原记录。"""


# 只允许明确审核过的查询在遇到登录页时重试一次。
_RETRYABLE_QUERIES = frozenset({
    "/Product/FindProduct",
    "/Product/LoadProductSummary",
    "/Product/LoadProductsByPage",
    "/Report/LoadProductSaleDetailsSummary",
    "/Report/LoadProductSaleDetailsByPage",
    "/Dashboard/LoadBusinessSummary",
})


class PospalClient:
    """银豹云后台 Web API 客户端。"""

    def __init__(
        self,
        account: str,
        password: str,
        *,
        login_host: str = LOGIN_HOST,
        session_file: Path | None = SESSION_FILE,
    ) -> None:
        self.account = account
        self.password = password
        self.login_host = login_host.rstrip("/")
        self.session_file = session_file
        self.store_host: str | None = None
        self.user_id: int | None = None
        self._client = httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                ),
                "X-Requested-With": "XMLHttpRequest",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PospalClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def base_url(self) -> str:
        if not self.store_host:
            raise PospalAuthError("尚未登录，请先调用 login()")
        return self.store_host

    @property
    def area(self) -> str:
        """从 store_host 解析机房编号，如 beta47.pospal.cn → 47。"""
        if not self.store_host:
            raise PospalAuthError("尚未登录，请先调用 login()")
        match = re.search(r"(\d+)\.pospal\.cn", self.store_host)
        if not match:
            raise PospalApiError(f"无法从 store_host 解析 area: {self.store_host}")
        return match.group(1)

    @property
    def waimai_host(self) -> str:
        return f"https://waimai-api{self.area}.pospal.cn"

    def _cookie_snapshot(self) -> list[dict[str, str]]:
        snapshot: list[dict[str, str]] = []
        for cookie in self._client.cookies.jar:
            snapshot.append(
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain or ".pospal.cn",
                    "path": cookie.path or "/",
                }
            )
        return snapshot

    def _restore_cookies(self, cookies: object) -> None:
        self._client.cookies.clear()
        if isinstance(cookies, list):
            for item in cookies:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                value = item.get("value")
                if not name:
                    continue
                self._client.cookies.set(
                    name,
                    value,
                    domain=item.get("domain") or ".pospal.cn",
                    path=item.get("path") or "/",
                )
            return
        if isinstance(cookies, dict):
            for name, value in cookies.items():
                self._client.cookies.set(name, value, domain=".pospal.cn")

    def _save_session(self) -> None:
        if not self.session_file:
            return
        payload = {
            "account": self.account,
            "store_host": self.store_host,
            "user_id": self.user_id,
            "cookies": self._cookie_snapshot(),
        }
        self.session_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    def _load_session(self) -> bool:
        if not self.session_file or not self.session_file.exists():
            return False
        try:
            payload = json.loads(self.session_file.read_text())
        except json.JSONDecodeError:
            return False
        if payload.get("account") != self.account:
            return False
        self.store_host = payload.get("store_host")
        self.user_id = payload.get("user_id")
        self._restore_cookies(payload.get("cookies") or [])
        return bool(self.store_host)

    def login(self, *, force: bool = False) -> dict[str, Any]:
        """登录银豹云后台，建立跨子域会话。"""
        if not force and self._load_session():
            if self._probe_session():
                return {
                    "successed": True,
                    "store_host": self.store_host,
                    "user_id": self.user_id,
                    "from_cache": True,
                }

        self._client.get(f"{self.login_host}/account/signin")
        response = self._client.post(
            f"{self.login_host}/account/SignIn?noLog=",
            data={
                "userName": self.account,
                "password": self.password,
                "returnUrl": "",
                "screenSize": DEFAULT_SCREEN_SIZE,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
        result = response.json()
        if not result.get("successed"):
            raise PospalAuthError(result.get("msg") or "登录失败")

        redirect = result.get("msg", "")
        parsed = urlparse(redirect)
        self.store_host = f"{parsed.scheme}://{parsed.netloc}"

        home = self._client.get(f"{self.store_host}/Dashboard")
        match = re.search(r"var currentUserId\s*=\s*(\d+)", home.text)
        if match:
            self.user_id = int(match.group(1))
        else:
            match = re.search(r'userId="(\d+)"', home.text)
            if match:
                self.user_id = int(match.group(1))

        self._save_session()
        return {
            "successed": True,
            "store_host": self.store_host,
            "user_id": self.user_id,
            "from_cache": False,
        }

    def _probe_session(self) -> bool:
        if not self.store_host:
            return False
        try:
            response = self._client.post(
                f"{self.store_host}/Category/LoadCategoryDDLJson",
                data={"userId": self.user_id or ""},
                headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
            )
            data = response.json()
            return bool(data.get("successed"))
        except (httpx.HTTPError, json.JSONDecodeError):
            return False

    def ensure_login(self) -> None:
        if not self.store_host or not self._probe_session():
            self.login(force=True)

    def ajax_form(self, path: str, form: list[tuple[str, str]]) -> dict[str, Any]:
        """POST form-urlencoded，支持重复 key（如 userIds=1&userIds=2）。"""
        self.ensure_login()
        return self._ajax_post(path, urlencode(form, doseq=True))

    def ajax(self, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """调用云后台 AJAX 接口（POST form-urlencoded）。"""
        self.ensure_login()
        return self._ajax_post(path, data or {})

    def _ajax_post(self, path: str, payload: str | dict[str, Any]) -> dict[str, Any]:
        def send() -> httpx.Response:
            try:
                return self._client.post(
                    f"{self.base_url}{path}",
                    content=payload if isinstance(payload, str) else None,
                    data=payload if isinstance(payload, dict) else None,
                    headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                    follow_redirects=False,  # 307/308 可能再次提交 POST
                )
            except httpx.TransportError:
                raise PospalOutcomeUnknown("请求中断，结果未知，请先核对原记录") from None

        response = send()
        text = response.text.strip()
        if (path in _RETRYABLE_QUERIES and text.startswith("<")
                and ("website.account.login.js" in text or "/Account/Signin" in text)):
            self.login(force=True)
            response = send()
        if not response.is_success:
            raise PospalOutcomeUnknown(f"HTTP {response.status_code}，结果未知，请先核对原记录")
        try:
            return response.json()
        except (ValueError, UnicodeError):
            raise PospalOutcomeUnknown("响应不是有效 JSON，结果未知，请先核对原记录") from None

    def waimai_post(
        self,
        path: str,
        data: dict[str, Any] | None = None,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """调用外卖平台 API（POST JSON，复用登录 Cookie）。

        path 示例：/waimai/dish/mappingCount
        宿主：https://waimai-api{area}.pospal.cn
        """
        self.ensure_login()
        url = f"{self.waimai_host}{path}"
        response = self._client.post(
            url,
            params=params,
            json=data or {},
            headers={
                "Content-Type": "application/json;charset=UTF-8",
                "Accept": "application/json, text/plain, */*",
                "Origin": f"https://waimai-product-manage{self.area}.pospal.cn",
                "Referer": f"https://waimai-product-manage{self.area}.pospal.cn/",
            },
        )
        text = response.text.strip()
        if text.startswith("<"):
            if "website.account.login.js" in text or "/Account/Signin" in text:
                self.login(force=True)
                response = self._client.post(
                    url,
                    params=params,
                    json=data or {},
                    headers={
                        "Content-Type": "application/json;charset=UTF-8",
                        "Accept": "application/json, text/plain, */*",
                        "Origin": f"https://waimai-product-manage{self.area}.pospal.cn",
                        "Referer": f"https://waimai-product-manage{self.area}.pospal.cn/",
                    },
                )
                text = response.text.strip()
            if text.startswith("<"):
                raise PospalApiError(f"外卖 API 非 JSON 响应 ({response.status_code}): {text[:200]}")
        try:
            payload: Any = response.json()
        except json.JSONDecodeError as exc:
            raise PospalApiError(f"外卖 API JSON 解析失败: {text[:200]}") from exc
        # 部分接口会二次 JSON 编码成字符串
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                return {"status": "error", "messages": [payload], "errorCode": -1}
        if not isinstance(payload, dict):
            return {"status": "success", "result": payload, "errorCode": 0}
        return payload

    def get_store_name(self) -> str | None:
        """从 Dashboard 页面解析当前门店名称。"""
        if not self.store_host:
            return None
        try:
            response = self._client.get(f"{self.store_host}/Dashboard")
            match = re.search(r"yb-menu-storeAccount_header_title\">([^<]+)<", response.text)
            return match.group(1).strip() if match else None
        except httpx.HTTPError:
            return None

    def session_info(self) -> dict[str, Any]:
        logged_in = bool(self.store_host and self._probe_session())
        return {
            "account": self.account,
            "store_host": self.store_host,
            "store_name": self.get_store_name() if logged_in else None,
            "user_id": self.user_id,
            "logged_in": logged_in,
        }
