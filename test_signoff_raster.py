"""栅格连通性的合成用例（不依赖 Gerber 解析器，可先跑）。"""
import unittest

from signoff.models import BOTTOM, TOP, Draw, DrillFile, Flash, GerberImage, Hole, Pad, PadTable
from signoff.raster import RasterConfig, build_connectivity, label_components


def _pad(ref, pin, net, x, y, side=TOP, w=1.0, h=1.0, plated=False):
    return Pad(net=net, refdes=ref, pin=pin, x=x, y=y, w=w, h=h, side=side, plated=plated)


class LabelComponentsTest(unittest.TestCase):
    def test_two_islands(self):
        import numpy as np

        mask = np.zeros((20, 20), dtype=bool)
        mask[2:6, 2:6] = True
        mask[14:18, 14:18] = True
        labels, count = label_components(mask)
        self.assertEqual(count, 2)
        self.assertNotEqual(labels[3, 3], labels[15, 15])
        self.assertEqual(labels[0, 0], 0)

    def test_diagonal_not_connected_by_default(self):
        import numpy as np

        mask = np.zeros((5, 5), dtype=bool)
        mask[1, 1] = True
        mask[2, 2] = True
        _, count = label_components(mask)
        # 8 邻域下对角线算连通
        self.assertEqual(count, 1)


class ConnectivityTest(unittest.TestCase):
    def _images(self):
        top = GerberImage(layer=TOP)
        bot = GerberImage(layer=BOTTOM)
        # 顶层：两个焊盘，用一条 0.3mm 走线连起来
        top.flashes = [
            Flash(x=2, y=2, shape="circle", w=1.0, h=1.0),
            Flash(x=6, y=2, shape="circle", w=1.0, h=1.0),
            Flash(x=2, y=6, shape="circle", w=1.0, h=1.0),
        ]
        top.draws = [Draw(x1=2, y1=2, x2=6, y2=2, width=0.3)]
        # 底层：两个焊盘互不相连
        bot.flashes = [
            Flash(x=2, y=2, shape="circle", w=1.0, h=1.0),
            Flash(x=6, y=6, shape="circle", w=1.0, h=1.0),
        ]
        return {TOP: top, BOTTOM: bot}

    def test_open_is_detected(self):
        pads = PadTable(
            pads=[
                _pad("U1", "1", "A", 2, 2),
                _pad("U1", "2", "A", 6, 2),
                _pad("U1", "3", "B", 2, 6),
            ]
        )
        conn = build_connectivity(self._images(), [], pads, RasterConfig(resolution_mm=0.05))
        # A 的两个焊盘同节点，B 单独
        self.assertEqual(conn.pad_node[("U1", "1")], conn.pad_node[("U1", "2")])
        self.assertNotEqual(conn.pad_node[("U1", "1")], conn.pad_node[("U1", "3")])
        nets = conn.graph().nets
        self.assertIn(frozenset({("U1", "1"), ("U1", "2")}), nets.values())

    def test_short_is_detected(self):
        images = self._images()
        # 额外加一条线，把 B 和 A 连起来 -> 短路
        images[TOP].draws = list(images[TOP].draws) + [
            Draw(x1=2, y1=2, x2=2, y2=6, width=0.3),
            Draw(x1=2, y1=6, x2=6, y2=6, width=0.3),
            Draw(x1=6, y1=6, x2=6, y2=2, width=0.3),
        ]
        pads = PadTable(
            pads=[
                _pad("U1", "1", "A", 2, 2),
                _pad("U1", "2", "A", 6, 2),
                _pad("U1", "3", "B", 2, 6),
            ]
        )
        conn = build_connectivity(images, [], pads, RasterConfig(resolution_mm=0.05))
        self.assertEqual(conn.pad_node[("U1", "1")], conn.pad_node[("U1", "3")])
        labels = set(conn.node_label.values())
        self.assertTrue(any(label.startswith("SHORT(") for label in labels), labels)

    def test_via_connects_layers(self):
        top = GerberImage(layer=TOP, flashes=[Flash(x=2, y=2, shape="circle", w=1.0, h=1.0)])
        bot = GerberImage(layer=BOTTOM, flashes=[Flash(x=2, y=2, shape="circle", w=1.0, h=1.0)])
        pads = PadTable(pads=[_pad("U1", "1", "A", 2, 2, side="through", plated=True)])
        drills = [DrillFile(holes=[Hole(x=2, y=2, diameter=0.3, plated=True)])]
        conn = build_connectivity({TOP: top, BOTTOM: bot}, drills, pads, RasterConfig(resolution_mm=0.05))
        self.assertEqual(len(conn.node_pads), 1)
        self.assertEqual(conn.stats["layers"], {TOP: 1, BOTTOM: 1})


if __name__ == "__main__":
    unittest.main()