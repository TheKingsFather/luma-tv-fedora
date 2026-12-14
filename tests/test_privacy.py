import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.request import urlopen

from backend import Client
from media_network import MediaRelay
from network import Network, endpoint


def response(status, address, headers=None, body=b''):
    result = Mock(status_code=status, url=address, headers=headers or {})
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.iter_content.side_effect = lambda size: iter(lambda data=BytesIO(body): data.read(size), b'')
    return result


class PrivacyTests(unittest.TestCase):
    def test_post_redirect_is_not_replayed_and_https_downgrade_is_blocked(self):
        redirect = response(307, 'https://first.test/a', {'Location': 'http://second.test/a'})
        transport = Mock(return_value=redirect)
        network = Network(transport)
        for options in ({'body': {'authKey': 'private'}}, {}):
            with self.assertRaises(ValueError):
                network.open(redirect.url, **options)
        self.assertEqual(transport.call_count, 2)
        self.assertIsNone(endpoint('https://user:secret@example.org/a'))
        self.assertIsNone(endpoint('https://host.test\\@other.test/a'))

    def test_observation_is_bounded_and_clearable(self):
        network = Network()
        network.observe(True)
        for i in range(45):
            network.contact(('https', f'{i}.test', 443))
        self.assertEqual(network.observed(), (True, [f'{i}.test' for i in range(32)]))
        network.observe(False)
        self.assertEqual(network.observed(), (False, []))

    def test_range_playlist_routing_and_origin_scoped_headers(self):
        first = 'https://first.test/start.m3u8'
        playlist = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="https://key.test/key"\nsegment.ts\n'
        stream = {'url': first, 'behaviorHints': {'proxyHeaders': {'request': {'Authorization': 'source-token', 'Host': 'wrong'}}}}
        redirected = 'https://cdn.test/video/manifest.m3u8'
        transport = Mock(side_effect=[response(302, first, {'Location': redirected}),
                                     response(200, redirected, body=playlist),
                                     response(206, 'https://cdn.test/video/segment.ts',
                                              {'Accept-Ranges': 'bytes', 'Content-Range': 'bytes 0-3/4', 'Content-Length': '4'}, b'data')])
        relay = MediaRelay(stream, network=Network(transport))
        try:
            with urlopen(relay.url, timeout=4) as result:
                lines = result.read().decode().splitlines()
            self.assertIn(relay.base, lines[1]);self.assertTrue(lines[2].endswith('/video/segment.ts'))
            from urllib.request import Request
            with urlopen(Request(lines[2], headers={'Range': 'bytes=0-3'}), timeout=4) as result:
                self.assertEqual(result.read(), b'data')
                self.assertEqual(result.status, 206)
            calls = [call.kwargs['headers'] for call in transport.call_args_list]
            self.assertEqual(calls[0]['Authorization'], 'source-token')
            self.assertNotIn('Host', calls[0])
            self.assertNotIn('Authorization', calls[1])
            self.assertNotIn('Authorization', calls[2])
            self.assertEqual(calls[2]['Range'], 'bytes=0-3')
        finally:
            relay.close()

    def test_private_viewing_leaves_watch_history_and_library_actions_independent(self):
        client = Client(vault=Mock())
        client.state['key'] = 'fixture'
        client.private_viewing = True
        with patch.object(client, 'api') as api:
            client.progress({'id': 'tt123456'}, 'tt123456', 30, 120, 15)
            self.assertEqual(client.state['library'], {})
            api.assert_not_called()
            self.assertTrue(client.toggle({'id': 'tt123456'}))
            api.assert_called_once()
        client.pool.shutdown()
