import hmac
import json
import os
import sqlite3
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from .settings import QUERY_ROUTE
from .storage import CHANNELS, Fault, canonical, record
from .boarding_rules.contracts import Reader


ACTIONS = ('stage', 'publish', 'cancel', 'rollback')
ROUTES = ('GET /healthz', 'GET /routes', 'GET /api/editions', 'GET /api/receipt/{id}',
          f'POST {QUERY_ROUTE}', *(f'POST /api/changes/{action}' for action in ACTIONS))


class HttpService:
    def __init__(self, desk, operator='', identities=None):
        self.desk = desk
        self.operator = operator
        self.identities = {token: Reader.decode(record(profile)) for token, profile in (identities or {}).items()}

    def reader(self, credential):
        if not credential:
            return Reader()
        scheme, _, token = credential.partition(' ')
        if scheme.casefold() != 'bearer' or not token:
            raise Fault('BAD_CREDENTIAL', '请求需要可识别的访问凭据', 401)
        for key, reader in self.identities.items():
            if hmac.compare_digest(key.encode(), token.encode()):
                return reader
        raise Fault('BAD_CREDENTIAL', '请求需要可识别的访问凭据', 401)

    def operate(self, credential):
        if not self.operator or not hmac.compare_digest(credential.encode(), ('Bearer ' + self.operator).encode()):
            raise Fault('OPERATOR_REQUIRED', '变更接口需要操作员凭据', 403)

    def dispatch(self, method, path, body=None, credential=''):
        url = urlsplit(path)
        route = url.path
        if method == 'GET':
            if route == '/healthz':
                revisions = self.desk.editions()
                return {'status': 'ok' if all(revisions.values()) else 'empty', 'service': 'cycleferry'}
            if route == '/routes':
                return {'routes': ROUTES}
            if route == '/api/editions':
                name = parse_qs(url.query).get('channel', [None])[0]
                return self.desk.editions(name)
            if route.startswith('/api/receipt/'):
                return self.desk.receipt(unquote(route.removeprefix('/api/receipt/')), self.reader(credential))
        if method == 'POST':
            if route == QUERY_ROUTE:
                return self.desk.query(body, self.reader(credential))
            if route.startswith('/api/changes/') and (action := route.removeprefix('/api/changes/')) in ACTIONS:
                self.operate(credential)
                return self.desk.apply(action, body)
        raise Fault('NO_ROUTE', '请求路径或方法未登记', 404)


def serve(desk, host, port, stop=None):
    raw_identities = os.environ.get('SERVICE_READERS') or '{}'
    try:
        identities = record(json.loads(raw_identities))
    except (ValueError, TypeError) as error:
        raise Fault('BAD_ACCESS_SETTINGS', 'SERVICE_READERS 必须是访问凭据到身份的 JSON 对象') from error
    adapter = HttpService(desk, os.environ.get('SERVICE_OPERATOR_KEY', ''), identities)

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, result):
            raw = canonical(result).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(raw)

        def run_route(self):
            try:
                body = self.get_body() if self.command == 'POST' else None
                result = adapter.dispatch(self.command, self.path, body, self.headers.get('Authorization', ''))
                self.respond(HTTPStatus.OK, result)
            except Fault as error:
                self.respond(error.status, {'error': error.reason, 'message': str(error)})
            except sqlite3.OperationalError as error:
                self.log_error('SQLite operation failed: %s', type(error).__name__)
                self.respond(503, {'error': 'STORE_BUSY', 'message': '本地登记册暂不可写，请重试'})
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def get_body(self):
            declared = self.headers.get('Content-Length', '0')
            if not declared.isdecimal() or len(declared) > 8:
                raise Fault('BAD_LENGTH', '请求大小无效', 400)
            length = int(declared)
            if not 1 <= length <= 1048576:
                raise Fault('BAD_LENGTH', '请求应包含不超过 1 MiB 的 JSON 对象', 413)
            if self.headers.get_content_type() != 'application/json':
                raise Fault('BAD_CONTENT_TYPE', '请求应使用 application/json', 415)
            try:
                return record(json.loads(self.rfile.read(length)))
            except (ValueError, UnicodeError) as error:
                raise Fault('INVALID_JSON', '请求体不是有效 JSON 对象', 400) from error

        do_GET = run_route
        do_POST = run_route

    with ThreadingHTTPServer((host, port), Handler) as server:
        print(f'cycleferry listening at {server.server_address[0]}:{server.server_address[1]}', flush=True)
        server.serve_forever()
