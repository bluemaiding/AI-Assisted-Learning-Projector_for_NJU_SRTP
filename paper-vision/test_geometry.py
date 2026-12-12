"""复用旧几何层的关键契约：独立映射、非法四角、显示留白与边界。"""
import unittest

import numpy as np

from geometry import Mapping, ViewTransform, transform_points


class GeometryTests(unittest.TestCase):
    def test_invalid_crossed_reversed_collinear_and_outside_quad(self):
        quad=np.array([[20,20],[180,20],[180,140],[20,140]],float)
        for points in (quad[[0,2,1,3]],quad[::-1],[[0,0],[1,1],[2,2],[3,3]],
                       [[-1,0],[180,20],[180,140],[20,140]],np.full((4,2),np.nan)):
            with self.subTest(points=points), self.assertRaises(ValueError):
                Mapping(points,(220,160),(161,121))

    def test_invalid_sizes_and_horizon(self):
        quad=[[20,20],[180,20],[180,140],[20,140]]
        for size in ((1,20),(161.5,121),(99999,99999),(np.inf,2)):
            with self.subTest(size=size), self.assertRaises(ValueError): Mapping(quad,(220,160),size)
        with self.assertRaises(ValueError):
            transform_points([[0,3]],[[1,0,0],[0,1,0],[1,0,0]])

    def test_letterbox_margin_and_resize_keep_model_coordinates(self):
        for size in ((600,600),(1300,500),(1,1)):
            view=ViewTransform((3000,4000),size)
            point=(1700,2900)
            np.testing.assert_allclose(view.to_image(view.to_view(point)),point,atol=1e-9)
            np.testing.assert_array_equal(view.to_image((-100,99999),clamp=True),(0,3999))
            self.assertIsNone(view.to_image((-1,-1)))
        view=ViewTransform((3000,4000),(600,600))
        self.assertEqual(view.offset,(75,0))
        self.assertIsNone(view.to_image((50,200)))


if __name__=='__main__': unittest.main(verbosity=2)
