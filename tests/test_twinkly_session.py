from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
from tinkly import client
from tinkly.client import TWINKLY_API_PREFIX, TwinklyClient, TwinklyResponse
from tinkly.discovery import DiscoveredDevice

from lyte import animation
from lyte.animations.colors import solid_rgb_frame
from lyte.retry import RetryConfig
from lyte.twinkly import realtime, session
from lyte.twinkly.track import TwinklyTrack


class SessionTests(unittest.TestCase):
    def test_twinkly_request_label_includes_method_path_and_host(self) -> None:
        self.assertEqual(
            session.twinkly_request_label('get', 'fw/version', '192.168.1.23'),
            f'GET {TWINKLY_API_PREFIX}/fw/version on 192.168.1.23',
        )

    def test_set_mac_from_gestalt_updates_client(self) -> None:
        client = TwinklyClient(host='192.168.1.23')

        result = session.set_mac_from_gestalt(client, {'mac': 'AA:BB:CC:DD:EE:FF'})

        self.assertTrue(result)
        self.assertEqual(client.mac, 'AA:BB:CC:DD:EE:FF')

    def test_led_count_from_gestalt_returns_positive_ints(self) -> None:
        self.assertEqual(session.led_count_from_gestalt({'number_of_led': 250}), 250)
        self.assertIsNone(session.led_count_from_gestalt({'number_of_led': 0}))
        self.assertIsNone(session.led_count_from_gestalt({'number_of_led': '250'}))

    def test_turn_off_with_retry_uses_twinkly_label(self) -> None:
        labels = []

        def set_off_mode(
            client: TwinklyClient,
            retry: RetryConfig,
            label: str,
        ) -> TwinklyResponse:
            labels.append(label)
            return TwinklyResponse(http_status=200, data={'code': 1000})

        with patch('lyte.twinkly.session.set_off_mode_with_retry', set_off_mode):
            result = session.turn_off_with_retry(
                TwinklyClient(host='192.168.1.23'),
                RetryConfig(attempts=1, delay=0, backoff=1),
                '192.168.1.23',
            )

        self.assertTrue(result)
        self.assertEqual(
            labels, [f'POST {TWINKLY_API_PREFIX}/led/mode on 192.168.1.23']
        )


class PlaybackConnectionTests(unittest.TestCase):
    def test_recovery_requests_blackout_until_streaming_resumes(self) -> None:
        connection = realtime.PlaybackConnection()

        connection.begin_recovery()

        self.assertTrue(connection.blackout_requested)
        self.assertEqual(connection.state, realtime.PlaybackConnectionState.RECOVERING)
        connection.resume_streaming()
        self.assertFalse(connection.blackout_requested)
        self.assertEqual(connection.state, realtime.PlaybackConnectionState.STREAMING)

    def test_failed_blackout_is_reported_as_unknown(self) -> None:
        connection = realtime.PlaybackConnection()

        connection.finish_blackout(False)

        self.assertTrue(connection.blackout_requested)
        self.assertEqual(connection.state, realtime.PlaybackConnectionState.UNKNOWN)

    def test_connection_state_is_reported(self) -> None:
        connection = realtime.PlaybackConnection()

        with patch('lyte.twinkly.realtime.LOGGER.info') as log_info:
            connection.set_state(realtime.PlaybackConnectionState.CONNECTING)
            connection.set_state(realtime.PlaybackConnectionState.STREAMING)
            connection.set_state(realtime.PlaybackConnectionState.RECOVERING)
            connection.set_state(realtime.PlaybackConnectionState.BLACKED_OUT)
            connection.set_state(realtime.PlaybackConnectionState.UNKNOWN)

        self.assertEqual(connection.state, realtime.PlaybackConnectionState.UNKNOWN)
        self.assertEqual(
            [call.args[0] for call in log_info.call_args_list],
            [
                '[connection] connecting',
                '[connection] streaming',
                '[connection] recovering',
                '[connection] blacked_out',
                '[connection] unknown',
            ],
        )


class RealtimeTransportTests(unittest.TestCase):
    def test_recovery_rediscovers_and_restores_realtime_mode(self) -> None:
        client = TwinklyClient(host='192.168.1.2', mac='old')

        with (
            patch(
                'lyte.twinkly.realtime.discover',
                return_value=[DiscoveredDevice('192.168.1.23', 'lights')],
            ),
            patch('lyte.twinkly.realtime.read_led_count', return_value=3),
            patch('lyte.twinkly.realtime.prepare_device', return_value=True),
        ):
            host = realtime.recover_streaming_device(
                client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                None,
                None,
                3,
            )

        self.assertEqual(host, ('192.168.1.23', 3))
        self.assertEqual(client.host, '192.168.1.23')
        self.assertIsNone(client.mac)

    def test_recovery_requires_the_original_device_mac(self) -> None:
        client = TwinklyClient(host='192.168.1.2')
        macs = iter(['other', 'expected'])

        def read_led_count(candidate: TwinklyClient, *args: object) -> int:
            candidate.mac = next(macs)
            return 3

        with (
            patch(
                'lyte.twinkly.realtime.discover',
                return_value=[
                    DiscoveredDevice('192.168.1.3', 'B'),
                    DiscoveredDevice('192.168.1.4', 'A'),
                ],
            ),
            patch('lyte.twinkly.realtime.read_led_count', read_led_count),
            patch('lyte.twinkly.realtime.prepare_device', return_value=True) as prepare,
            patch('lyte.twinkly.realtime.time.sleep'),
            patch('lyte.twinkly.realtime.LOGGER.error') as log_error,
        ):
            host = realtime.recover_streaming_device(
                client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                None,
                None,
                3,
                'expected',
            )

        assert host == ('192.168.1.4', 3)
        prepare.assert_called_once()
        log_error.assert_called_once_with(
            '[failed] 192.168.1.3 MAC changed: expected expected, found other.'
        )

    def test_recovery_warns_and_accepts_changed_led_count(self) -> None:
        client = TwinklyClient(host='192.168.1.2')

        with (
            patch(
                'lyte.twinkly.realtime.discover',
                return_value=[DiscoveredDevice('192.168.1.3', 'lights')],
            ),
            patch('lyte.twinkly.realtime.read_led_count', return_value=100),
            patch('lyte.twinkly.realtime.prepare_device', return_value=True),
            patch('lyte.twinkly.realtime.LOGGER.warning') as log_warning,
        ):
            host = realtime.recover_streaming_device(
                client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                None,
                None,
                250,
            )

        assert host == ('192.168.1.3', 100)
        log_warning.assert_called_once_with(
            '[warn] 192.168.1.3: expected 250 LEDs, found 100; scaling output.'
        )

    def test_rejected_device_does_not_replace_shutdown_target(self) -> None:
        original = TwinklyClient(host='192.0.2.1', mac='A')
        with patch.object(
            session, 'read_gestalt', return_value={'mac': 'B', 'number_of_led': 3}
        ):
            assert (
                realtime.recover_streaming_device(
                    original,
                    RetryConfig(attempts=1, delay=0, backoff=1),
                    '192.0.2.2',
                    None,
                    3,
                    'A',
                )
                is None
            )
        assert (original.host, original.mac) == ('192.0.2.1', 'A')

    def test_pending_recovery_does_not_hold_up_frame_delivery(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def wait_for_device(*args: object) -> None:
            entered.set()
            assert release.wait(5)

        track = TwinklyTrack(
            client=TwinklyClient(host='lights'),
            host='lights',
            configured_host=None,
            discovery_timeout=None,
            device=animation.Device(led_count=1),
            retry=RetryConfig(attempts=1, delay=0, backoff=1),
        )
        frame = np.zeros((1, 3), dtype=np.uint8)
        with patch.object(
            realtime, 'recover_streaming_device', side_effect=wait_for_device
        ) as recover:
            try:
                assert not track.send_frame('demo', frame, Mock())
                assert entered.wait(1)
                assert not release.is_set()
                assert not track.send_frame('demo', frame, Mock())
                recover.assert_called_once()
            finally:
                release.set()
                track.close()

    def test_wrong_startup_mac_never_switches_modes(self) -> None:
        track = TwinklyTrack(
            client=TwinklyClient(host='lights'),
            host='lights',
            configured_host=None,
            expected_mac='A',
            discovery_timeout=None,
            device=animation.Device(led_count=1),
            retry=RetryConfig(attempts=1, delay=0, backoff=1),
        )
        with (
            patch.object(
                session, 'read_gestalt', return_value={'mac': 'B', 'number_of_led': 1}
            ),
            patch.object(realtime, 'prepare_device') as prepare,
            patch.object(realtime, 'turn_off_streaming_device') as blackout,
        ):
            assert not track.prepare()
            track.close()
            prepare.assert_not_called()
            blackout.assert_not_called()

    def test_recovery_stops_when_requested(self) -> None:
        stop_event = threading.Event()
        stop_event.set()

        host = realtime.recover_streaming_device(
            TwinklyClient(host='192.168.1.2'),
            RetryConfig(attempts=1, delay=0, backoff=1),
            None,
            None,
            3,
            stop_event=stop_event,
        )

        assert host is None

    def test_realtime_frame_reports_missing_token(self) -> None:
        result = realtime.send_realtime_frame(
            TwinklyClient(host='192.168.1.23'),
            RetryConfig(attempts=1, delay=0, backoff=1),
            '192.168.1.23',
            np.zeros((1, 3), dtype=np.uint8),
        )

        self.assertEqual(result.status, realtime.FrameSendStatus.TOKEN_MISSING)
        self.assertEqual(result.byte_count, 0)

    def test_realtime_frame_reports_transport_failure(self) -> None:
        twinkly_client = TwinklyClient(host='192.168.1.23')
        twinkly_client.token = client.AuthToken(
            value='AAAAAAAAAAA=', challenge_response='', expires_at=None
        )
        with patch(
            'lyte.twinkly.realtime.send_frame',
            side_effect=OSError('Network is unreachable'),
        ):
            result = realtime.send_realtime_frame(
                twinkly_client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                '192.168.1.23',
                np.zeros((1, 3), dtype=np.uint8),
            )

        self.assertEqual(result.status, realtime.FrameSendStatus.TRANSPORT_FAILED)
        self.assertEqual(result.byte_count, 0)
        self.assertEqual(result.error, 'OSError: Network is unreachable')


class RuntimeTests(unittest.TestCase):
    def test_read_device_led_count_uses_gestalt_when_a_count_is_planned(
        self,
    ) -> None:
        client = TwinklyClient(host='192.168.1.23')

        with patch(
            'lyte.twinkly.session.read_gestalt',
            return_value={'mac': 'AA', 'number_of_led': 250},
        ):
            led_count, gestalt = session.read_device_led_count(
                client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                'read',
            )

        self.assertEqual(led_count, 250)
        self.assertEqual(gestalt, {'mac': 'AA', 'number_of_led': 250})
        self.assertEqual(client.mac, 'AA')

    def test_read_device_led_count_detects_count_from_gestalt(self) -> None:
        client = TwinklyClient(host='192.168.1.23')

        with patch(
            'lyte.twinkly.session.read_gestalt',
            return_value={'mac': 'AA', 'number_of_led': 250},
        ):
            led_count, _gestalt = session.read_device_led_count(
                client,
                RetryConfig(attempts=1, delay=0, backoff=1),
                'read',
            )

        self.assertEqual(led_count, 250)

    def test_send_authenticated_frame_returns_none_without_token(self) -> None:
        frame = solid_rgb_frame(1, 255, 0, 0)

        sent = session.send_authenticated_frame(
            TwinklyClient(host='192.168.1.23'),
            '192.168.1.23',
            frame,
            RetryConfig(attempts=1, delay=0, backoff=1),
            'send',
        )

        self.assertIsNone(sent)
