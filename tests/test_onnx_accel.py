# -*- coding: utf-8 -*-
"""tests/test_onnx_accel.py —— P1 ONNX Runtime 加速层的测试

默认（快，无需权重）：
    * letterbox / scale_boxes 与 ultralytics 实现逐像素一致（含 rect=True 的 3:2 → 1280x864 坑）
    * NMS 贪心语义
    * 三个新 CLI 都有 --onnx 入口
    * 若 _external/onnx/ 已导出：ONNX 元数据/IO 形状可加载（未导出自动 skip）

慢速数值对拍（加载 PyTorch 权重，需显式开环境变量）：
    BIRDLIB_ONNX_PARITY=1 pytest tests/test_onnx_accel.py -q -k parity
    对拍 YOLO(真实图)/BirdTrace/TOPIQ 的 PT vs ORT 数值（阈值来自 2026-12-27 实测）

运行全部：
    pytest tests/test_onnx_accel.py -q
"""
import os
import sys
import subprocess
import importlib.util

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
PY = sys.executable

import onnx_models  # 顶层只 import os，无 onnxruntime 也可导入

HAVE_ORT = importlib.util.find_spec("onnxruntime") is not None
ART = {
    "yolo1280": onnx_models.YOLO_ONNX_1280,
    "yolo640": onnx_models.YOLO_ONNX_640,
    "birdtrace": onnx_models.BIRDTRACE_ONNX,
    "topiq": onnx_models.TOPIQ_ONNX,
}
SLOW = os.environ.get("BIRDLIB_ONNX_PARITY") == "1"


# --------------------------------------------------------------------------- #
# 纯 numpy 逻辑（不依赖权重）
# --------------------------------------------------------------------------- #

class TestLetterbox:
    def test_square_letterbox_shape_and_pad_value(self):
        import numpy as np
        img = np.zeros((480, 720, 3), np.uint8)
        out, r, pad = onnx_models.letterbox(img, (1280, 1280), auto=False)
        assert out.shape == (1280, 1280, 3)
        # 4:3 图缩到 1280x853 → 上下各约 213/214 补边；角上是 114 灰
        assert tuple(int(v) for v in out[0, 0]) == (114, 114, 114)
        assert abs(out.shape[0] - round(480 * r) - (pad[1] * 2 + 1)) <= 1

    def test_rect_auto_letterbox_3by2_is_1280x864(self):
        """birddb 的 YOLO predict 默认 rect=True：3:2 RAW → 1280x864，不是 1280x1280"""
        import numpy as np
        img = np.zeros((3840, 5760, 3), np.uint8)
        out, r, pad = onnx_models.letterbox(img, (1280, 1280), auto=True, stride=32)
        assert out.shape[:2] == (864, 1280), out.shape
        out6, _, _ = onnx_models.letterbox(img, (640, 640), auto=True, stride=32)
        assert out6.shape[:2] == (448, 640), out6.shape

    @pytest.mark.parametrize("imgsz,auto", [(1280, True), (1280, False), (640, True), (640, False)])
    def test_letterbox_matches_ultralytics_pixel_exact(self, imgsz, auto):
        """与 ultralytics.data.augment.LetterBox 输出逐像素一致（防预处理漂移）"""
        pytest.importorskip("ultralytics")
        import numpy as np
        from ultralytics.data.augment import LetterBox
        rng = np.random.RandomState(0)
        img = rng.randint(0, 255, size=(480, 720, 3)).astype(np.uint8)
        ref = LetterBox((imgsz, imgsz), auto=auto, stride=32)(image=img.copy())
        got, _, _ = onnx_models.letterbox(img, (imgsz, imgsz), auto=auto, stride=32)
        assert ref.shape == got.shape
        assert np.array_equal(ref, got)

    def test_scale_boxes_matches_ultralytics(self):
        pytest.importorskip("ultralytics")
        import numpy as np
        import torch
        from ultralytics.utils.ops import scale_boxes as ref_scale
        boxes = np.array([[100.0, 120.3, 900.7, 700.2], [5.0, 4.0, 1270.0, 863.0]], np.float32)
        got = onnx_models.scale_boxes(boxes, (864, 1280), (3840, 5760))
        ref = ref_scale((864, 1280), torch.from_numpy(boxes.copy()), (3840, 5760)).numpy()
        assert np.allclose(got, ref, atol=1e-4), (got, ref)

    def test_greedy_nms(self):
        import numpy as np
        boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], np.float32)
        scores = np.array([0.9, 0.8, 0.7], np.float32)
        # 前两框 IoU = 81/119 ≈ 0.681 —— iou=0.7 时两者都保留
        assert onnx_models._nms_xyxy(boxes, scores, 0.7).tolist() == [0, 1, 2]
        # iou=0.5 时第二框被抑制（贪心 NMS，按 score 降序）
        assert onnx_models._nms_xyxy(boxes, scores, 0.5).tolist() == [0, 2]


# --------------------------------------------------------------------------- #
# CLI 接入点
# --------------------------------------------------------------------------- #

class TestCliOnnxFlags:
    @pytest.mark.parametrize("mod,args", [
        ("birddb.py", ["process", "--help"]),
        ("species_bt.py", ["--help"]),
        ("topiq_score.py", ["run", "--help"]),
    ])
    def test_help_mentions_onnx(self, mod, args):
        p = subprocess.run([PY, os.path.join(HERE, mod)] + args, cwd=HERE,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=180)
        out = (p.stdout or "") + (p.stderr or "")
        assert p.returncode == 0, out[-800:]
        assert "--onnx" in out, out[-400:]


# --------------------------------------------------------------------------- #
# 已导出 ONNX 的结构检查（未导出则 skip）
# --------------------------------------------------------------------------- #

def _need(name):
    p = ART[name]
    if not HAVE_ORT:
        pytest.skip("onnxruntime 未安装")
    if not os.path.isfile(p):
        pytest.skip("ONNX 未导出: %s（python onnx_export.py --only ...）" % p)
    return p


class TestArtifacts:
    def test_yolo_dynamic_io(self):
        _need("yolo1280")
        import numpy as np
        import onnxruntime as ort
        s = ort.InferenceSession(ART["yolo1280"], providers=["CPUExecutionProvider"])
        i = s.get_inputs()[0]; o = s.get_outputs()[0]
        assert i.shape[1] == 3
        # 必须动态：birddb 默认 rect=True 产生非正方形输入 (864x1280)
        assert isinstance(i.shape[2], str) and isinstance(i.shape[3], str), i.shape
        # output0 的通道维在 dynamic export 里被命名成 "Concatoutput0_dim_1"，运行时是 84；
        # 用一次最小输入的运行来证实（同时验证动态空间维可用）
        assert isinstance(o.shape[2], str), o.shape
        out = s.run(None, {i.name: np.zeros((1, 3, 320, 320), np.float32)})[0]
        assert out.shape[:2] == (1, 84), out.shape
        assert os.path.getsize(ART["yolo640"]) > 1_000_000

    def test_birdtrace_io(self):
        _need("birdtrace")
        import onnxruntime as ort
        s = ort.InferenceSession(ART["birdtrace"], providers=["CPUExecutionProvider"])
        i = s.get_inputs()[0]; o = s.get_outputs()[0]
        assert isinstance(i.shape[0], str), i.shape
        assert list(i.shape[1:]) == [3, 384, 384]
        assert isinstance(o.shape[0], str) and o.shape[1] == 10480, o.shape

    def test_topiq_io(self):
        _need("topiq")
        import onnxruntime as ort
        s = ort.InferenceSession(ART["topiq"], providers=["CPUExecutionProvider"])
        i = s.get_inputs()[0]; o = s.get_outputs()[0]
        assert isinstance(i.shape[0], str), i.shape
        assert list(i.shape[1:]) == [3, 384, 384]
        assert o.shape == [i.shape[0], 1] or list(o.shape[1:]) == [1], o.shape


# --------------------------------------------------------------------------- #
# 慢速：PT vs ORT 数值对拍（需 BIRDLIB_ONNX_PARITY=1 且已导出/有 DB）
# --------------------------------------------------------------------------- #

slow = pytest.mark.skipif(not SLOW, reason="set BIRDLIB_ONNX_PARITY=1 to run slow parity tests")


@slow
class TestParity:
    def test_topiq_random_input(self):
        _need("topiq")
        import numpy as np
        import torch
        import topiq_score
        torch.set_num_threads(6)
        model, _ = topiq_score.load_model(); model.eval()
        onnx = onnx_models.TopiqOnnx(threads=6)
        torch.manual_seed(0)
        x = torch.rand(2, 3, 384, 384)
        with torch.no_grad():
            pt = model(x, return_mos=True).float().numpy().reshape(-1)
        on = onnx.score_nchw(x.numpy())
        err = float(np.abs(pt - on).max())
        assert err < 1e-4, err

    def test_birdtrace_random_input_dynamic_batch(self):
        _need("birdtrace")
        import numpy as np
        import torch
        import species_bt
        torch.set_num_threads(6)
        model, _ = species_bt.load_model(); model.eval()
        onnx = onnx_models.BirdTraceOnnx(threads=6)
        torch.manual_seed(0)
        x = torch.randn(2, 3, 384, 384)
        with torch.no_grad():
            pt = model(x).float().numpy()
        on = onnx.logits(x.numpy())
        err = float(np.abs(pt - on).max())
        assert err < 1e-2, err
        assert np.array_equal(pt.argmax(1), on.argmax(1))

    def test_yolo_one_real_photo(self):
        _need("yolo1280")
        if not os.path.isfile(os.path.join(HERE, "鸟片库.db")):
            pytest.skip("数据库不存在")
        import numpy as np
        import torch
        import sys as _sys
        _sys.path.insert(0, HERE)
        import birddb
        import onnx_benchmark as B
        from ultralytics import YOLO
        torch.set_num_threads(6)
        con = B.reading_db()
        row = None
        for r in con.execute("SELECT id,path,ext FROM photos WHERE online=1 AND status='bird' "
                             "AND box IS NOT NULL ORDER BY id LIMIT 8"):
            row = dict(r)
            img = birddb.load_preview(row["path"], row["ext"])
            if img is not None and getattr(img, "size", 0):
                break
        con.close()
        if row is None:
            pytest.skip("没有可读的真实鸟片")
        yolo = YOLO(birddb.MODEL)
        onnx = onnx_models.YoloOnnx(threads=6)
        pt = B._pt_yolo(yolo, img, 1280, 0.30)
        on = onnx.detect(img, imgsz=1280, conf=0.30)
        assert len(pt) == len(on), (len(pt), len(on))
        m = B._match(pt, on, 0.5)
        assert len(m) == len(pt), (len(pt), len(m))
        if pt:
            assert max(abs(a["conf"] - b["conf"]) for a, b in zip(pt, on)) < 1e-3
            assert max(max(abs(x - y) for x, y in zip(a["box"], b["box"]))
                       for a, b in zip(pt, on)) < 0.05
