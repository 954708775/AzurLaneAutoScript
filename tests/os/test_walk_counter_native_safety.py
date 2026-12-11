"""Run with the deployed Python: python -m unittest discover -s tests/os -p test_walk_counter_native_safety.py."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from module.os.camera import OSCamera


# Both APIs are covered during the reviewed old->new transition. No skipped tests.
if hasattr(OSCamera, 'get_walk_counter'):
    from module.os.assets import TEMPLATE_WALK_COUNTER_1, TEMPLATE_WALK_COUNTER_2, TEMPLATE_WALK_COUNTER_3
    from module.os.camera import WALK_COUNTER_SEARCH_AREA

    class WalkCounterNativeSafetyTest(unittest.TestCase):
        def camera(self, counter=0, offset=(4, 4)):
            camera = object.__new__(OSCamera)
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            if counter:
                template = (TEMPLATE_WALK_COUNTER_1, TEMPLATE_WALK_COUNTER_2, TEMPLATE_WALK_COUNTER_3)[counter - 1].image
                x, y = WALK_COUNTER_SEARCH_AREA[:2]
                x += offset[0]; y += offset[1]
                height, width = template.shape[:2]
                frame[y:y+height, x:x+width] = template
            camera.device = SimpleNamespace(image=frame)
            return camera

        def test_comparison_does_not_enter_opencl_norm(self):
            camera = self.camera(1)
            with patch.object(cv2, 'norm', side_effect=AssertionError('unsafe OpenCL norm')):
                self.assertEqual(camera.get_walk_counter(), 1)
                self.assertEqual(camera.get_walk_counter(), 1)

        def test_real_templates_decode_all_three_values_with_four_pixel_tolerance(self):
            for counter in [1, 2, 3]:
                for x in [0, 4, 8]:
                    for y in [0, 4, 8]:
                        with self.subTest(counter=counter, x=x, y=y):
                            self.assertEqual(self.camera(counter, (x, y)).get_walk_counter(), counter)

        def test_absent_and_unrelated_pixels_are_unknown_not_progress(self):
            camera = self.camera()
            self.assertEqual(camera.get_walk_counter(), 0)
            camera.device.image[:] = np.random.RandomState(16384).randint(0, 256, camera.device.image.shape, dtype=np.uint8)
            self.assertEqual(camera.get_walk_counter(), 0)

        def test_readout_is_stateless_and_tracks_value_not_animated_frame_difference(self):
            camera = self.camera()
            for expected in [0, 1, 1, 2, 3, 0]:
                camera.device.image = self.camera(expected).device.image
                self.assertEqual(camera.get_walk_counter(), expected)

        def test_legacy_umat_comparison_api_is_not_reintroduced(self):
            self.assertFalse(hasattr(OSCamera, 'walk_counter_changed'))
else:
    class WalkCounterNativeSafetyTest(unittest.TestCase):
        def camera(self, value):
            image = np.full((17, 20, 3), value, dtype=np.uint8)
            camera = SimpleNamespace(_walk_counter_image=None, image_crop=lambda *a, **kw: image)
            return camera, image

        def test_comparison_does_not_enter_opencl_norm(self):
            camera, image = self.camera(0)
            with patch.object(cv2, 'norm', side_effect=AssertionError('unsafe OpenCL norm')):
                self.assertTrue(OSCamera.walk_counter_changed(camera))
                self.assertFalse(OSCamera.walk_counter_changed(camera))

        def test_threshold_and_uint8_subtraction_in_both_directions(self):
            for first, later, changed in [(0, 20, False), (0, 21, True),
                                          (255, 235, False), (255, 234, True),
                                          (0, 255, True), (255, 0, True)]:
                with self.subTest(first=first, later=later):
                    camera, image = self.camera(first)
                    self.assertTrue(OSCamera.walk_counter_changed(camera))
                    image[:] = later
                    self.assertEqual(OSCamera.walk_counter_changed(camera), changed)
                    self.assertFalse(OSCamera.walk_counter_changed(camera))

        def test_unchanged_frames_keep_reference_and_reset_forgets_it(self):
            camera, image = self.camera(0)
            self.assertTrue(OSCamera.walk_counter_changed(camera))
            image[:] = 15
            self.assertFalse(OSCamera.walk_counter_changed(camera))
            image[:] = 25
            self.assertTrue(OSCamera.walk_counter_changed(camera))
            self.assertIsNone(OSCamera.walk_counter_changed(camera, reset=True))
            self.assertTrue(OSCamera.walk_counter_changed(camera))

        def test_mixed_pixels_match_scalar_l1_reference(self):
            rng = np.random.RandomState(16384)
            for _ in range(100):
                first = rng.randint(0, 256, (17, 20), dtype=np.uint8)
                later = rng.randint(0, 256, (17, 20), dtype=np.uint8)
                rgb = np.repeat(later[:, :, None], 3, axis=2)
                camera = SimpleNamespace(_walk_counter_image=first, image_crop=lambda *a, **kw: rgb)
                mean = sum(abs(int(a) - int(b)) for a, b in zip(first.flat, later.flat)) / first.size
                self.assertEqual(OSCamera.walk_counter_changed(camera), mean > 20)

if __name__ == '__main__':
    unittest.main()
