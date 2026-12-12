from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

import mido
import numpy as np
from numpy import testing as npt
from pydantic import BaseModel
from tinkly.client import TwinklyClient
from ufor import library_files

from lyte import (
    animation,
    installation_config,
    midi,
    patch_config,
    patches,
    show,
)
from lyte.retry import RetryConfig
from lyte.twinkly import realtime, track


def make_track(led_count: int = 250) -> track.TwinklyTrack:
    return track.TwinklyTrack(
        client=TwinklyClient(host='192.168.1.23'),
        retry=RetryConfig(attempts=1, delay=0, backoff=1),
        host='192.168.1.23',
        configured_host=None,
        discovery_timeout=None,
        device=animation.Device(led_count=led_count),
    )


class PatchLibraryTests(unittest.TestCase):
    def test_wearable_catalog_is_available_as_ufor_scores(self) -> None:
        catalog = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        config = installation_config.load_installation(
            Path('patches/wearable-installation.toml')
        )
        library = library_files.read_library(config.library_config)

        self.assertEqual(set(config.animations), set(catalog.patches))
        self.assertEqual(
            {e.name for e in library.find('#wearable')}, set(catalog.patches)
        )
        self.assertEqual(config.initial_animation, 'prism_limbs')
        for definition in config.animations.values():
            assert definition.selector is not None
            prepared = show.prepare_library_animation(
                library,
                show.LightProgramSpec(
                    selector=definition.selector,
                    output='light',
                ),
            )
            self.assertEqual(
                set(prepared.output.layout.regions), set(catalog.wearable.segments)
            )

    def test_ufor_wearable_score_preserves_legacy_rendering(self) -> None:
        catalog = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        legacy = patches.build_light_patch(catalog, 'prism_limbs')
        legacy.receive(mido.Message('note_on', note=61, velocity=100))
        legacy.receive(mido.Message('control_change', control=2, value=127))
        legacy.receive(mido.Message('pitchwheel', pitch=-4096))
        expected = patches.map_logical_frame(
            catalog.wearable,
            legacy.render(animation.Device(led_count=250)),
        )

        library = library_files.read_library(Path('patches/wearable-library.toml'))
        prepared = show.prepare_library_animation(
            library,
            show.LightProgramSpec(selector='wearable:/prism_limbs.toml'),
        )
        prepared.set_parameters(
            {'note': 61, 'velocity': 100, 'breath': 127, 'pitch_bend': -4096}
        )

        npt.assert_array_equal(prepared.render(), expected)

    def test_load_wearable_library_and_map_logical_regions(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        self.assertEqual(len(library.patches), 36)
        self.assertIn('random_walk', library.layers)
        self.assertEqual(library.wearable.physical_map_status, 'guessed')
        self.assertEqual(
            list(library.wearable.segments),
            ['left_leg', 'right_leg', 'left_arm', 'right_arm', 'chest'],
        )

        logical_frame = np.zeros((250, 3), dtype=np.float32)
        logical_frame[:, 0] = np.arange(250, dtype=np.float32)
        physical_frame = patches.map_logical_frame(library.wearable, logical_frame)

        npt.assert_array_equal(physical_frame[35:75], logical_frame[0:40])
        npt.assert_array_equal(physical_frame[160:200], logical_frame[40:80])
        npt.assert_array_equal(physical_frame[0:35], logical_frame[80:115])
        npt.assert_array_equal(physical_frame[75:95], logical_frame[115:135])
        npt.assert_array_equal(physical_frame[95:125], logical_frame[190:220])
        npt.assert_array_equal(physical_frame[220:250], logical_frame[220:250])

    def test_wearable_layout_scales_to_the_connected_led_count(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        with patch('lyte.patches.LOGGER.warning') as log_warning:
            wearable = patches.scale_wearable_layout(library.wearable, 200)

        assert wearable.led_count == 200
        assert wearable.segments['left_leg'] == patch_config.RegionSpec(
            start=0, led_count=32
        )
        assert wearable.segments['left_arm'] == patch_config.RegionSpec(
            start=64, led_count=44
        )
        assert wearable.physical_map['left_arm'].ranges == [
            patch_config.PhysicalRangeSpec(start=0, led_count=28),
            patch_config.PhysicalRangeSpec(start=60, led_count=16),
        ]
        frame = np.zeros((200, 3), dtype=np.float32)
        assert patches.map_logical_frame(wearable, frame).shape == (200, 3)
        log_warning.assert_called_once_with(
            '[warn] Scaling wearable layout from 250 LEDs to 200 LEDs.'
        )

    def test_wearable_layout_derives_count_from_regions_when_omitted(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        wearable = patch_config.WearableSpec.model_validate(
            library.wearable.model_dump(exclude={'led_count'})
        )

        assert wearable.led_count == 250

    def test_library_uses_validated_control_bindings(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = library.patches['breath_mix_walk_twinkle']

        self.assertEqual(patch.activation, 'note')
        self.assertEqual(
            [(binding.source, binding.target) for binding in patch.bindings],
            [('breath', 'random_walk.speed'), ('breath', 'mix.region_twinkle')],
        )
        self.assertEqual(patch.blend, 'weighted')

    def test_library_rejects_unknown_binding_target(self) -> None:
        with self.assertRaisesRegex(ValueError, 'invalid binding target'):
            patch_config.PatchLibrary.model_validate(
                {
                    'wearable': {
                        'led_count': 1,
                        'physical_map_status': 'measured',
                        'segments': {'body': {'start': 0, 'led_count': 1}},
                        'physical_map': {
                            'body': {'ranges': [{'start': 0, 'led_count': 1}]}
                        },
                    },
                    'layers': {'solid': {'kind': 'solid'}},
                    'patches': {
                        'test': {
                            'activation': 'note',
                            'layers': ['solid'],
                            'bindings': [
                                {
                                    'source': 'breath',
                                    'target': 'missing.speed',
                                    'map': {
                                        'kind': 'linear',
                                        'output': [0.0, 1.0],
                                    },
                                }
                            ],
                        }
                    },
                }
            )

    def test_library_rejects_bindings_unsupported_by_layer_capabilities(self) -> None:
        base = {
            'wearable': {
                'led_count': 1,
                'physical_map_status': 'measured',
                'segments': {'body': {'start': 0, 'led_count': 1}},
                'physical_map': {'body': {'ranges': [{'start': 0, 'led_count': 1}]}},
            },
            'layers': {'solid': {'kind': 'solid'}},
        }
        with self.assertRaisesRegex(ValueError, 'does not support'):
            patch_config.PatchLibrary.model_validate(
                base
                | {
                    'patches': {
                        'test': {
                            'activation': 'note',
                            'layers': ['solid'],
                            'bindings': [
                                {
                                    'source': 'breath',
                                    'target': 'solid.speed',
                                    'map': {
                                        'kind': 'linear',
                                        'output': [0.0, 1.0],
                                    },
                                }
                            ],
                        }
                    }
                }
            )
        with self.assertRaisesRegex(ValueError, 'without a weighted blend'):
            patch_config.PatchLibrary.model_validate(
                base
                | {
                    'patches': {
                        'test': {
                            'activation': 'note',
                            'layers': ['solid'],
                            'bindings': [
                                {
                                    'source': 'breath',
                                    'target': 'mix.solid',
                                    'map': {
                                        'kind': 'linear',
                                        'output': [0.0, 1.0],
                                    },
                                }
                            ],
                        }
                    }
                }
            )

    def test_wearable_encoder_maps_logical_values_before_byte_encoding(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        logical_frame = np.zeros((250, 3), dtype=np.float32)
        logical_frame[0:40, 1] = 1.0

        encoded = patches.encode_wearable_frame(library.wearable, logical_frame)

        self.assertTrue(np.all(encoded[35:75, 1] == 255))
        self.assertTrue(np.all(encoded[0:35, 1] == 0))

    def test_locator_frame_lights_only_the_selected_logical_region(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        frame = patches.locator_frame(library.wearable, 'left_arm')

        self.assertTrue(np.all(frame[0:35] == 1.0))
        self.assertTrue(np.all(frame[75:95] == 1.0))
        self.assertTrue(np.all(frame[35:75] == 0.0))
        self.assertTrue(np.all(frame[95:250] == 0.0))

    def test_build_light_patch_composes_named_layers(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = patches.build_light_patch(library, 'breath_mix_walk_twinkle')
        device = animation.Device(led_count=250)

        patch.receive(mido.Message('note_on', note=64, velocity=100))

        frame = patch.render(device)
        self.assertEqual(frame.shape, (250, 3))
        self.assertEqual(frame.dtype, np.float32)
        self.assertTrue(frame.flags.c_contiguous)

    def test_note_and_breath_bindings_change_the_declared_layer_state(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        note_patch = patches.build_light_patch(library, 'prism_limbs')
        breath_patch = patches.build_light_patch(library, 'breath_walker')
        if not isinstance(note_patch, patches.DeclarativeLightPatch):
            self.fail('note patch did not compile')
        if not isinstance(breath_patch, patches.DeclarativeLightPatch):
            self.fail('breath patch did not compile')

        note_patch.receive(mido.Message('note_on', note=61, velocity=100))
        breath_patch.receive(mido.Message('note_on', note=60, velocity=100))
        breath_patch.receive(mido.Message('control_change', control=2, value=127))
        if note_patch.state is None:
            self.fail('note patch state was not created')

        self.assertEqual(
            note_patch.state.colors['five_color_fill'],
            note_patch.config.note_palette[1],
        )
        self.assertEqual(
            breath_patch.layers['random_walk'].config.sources[0].speed,
            100.0,
        )

    def test_note_end_restores_layer_speed_before_the_next_note(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = patches.build_light_patch(library, 'breath_walker')
        if not isinstance(patch, patches.DeclarativeLightPatch):
            self.fail('patch did not compile to DeclarativeLightPatch')

        layer = patch.layers['random_walk']
        if not isinstance(layer, midi.RegionLightPatch):
            self.fail('layer did not compile to a region light patch')
        initial_speed = layer.config.sources[0].speed
        patch.receive(mido.Message('note_on', note=60, velocity=100))
        patch.receive(mido.Message('control_change', control=2, value=127))
        self.assertEqual(layer.config.sources[0].speed, 100.0)

        patch.receive(mido.Message('note_off', note=60))
        self.assertEqual(layer.config.sources[0].speed, initial_speed)
        patch.receive(mido.Message('note_on', note=61, velocity=100))
        self.assertEqual(layer.config.sources[0].speed, initial_speed)

    def test_declarative_patch_applies_note_breath_mix_and_pitch_bindings(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = patches.build_light_patch(library, 'breath_mix_walk_twinkle')
        if not isinstance(patch, patches.DeclarativeLightPatch):
            self.fail('patch did not compile to DeclarativeLightPatch')

        patch.receive(mido.Message('note_on', note=61, velocity=100))
        patch.receive(mido.Message('control_change', control=2, value=127))
        state = patch.state
        if state is None:
            self.fail('patch state was not created')

        self.assertEqual(state.weights['region_twinkle'], 1.0)
        self.assertEqual(state.weights['random_walk'], 0.0)
        patch.receive(mido.Message('note_off', note=61))
        self.assertIsNone(patch.state)

    def test_layer_regions_override_the_patch_default_regions(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = patches.build_light_patch(library, 'chest_orbit')
        if not isinstance(patch, patches.DeclarativeLightPatch):
            self.fail('patch did not compile')

        chest = patch.layers['chest_spiral']
        limbs = patch.layers['limb_fill']
        self.assertEqual(len(chest.config.placements), 1)
        self.assertEqual(chest.config.placements[0].start, 190)
        self.assertEqual(len(limbs.config.placements), 4)
        self.assertNotIn(190, [region.start for region in limbs.config.placements])

    def test_declarative_patch_compiles_declared_blend_policy(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        additive = patches.build_light_patch(library, 'prism_limbs')
        weighted = patches.build_light_patch(library, 'breath_mix_walk_twinkle')

        if not isinstance(additive, patches.DeclarativeLightPatch):
            self.fail('additive patch did not compile')
        if not isinstance(weighted, patches.DeclarativeLightPatch):
            self.fail('weighted patch did not compile')
        self.assertEqual(additive.mixer.config.weights, [1.0] * len(additive.layers))
        self.assertEqual(weighted.mixer.config.weights, [1.0, 0.0])

    def test_pitch_bend_maps_only_the_positive_half(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        patch = patches.build_light_patch(library, 'pitch_turbo_walk')
        if not isinstance(patch, patches.DeclarativeLightPatch):
            self.fail('patch did not compile to DeclarativeLightPatch')

        patch.receive(mido.Message('note_on', note=60, velocity=100))
        layer = patch.layers['random_walk']
        patch.receive(mido.Message('pitchwheel', pitch=-4096))
        self.assertEqual(layer.config.sources[0].speed, 1.0)
        patch.receive(mido.Message('pitchwheel', pitch=8191))
        self.assertEqual(layer.config.sources[0].speed, 300.0)

    def test_build_light_patch_rejects_unknown_patch(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        with self.assertRaisesRegex(ValueError, 'unknown patch'):
            patches.build_light_patch(library, 'missing')

    def test_patch_command_lists_library_without_connecting(self) -> None:
        output = io.StringIO()
        with patch('sys.stdout', output):
            result = patches.run_patch_command(
                patches.PatchCommandConfig(library=Path('patches/wearable-breath.toml'))
            )

        self.assertEqual(result, 0)
        self.assertIn('Wearable: 250 LEDs (guessed physical map)', output.getvalue())
        self.assertIn('prism_limbs:', output.getvalue())

    def test_patch_playback_rejects_a_provisional_physical_map(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))
        library = library.model_copy(
            update={
                'wearable': library.wearable.model_copy(
                    update={'physical_map_status': 'provisional'}
                )
            }
        )
        with patch('lyte.patches.LOGGER.error') as log_error:
            result = patches.run_patch_playback(
                patches.PatchCommandConfig(action='play', patch_name='breath_walker'),
                library,
            )

        self.assertEqual(result, 1)
        log_error.assert_called_once_with(
            '[failed] Patch playback requires a guessed or measured physical map.'
        )

    def test_patch_playback_recovers_after_a_failed_frame_send(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        class Port:
            messages = iter([mido.Message('note_on', note=60, velocity=100)])
            closed = False

            def close(self) -> None:
                self.closed = True

            def poll(self) -> mido.Message | None:
                return next(self.messages, None)

        port = Port()
        config = patches.PatchCommandConfig(
            action='play',
            patch_name='breath_walker',
            duration=0.1,
        )
        failed = realtime.FrameSendResult(status=realtime.FrameSendStatus.TOKEN_MISSING)

        with (
            patch('lyte.patches.realtime.discover_host', return_value='192.168.1.23'),
            patch('lyte.patches.realtime.read_led_count', return_value=250),
            patch('lyte.patches.realtime.prepare_device', return_value=True),
            patch(
                'lyte.patches.realtime.send_realtime_frame', return_value=failed
            ) as send,
            patch(
                'lyte.patches.realtime.recover_streaming_device',
                return_value=('192.168.1.23', 250),
            ) as recover,
            patch('lyte.patches.realtime.turn_off_streaming_device', return_value=True),
            patch('lyte.patches.midi.open_input', return_value=port),
            patch(
                'lyte.twinkly.track.time.monotonic',
                side_effect=[0.0, 0.0, 0.0, 0.0, 1.0, 1.0],
            ),
            patch('lyte.twinkly.track.time.sleep'),
        ):
            result = patches.run_patch_playback(config, library)

        self.assertEqual(result, 0)
        self.assertTrue(port.closed)
        send.assert_called_once()
        assert send.call_args.args[3].shape == (250, 3)
        recover.assert_called_once()

    def test_patch_playback_applies_input_before_rendering_each_frame(self) -> None:
        library = patch_config.load_patch_library(Path('patches/wearable-breath.toml'))

        class Port:
            messages = iter([mido.Message('note_on', note=60, velocity=100)])

            def close(self) -> None:
                pass

            def poll(self) -> mido.Message | None:
                return next(self.messages, None)

        class Config(BaseModel, frozen=True):
            pass

        class State(BaseModel):
            pass

        class TestPatch(midi.LightPatch[Config, State]):
            def make_state(self, msg: mido.Message) -> State:
                return State()

            def render(self, device: animation.Device) -> np.ndarray:
                frame = np.zeros((device.led_count, 3), dtype=np.float32)
                if self.state is not None:
                    frame[:, 0] = 1.0
                return animation.validate_frame(device, frame)

        light_patch = TestPatch(config=Config())
        sent = realtime.FrameSendResult(
            status=realtime.FrameSendStatus.SENT,
            byte_count=600,
        )
        frames = []

        with (
            patch(
                'lyte.twinkly.track.realtime.send_realtime_frame',
                side_effect=lambda *args: frames.append(args[-2]) or sent,
            ),
            patch(
                'lyte.twinkly.track.time.monotonic',
                side_effect=[0.0, 0.0, 0.0, 0.0, 1.0],
            ),
            patch('lyte.twinkly.track.time.sleep'),
        ):
            patches.stream_patch_frames(
                Port(),
                patches.PatchCommandConfig(action='play', duration=0.1),
                library,
                light_patch,
                make_track(),
            )

        self.assertEqual(len(frames), 1)
        self.assertTrue(np.all(frames[0][:, 0] == 255))

    def test_patch_library_rejects_physical_map_gaps(self) -> None:
        with self.assertRaisesRegex(ValueError, 'must contain 2 LEDs'):
            patch_config.PatchLibrary.model_validate(
                {
                    'wearable': {
                        'led_count': 2,
                        'physical_map_status': 'provisional',
                        'segments': {'body': {'start': 0, 'led_count': 2}},
                        'physical_map': {
                            'body': {'ranges': [{'start': 0, 'led_count': 1}]}
                        },
                    },
                    'patches': {'black': {'layers': ['solid']}},
                }
            )
