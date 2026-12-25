"""COS XML v5 for object HEAD/PUT. Anonymous reads use the TV's public URL."""
import base64
import hashlib
import hmac
from http.client import HTTPException
import os
import re
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

IMMUTABLE = "public, max-age=31536000, immutable"
SHORT = "public, max-age=300"


def retry_transient(operation, attempts=3):
    # URLError (including HTTPError) and TimeoutError are OSError subclasses.
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except (OSError, HTTPException) as exc:
            if attempt == attempts or (isinstance(exc, HTTPError) and
                                       exc.code not in (408, 429) and not 500 <= exc.code < 600):
                raise
            time.sleep(attempt)


def authorization(method, key, headers, secret_id, secret_key, now):
    """https://cloud.tencent.com/document/product/436/7778 (no query parameters)."""
    def mac(secret, message):
        return hmac.new(secret.encode(), message.encode(), hashlib.sha1).hexdigest()

    period = f"{now - 60};{now + 900}"
    names = sorted(headers)
    canonical = "&".join(f"{k}={quote(headers[k], safe='')}" for k in names)
    # Sign the decoded UTF-8 path, encode exactly once on the wire.
    request = f"{method.lower()}\n/{key}\n\n{canonical}\n"
    to_sign = f"sha1\n{period}\n{hashlib.sha1(request.encode()).hexdigest()}\n"
    signature = mac(mac(secret_key, period), to_sign)
    return (f"q-sign-algorithm=sha1&q-ak={secret_id}&q-sign-time={period}&q-key-time={period}"
            f"&q-header-list={';'.join(names)}&q-url-param-list=&q-signature={signature}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("COS 请求不允许重定向")


class Cos:
    @classmethod
    def from_env(cls):
        def get(name):
            return os.getenv("TENCENT_COS_" + name, "").strip()

        sid, secret, bucket = get("SECRET_ID"), get("SECRET_KEY"), get("BUCKET")
        if not all((sid, secret, bucket)):
            return None
        region = get("REGION") or "ap-guangzhou"
        if not all(re.fullmatch("[a-z0-9-]+", part) for part in (bucket, region)):
            raise ValueError("COS 桶名或区域格式错误")
        host = f"{bucket}.cos.{region}.myqcloud.com"
        base = get("BASE_URL").rstrip("/") or "https://" + host
        url = urlsplit(base)
        if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
            raise ValueError("COS 公网地址必须是 HTTPS 基础地址")
        return cls(host, base, sid, secret)

    def __init__(self, host, base, sid, secret):
        self.host, self.base = host, base
        self._sid, self._secret = sid, secret
        self.open = build_opener(NoRedirect()).open

    def request(self, method, key, body=None, cache=None):
        headers = {"host": self.host}
        if body is not None:
            mime = {"js": "application/javascript", "json": "application/json", "py": "text/plain"}
            headers.update({"cache-control": cache,
                            "content-type": mime.get(key.rsplit(".", 1)[-1], "application/octet-stream"),
                            "content-md5": base64.b64encode(hashlib.md5(body).digest()).decode()})

        def send():
            auth = authorization(method, key, headers, self._sid, self._secret, int(time.time()))
            req = Request(f"https://{self.host}/{quote(key)}", data=body, method=method, headers=headers)
            req.add_header("Authorization", auth)
            with self.open(req, timeout=120 if method == "PUT" else 60) as response:
                if response.status != 200:
                    raise ValueError(f"COS {method} 失败 {key}")
                return int(response.headers.get("Content-Length", -1))

        try:
            return retry_transient(send)
        except (OSError, HTTPException) as exc:
            if method != "PUT":
                raise
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            raise OSError(f"COS PUT 失败 {key}: {reason}") from None

    def publish(self, assets, configs):
        uploaded = 0
        for key, body in assets.items():
            try:
                if self.request("HEAD", key) == len(body):
                    continue
            except HTTPError as exc:
                if exc.code != 404:
                    raise
            self.request("PUT", key, body, IMMUTABLE)
            uploaded += 1

        def verify(key, body):
            with self.open(f"{self.base}/{quote(key)}", timeout=60) as response:
                if response.status != 200 or response.read(len(body) + 1) != body:
                    raise ValueError(f"COS 公网内容或大小不符 {key}")
        for key, body in assets.items():
            retry_transient(lambda: verify(key, body))
        # Switch the main subscription last, after every immutable object is public.
        for key in sorted(configs, key=lambda name: name == "tvbox_config.json"):
            self.request("PUT", key, configs[key], SHORT)
        return {"uploaded": uploaded, "verified": len(assets), "configs": len(configs)}
