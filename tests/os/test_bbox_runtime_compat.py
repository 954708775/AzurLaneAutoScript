import unittest
import cv2
import numpy as np
import module.base.utils as utils


class BBoxRuntimeCompatTest(unittest.TestCase):
    def test_grayscale_roi_preserves_original_bbox_without_contiguous_copy(self):
        parent = np.zeros((12, 24), dtype=np.uint8); parent[3:6, 8:12] = 255
        image = parent[2:10, 4:20]
        self.assertFalse(image.flags.c_contiguous)
        self.assertEqual(utils.get_bbox(image), (4, 1, 8, 4))

    def test_negative_stride_flip_is_supported(self):
        image = np.zeros((8, 16), dtype=np.uint8); image[2:5, 3:7] = 255
        self.assertEqual(utils.get_bbox(image[:, ::-1]), (9, 2, 13, 5))

    def test_contiguous_and_strided_views_have_identical_content_bounds(self):
        parent = np.zeros((10, 24), dtype=np.uint8); parent[1:7, 10:12] = 255
        image = parent[1:9, 4:20]
        self.assertEqual(utils.get_bbox(image), utils.get_bbox(np.ascontiguousarray(image)))

    def test_reverse_bbox_new_contract_or_recorded_legacy_failure(self):
        image = np.full((8, 16), 255, dtype=np.uint8); image[2:4, 3:9] = 0
        if hasattr(utils, '_row_flags'):
            self.assertEqual(utils.get_bbox_reversed(image), (3, 2, 9, 4))
        else:
            with self.assertRaises(cv2.error): utils.get_bbox_reversed(image)


if __name__ == '__main__': unittest.main()
