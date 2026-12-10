import concurrent.futures
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

from app import create_server


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(self.temp) / 'test.sqlite3'
        self.start()
        code, note = self.call('POST', '/api/notes')
        self.assertEqual(code, 201)
        self.path = '/api/notes/' + note['id']

    def start(self):
        self.server = create_server(self.db)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def tearDown(self):
        self.stop()

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None,
                         {'Content-Type': 'application/json'})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def watch(self, name, session, cursor=''):
        query = urlencode({'name': name, 'session': session * 32, 'cursor': cursor})
        return self.call('GET', self.path + '/watch?' + query)

    def save(self, text, revision):
        return self.call('PUT', self.path, {'body': text, 'revision': revision})

    def test_conflicts_idempotence_and_restart(self):
        self.assertEqual(self.save('First draft', 0), (200, {'body': 'First draft', 'revision': 1}))
        self.assertEqual(self.save('First draft', 0)[0], 200)
        self.assertEqual(self.save('Other draft', 0), (409, {'body': 'First draft', 'revision': 1}))
        self.stop()
        self.start()
        self.assertEqual(self.call('GET', self.path), (200, {'body': 'First draft', 'revision': 1}))

    def test_presence_and_live_update(self):
        self.watch('Alex', 'a')
        code, snapshot = self.watch('Sam', 'b')
        self.assertEqual(code, 200)
        self.assertEqual(snapshot['peers'], ['Alex'])
        with concurrent.futures.ThreadPoolExecutor() as pool:
            pending = pool.submit(self.watch, 'Sam', 'b', snapshot['cursor'])
            self.assertEqual(self.save('Hello, Sam!', 0)[0], 200)
            code, updated = pending.result(timeout=4)
        self.assertEqual(code, 200)
        self.assertEqual(updated['body'], 'Hello, Sam!')
        self.assertEqual(updated['revision'], 1)
        self.assertEqual(updated['peers'], ['Alex'])

    def test_conflicting_concurrent_writes_do_not_overwrite(self):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = list(pool.map(lambda body: self.save(body, 0), ['Alex edit', 'Sam edit']))
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(results[0][1]['revision'], 1)

    def test_invalid_inputs_and_isolation(self):
        self.assertEqual(self.save('body', True)[0], 400)
        self.assertEqual(self.save('x' * 24001, 0)[0], 400)
        self.assertEqual(self.watch('Alex', 'x!')[0], 400)
        self.assertEqual(self.call('GET', '/api/notes/' + 'z' * 24)[0], 404)
        _, other = self.call('POST', '/api/notes')
        self.save('private text', 0)
        self.assertEqual(self.call('GET', '/api/notes/' + other['id'])[1]['body'], '')


if __name__ == '__main__':
    unittest.main()
