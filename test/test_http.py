"""The push over HTTP with a password, as with GitLab. The server is "git http-backend" on 127.0.0.1."""

import base64
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from support import REAL_GIT, CounterTestCase

JOB_TOKEN = 'job-token-SECRET-1111'
PROJECT_TOKEN = 'project-token-SECRET-2222'


class GitHandler(BaseHTTPRequestHandler):
    def log_message(self, *arguments):
        pass

    def do_GET(self):
        self.serve()

    def do_POST(self):
        self.serve()

    def serve(self):
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        header = self.headers.get('Authorization', '')
        login = base64.b64decode(header[6:]).decode() if header.startswith('Basic ') else ''

        if self.server.broken > 0:
            self.server.broken -= 1
            self.send_error(500)
            return

        if login not in self.server.logins:
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="git"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return

        user = login.split(':')[0]
        self.server.users.add(user)
        url = urlsplit(self.path)
        environment = {
            'GIT_PROJECT_ROOT': self.server.root,
            'GIT_HTTP_EXPORT_ALL': '1',
            'GIT_CONFIG_NOSYSTEM': '1',
            'HOME': self.server.root,
            'PATH_INFO': url.path,
            'QUERY_STRING': url.query,
            'REQUEST_METHOD': self.command,
            'REMOTE_USER': user,
            'CONTENT_TYPE': self.headers.get('Content-Type', ''),
            'CONTENT_LENGTH': str(len(body)),
            'HTTP_CONTENT_ENCODING': self.headers.get('Content-Encoding', ''),
            'GIT_PROTOCOL': self.headers.get('Git-Protocol', ''),
        }
        output = subprocess.run(
            [REAL_GIT, 'http-backend'], input=body, env=environment, stdout=subprocess.PIPE, check=True
        ).stdout
        head, content = output.split(b'\r\n\r\n', 1)
        headers = dict(line.split(': ', 1) for line in head.decode().split('\r\n'))

        self.send_response(int(headers.pop('Status', '200').split()[0]))

        for name, value in headers.items():
            self.send_header(name, value)

        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)


class HttpTest(CounterTestCase):
    def setUp(self):
        super().setUp()
        self.git('config', 'http.receivepack', 'true')
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), GitHandler)
        self.http.root = str(self.directory)
        self.http.logins = {'gitlab-ci-token:' + JOB_TOKEN, 'branch-counter:' + PROJECT_TOKEN}
        self.http.users = set()
        self.http.broken = 0
        thread = threading.Thread(target=self.http.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

        self.arguments = self.directory / 'arguments'
        self.shim('git', 'printf "%%s\\n" "$*" >> "%s"\nexec "%s" "$@"\n' % (self.arguments, REAL_GIT))

    def counter(self, **variables):
        variables.setdefault('CI_JOB_TOKEN', JOB_TOKEN)
        variables['CI_SERVER_URL'] = 'http://127.0.0.1:%d' % self.http.server_port
        result = self.run_counter(**variables)

        self.assertNotIn('SECRET', result.output)
        self.assertNotIn('SECRET', self.arguments.read_text())

        return result

    def test_it_pushes_with_the_job_token(self):
        self.assertEqual(self.counter().number, 1)
        self.assertEqual(self.counter().number, 2)
        self.assertEqual(self.http.users, {'gitlab-ci-token'})

    def test_a_project_access_token_wins_over_the_job_token(self):
        self.assertEqual(self.counter(BRANCH_COUNTER_TOKEN=PROJECT_TOKEN).number, 1)
        self.assertEqual(self.http.users, {'branch-counter'})

    def test_a_server_error_that_passes_is_retried(self):
        self.http.broken = 2

        self.assertEqual(self.counter().number, 1)

    def test_a_wrong_token_fails_without_showing_it(self):
        result = self.counter(CI_JOB_TOKEN='wrong-SECRET-3333')

        self.assertNotEqual(result.code, 0)
        self.assertIsNone(result.report)
        self.assertIn('Authentication failed', result.output)

    def test_a_password_inside_the_server_address_is_hidden(self):
        address = 'http://someone:wrong-SECRET-4444@127.0.0.1:%d' % self.http.server_port
        result = self.run_counter(CI_SERVER_URL=address, BRANCH_COUNTER_ATTEMPTS=1)

        self.assertNotEqual(result.code, 0)
        self.assertNotIn('SECRET', result.output)
