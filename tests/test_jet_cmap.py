import numpy as np

from brkraw_viewer.app.controller.viewer import ViewerController, _lut


def test_jet_in_layer_cmaps_order():
    assert ViewerController.LAYER_CMAPS[:4] == ("gray", "gray_r", "hot", "jet")
    assert {"gray", "hot", "jet", "red", "green", "blue"} <= set(ViewerController.LAYER_CMAPS)


def test_jet_lut_shape_endpoints_middle():
    t = _lut("jet")
    assert t.shape == (256, 3) and t.dtype == np.uint8
    assert np.all(np.abs(t[0].astype(int) - (0, 0, 128)) <= 1)
    assert np.all(np.abs(t[255].astype(int) - (128, 0, 0)) <= 1)
    assert np.all(np.abs(t[127].astype(int) - (122, 255, 125)) <= 1)
