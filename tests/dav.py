from html import escape
from urllib.parse import quote

import httpx

DATE = "Sun, 13 Dec 2026 12:00:00 GMT"


def item(path, value, tag):
    kind = "<d:collection/>" if value is None else ""
    size = len(value or b"")
    return f"""<d:response><d:href>{escape(quote(path))}</d:href>
    <d:propstat><d:prop><d:resourcetype>{kind}</d:resourcetype>
    <d:getcontentlength>{size}</d:getcontentlength>
    <d:getetag>{escape(tag)}</d:getetag>
    <d:getlastmodified>{DATE}</d:getlastmodified></d:prop>
    <d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"""


class Dav:
    root = "/home/documents"

    def __init__(self):
        self.tree = {"": None, "/a.txt": b"hello", "/sub": None, "/sub/b": b"world"}
        self.tags = {}
        self.requests = []
        self.interceptor = None

    def handle(self, request):
        self.requests.append(request)
        assert request.method in {"PROPFIND", "HEAD", "GET"}
        assert request.url.host == "nas.test"
        if self.interceptor:
            response = self.interceptor(request)
            if response is not None:
                return response
        assert request.url.path.startswith(self.root)
        path = request.url.path[len(self.root) :].rstrip("/")
        if path not in self.tree:
            return httpx.Response(404)
        if request.method == "PROPFIND":
            result = '<d:multistatus xmlns:d="DAV:">'
            for key, value in self.tree.items():
                if key == path or (
                    request.headers["depth"] == "1" and key and key.rpartition("/")[0] == path
                ):
                    result += item(self.root + key, value, self.tags.get(key, '"rev1"'))
            return httpx.Response(207, content=(result + "</d:multistatus>").encode())
        body = self.tree[path]
        tag = self.tags.get(path, '"rev1"')
        headers = {"ETag": tag, "Content-Length": str(len(body)), "Last-Modified": DATE}
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers)
        if request.headers["if-match"] != tag:
            return httpx.Response(412)
        return httpx.Response(200, headers=headers, content=body)

    @property
    def gets(self):
        return [r for r in self.requests if r.method == "GET"]
