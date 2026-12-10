"""Exercise the phone's full download, pause and resume against the real HTTP handler."""
from hashlib import sha256
from http.client import HTTPConnection, IncompleteRead
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

import capture


class ArchiveDownloadTest(unittest.TestCase):
    scan_id = '20261208-161303-a1ad75'
    archive = bytes(range(251)) * 1800  # Multiple server transfer chunks.

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(capture, 'SCANS', Path(folder)))
        scan = Path(folder) / self.scan_id
        scan.mkdir()
        (scan/'scan.zip').write_bytes(self.archive)
        self.digest = sha256(self.archive).hexdigest()
        self.etag = f'"{self.digest}"'
        self.state = scan/'session.json'
        self.state.write_text(json.dumps({'id': self.scan_id, 'state': 'ready',
                                          'sha256': self.digest, 'size': len(self.archive)}))
        self.server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), capture.Handler))
        self.allowed = Mock(return_value=True)
        self.server.capture = Mock(transfer_allowed=self.allowed)
        worker = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, headers=None):
        conn = HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request('GET', '/download/' + self.scan_id, headers={'X-T100-App': 'scan', **(headers or {})})
        return conn.getresponse()

    def test_resume_after_active_recording(self):
        self.allowed.side_effect = [True, True, False]  # Open and send one chunk before capture starts.
        first = self.request()
        self.assertEqual(first.status, 200)
        self.assertEqual(first.getheader('ETag'), self.etag)
        with self.assertRaises(IncompleteRead) as stopped:
            first.read()
        prefix = stopped.exception.partial
        self.assertEqual(len(prefix), 128*1024)
        headers = {'Range': f'bytes={len(prefix)}-', 'If-Range': self.etag}
        self.allowed.side_effect = None
        self.allowed.return_value = False
        self.assertEqual(self.request(headers).status, 409)
        self.allowed.return_value = True
        resumed = self.request(headers)
        self.assertEqual(resumed.status, 206)
        self.assertEqual(resumed.getheader('ETag'), self.etag)
        self.assertEqual(resumed.getheader('Content-Range'),
                         f'bytes {len(prefix)}-{len(self.archive)-1}/{len(self.archive)}')
        self.assertEqual(int(resumed.getheader('Content-Length')), len(self.archive)-len(prefix))
        self.assertEqual(sha256(prefix+resumed.read()).hexdigest(), self.digest)

    def test_bounded_suffix_and_unsatisfiable_ranges(self):
        for spec, expected in [('bytes=15-90', self.archive[15:91]), ('bytes=-16', self.archive[-16:]),
                               (f'bytes={len(self.archive)-1}-{len(self.archive)+9}', self.archive[-1:])]:
            with self.subTest(spec=spec):
                res = self.request({'Range': spec})
                self.assertEqual(res.status, 206)
                self.assertEqual(res.read(), expected)
        for spec in [f'bytes={len(self.archive)}-', 'bytes=5-4', 'bytes=-0']:
            with self.subTest(spec=spec):
                res = self.request({'Range': spec})
                self.assertEqual(res.status, 416)
                self.assertEqual(res.getheader('Content-Range'), f'bytes */{len(self.archive)}')
                self.assertEqual(res.read(), b'')

    def test_old_clients_and_changed_or_absent_validators(self):
        for headers in [{}, {'Range': 'bytes=16-', 'If-Range': '"another-archive"'}]:
            res = self.request(headers)
            self.assertEqual(res.status, 200)
            self.assertIsNone(res.getheader('Content-Range'))
            self.assertEqual(res.getheader('Accept-Ranges'), 'bytes')
            self.assertEqual(res.read(), self.archive)
        self.state.unlink()
        res = self.request({'Range': 'bytes=16-', 'If-Range': self.etag})
        self.assertEqual(res.status, 200)
        self.assertIsNone(res.getheader('ETag'))
        self.assertEqual(res.read(), self.archive)
