"""Exercise the external replay menu and packaging without any ROS hardware."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import yaml

import capture
from gravity_frame import measure_window
import offline_scan


def make_bag(folder, recorded=False):
    folder.mkdir()
    topics = dict(offline_scan.REQUIRED)
    if recorded:
        topics.update({'/Odometry': 'nav_msgs/msg/Odometry', '/cloud_registered': 'sensor_msgs/msg/PointCloud2'})
    meta = dict(storage_identifier='sqlite3', duration={'nanoseconds': 1_400_000_000},
                relative_file_paths=['bag.db3'], topics_with_message_count=[])
    with closing(sqlite3.connect(folder/'bag.db3')) as db:
        db.executescript('CREATE TABLE topics(id,name,type,serialization_format);'
                         'CREATE TABLE messages(id, topic_id);')
        for index, (name, kind) in enumerate(topics.items()):
            db.execute('INSERT INTO topics VALUES (?,?,?,"cdr")', (index, name, kind))
            db.execute('INSERT INTO messages VALUES (?,?)', (index, index))
            meta['topics_with_message_count'].append(dict(topic_metadata=dict(name=name, type=kind),
                                                          message_count=1))
        db.commit()
    (folder/'metadata.yaml').write_text(yaml.safe_dump(dict(rosbag2_bagfile_information=meta)))


class OfflineTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.bag = self.root/'测试'
        make_bag(self.bag)
        self.enterContext(patch.object(offline_scan, 'REGISTRY', self.root/'registry'))
        self.enterContext(patch.object(capture, 'SCANS', self.root/'live'))
        self.enterContext(patch.object(capture, 'REPLAYS', {}))
        self.enterContext(patch.object(capture, 'free_bytes', return_value=5 * 1024**3))
        self.enterContext(patch.dict(os.environ, ROS_DOMAIN_ID='75'))
        self.enterContext(patch.object(capture, 'wait_for', return_value=True))
        self.enterContext(patch.object(capture.time, 'sleep'))
        self.service = self.enterContext(patch.object(capture.subprocess, 'run'))
        self.standby = self.enterContext(patch.object(capture, 'stop_live_lidar'))
        self.children = []
        self.enterContext(patch.object(capture, 'child', side_effect=self.child))

    def child(self, folder, name, *command):
        self.children.append((name, os.environ['ROS_DOMAIN_ID'], command))
        if name == 'record':
            make_bag(folder/'bag', recorded=True)
        elif name == 'export':
            (folder/'map.pcd').write_bytes(b'fixture')
            (folder/'trajectory.csv').write_text('trajectory')
            (folder/'map-stats.json').write_text('{"frame":{"z_axis":"up"}}')
        elif name == 'grid' and '--finalize' in command:
            for item in capture.GRID_FILES:
                (folder/item).write_text('grid')
        proc = Mock(returncode=0)
        proc.poll.return_value = 0 if name == 'input' else None
        proc.wait.return_value = 0
        return proc

    def check_commands(self, domain):
        self.standby.assert_not_called()
        self.service.assert_called_once()
        self.assertIn('/rosbag2_player/resume', self.service.call_args.args[0])
        self.assertEqual({d for _, d, _ in self.children}, {domain})
        commands = {name: cmd for name, _, cmd in self.children}
        self.assertIn('fastlio_mapping', commands['slam'][0])
        self.assertIn('use_sim_time:=true', commands['slam'])
        self.assertEqual(commands['input'][:4], ('ros2', 'bag', 'play', str(self.bag)))
        self.assertEqual(commands['input'][-2:], capture.TOPICS[:2])
        self.assertIn('--level-to-gravity', commands['export'])
        self.assertIn('--finalize', commands['grid'])

    def test_menu_only_starts_valid_registrations(self):
        key = offline_scan.register(offline_scan.inspect_bag(self.bag, 1, '公开数据'))
        session = capture.Capture()
        self.assertEqual(session.replay_menu(), [dict(source=key, title='公开数据', seconds=1)])
        with self.assertRaises(ValueError):
            session.start(str(self.bag))
        with patch.object(capture, 'stop'):
            session.start(key)
            session.worker.join(5)
        self.assertEqual(session.public()['state'], 'ready')
        self.assertEqual(session.recordings()[0]['source'], key)
        self.assertTrue(any('--live' in cmd for name, _, cmd in self.children if name == 'grid'))
        self.check_commands('75')
        (self.bag/'bag.db3').unlink()
        self.assertEqual(session.replay_menu(), [])
        with self.assertRaises(ValueError):
            session.start(key)
        with self.assertRaises(ValueError):
            offline_scan.inspect_bag(self.bag)

    def test_isolated_run_and_archive(self):
        entry = offline_scan.inspect_bag(self.bag)
        self.assertEqual(entry['seconds'], 2)
        live = capture.SCANS
        with self.assertRaises(ValueError):
            offline_scan.run_offline(entry, live)
        with patch.object(capture, 'stop'):
            path = offline_scan.run_offline(entry, self.root/'isolated')
        self.assertFalse(live.exists())
        self.assertFalse(any('--live' in cmd for _, _, cmd in self.children))
        self.check_commands('76')
        with ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), {'bag/bag.db3', 'bag/metadata.yaml', 'scan.json',
                                                       'map.pcd', 'trajectory.csv', *capture.GRID_FILES})
            self.assertEqual(json.loads(archive.read('scan.json'))['source'], 'offline')

    def test_incomplete_message_set(self):
        with closing(sqlite3.connect(self.bag/'bag.db3')) as db:
            db.execute('DELETE FROM messages WHERE topic_id=0')
            db.commit()
        with self.assertRaisesRegex(ValueError, '消息数'):
            offline_scan.inspect_bag(self.bag)

    def test_g_and_si_are_equivalent(self):
        poses = np.array([[i/10, 0, 0, 0, 0, 0, 0, 1] for i in range(10)])
        for acceleration in (1., 9.80665):
            imu = [(i/100, 0, acceleration, 0, 0, 0, 0) for i in range(80)]
            quiet = []
            measure_window(imu, poses, quiet, [])
            np.testing.assert_allclose(quiet, [[0., 9.80665, 0.]])


if __name__ == '__main__':
    unittest.main()
