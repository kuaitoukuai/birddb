# -*- coding: utf-8 -*-
"""onnx_models.py —— 三个本地模型的可选 ONNX Runtime 后端（P1 推理加速）

覆盖：
  * YOLO11n 检测   —— birddb.py MODEL (yolo11n.pt)      → _external/onnx/yolo11n_{1280,640}.onnx
  * BirdTrace FastViT-MA36 物种识别（species_bt.py）      → _external/onnx/birdtrace_fastvit_ma36_10k.onnx
  * TOPIQ CFANet 美学评分（topiq_score.py）              → _external/onnx/topiq_cfanet_iaa_ava_res50.onnx

设计原则：
  1. 只做**可选**后端：不导入本项目其它业务模块（除了默认路径常量），原 PyTorch 路径保持不动。
  2. 三个 wrapper 分别提供：
        YoloOnnx.detect(img_bgr, imgsz, conf)   -> [{"conf","cls","box":[x1,y1,x2,y2]}]
        BirdTraceOnnx.logits(nchw_float32)      -> (B, 10480) float32
        TopiqOnnx.score_nchw(nchw_float32)      -> (B,) float32 MOS
     其中 BirdTrace/TOPIQ 的归一化/裁剪仍由调用方完成（与 PyTorch 路径共用同一份输入）。
  3. CPU 线程：调用方用 threads 显式传 ORT intra-op 线程数（inter-op 固定 1），
     与 torch.set_num_threads(T) 对齐做公平对比。
  4. ONNX 文件由 onnx_export.py 生成（opset 17，dynamo=False），文件在 _external/onnx/（gitignore）。

命令行自检：
    python onnx_models.py info
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ONNX_DIR = os.path.join(HERE, "_external", "onnx")
YOLO_ONNX_1280 = os.path.join(ONNX_DIR, "yolo11n_1280.onnx")
YOLO_ONNX_640 = os.path.join(ONNX_DIR, "yolo11n_640.onnx")
BIRDTRACE_ONNX = os.path.join(ONNX_DIR, "birdtrace_fastvit_ma36_10k.onnx")
TOPIQ_ONNX = os.path.join(ONNX_DIR, "topiq_cfanet_iaa_ava_res50.onnx")

# COCO 中鸟的类别号（ultralytics YOLO11 的 80 类顺序）
COCO_BIRD_CLASS = 14


def require_onnxruntime():
    try:
        import onnxruntime as ort
    except ImportError as exc:  # pragma: no cover - depends on env
        raise RuntimeError(
            "onnxruntime 未安装：pip install onnxruntime（当前 Python: %s）" % _py_exe()
        ) from exc
    return ort


def _py_exe():
    import sys
    return sys.executable


def make_session(path, threads=None, providers=None, graph_optimization="all"):
    """创建 CPU ORT session。

    threads: intra-op 线程数；None/0 表示让 ORT 用默认（全部核）。做基准时请显式传值。
    inter-op 固定 1；执行模式 sequential，避免并行分支带来额外抖动。
    """
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(
            "缺少 ONNX 模型：%s\n请先运行: python onnx_export.py --only all" % path
        )
    ort = require_onnxruntime()
    so = ort.SessionOptions()
    so.intra_op_num_threads = int(threads) if threads else 0
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.graph_optimization_level = (
        ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if graph_optimization == "all"
        else ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    )
    so.log_severity_level = 3
    return ort.InferenceSession(path, sess_options=so,
                                providers=list(providers or ["CPUExecutionProvider"]))


def _session_io(sess):
    ins = [(i.name, list(i.shape), i.type) for i in sess.get_inputs()]
    outs = [(o.name, list(o.shape), o.type) for o in sess.get_outputs()]
    return ins, outs


# --------------------------------------------------------------------------- #
# YOLO11
# --------------------------------------------------------------------------- #

def letterbox(img, new_shape=(1280, 1280), scaleup=True, stride=32, auto=False,
              color=(114, 114, 114)):
    """与 ultralytics.data.augment.LetterBox 相同的方形 letterbox（BGR uint8）。

    返回 (letterboxed_img, ratio, (left, top))。
    """
    import cv2
    import numpy as np
    if isinstance(new_shape, int):
        new_shape = (new_shape, new_shape)
    h, w = img.shape[:2]
    r = min(new_shape[0] / h, new_shape[1] / w)
    if not scaleup:
        r = min(r, 1.0)
    new_unpad = (round(w * r), round(h * r))
    dw, dh = new_shape[1] - new_unpad[0], new_shape[0] - new_unpad[1]
    if auto:
        dw, dh = float(np.mod(dw, stride)), float(np.mod(dh, stride))
    dw, dh = dw / 2.0, dh / 2.0
    left, right = round(dw - 0.1), round(dw + 0.1)
    top, bottom = round(dh - 0.1), round(dh + 0.1)
    if (w, h) != new_unpad:
        img = cv2.resize(img, new_unpad, interpolation=cv2.INTER_LINEAR)
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return img, r, (left, top)


def scale_boxes(boxes, letterbox_shape, orig_shape):
    """与 ultralytics.utils.ops.scale_boxes 等价的逆变换（boxes: N×4 xyxy, ndarray/list）。

    不修改输入；返回新 ndarray。letterbox_shape=(H1,W1), orig_shape=(H0,W0)。
    """
    import numpy as np
    boxes = np.asarray(boxes, dtype=np.float32).copy()
    if boxes.size == 0:
        return boxes.reshape(-1, 4)
    img1_h, img1_w = letterbox_shape
    img0_h, img0_w = orig_shape
    gain = min(img1_h / img0_h, img1_w / img0_w)
    new_h, new_w = round(img0_h * gain), round(img0_w * gain)
    gain_y, gain_x = new_h / img0_h, new_w / img0_w
    pad_x = round((img1_w - new_w) / 2 - 0.1)
    pad_y = round((img1_h - new_h) / 2 - 0.1)
    boxes[:, [0, 2]] -= pad_x
    boxes[:, [1, 3]] -= pad_y
    boxes[:, [0, 2]] /= gain_x
    boxes[:, [1, 3]] /= gain_y
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, img0_w)
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, img0_h)
    return boxes


def _nms_xyxy(boxes, scores, iou_thres):
    """贪心 NMS（按 score 降序），与 torchvision.ops.nms 结果一致。"""
    import numpy as np
    order = np.argsort(-scores, kind="stable")
    keep = []
    while order.size:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        area_i = max(0.0, (boxes[i, 2] - boxes[i, 0])) * max(0.0, (boxes[i, 3] - boxes[i, 1]))
        area_r = np.maximum(0.0, boxes[rest, 2] - boxes[rest, 0]) * np.maximum(
            0.0, boxes[rest, 3] - boxes[rest, 1])
        iou = inter / np.maximum(area_i + area_r - inter, 1e-9)
        order = rest[iou <= iou_thres]
    return np.array(keep, dtype=np.int64)


def preprocess_yolo(img_bgr, imgsz, rect=True):
    """BGR 原图 → (blob[1,3,H,W] float32 RGB/255, letterbox_shape (H,W))。

    rect=True 复刻 ultralytics.predict 的默认 LetterBox(auto=True)（stride=32 最小矩形）；
    rect=False 是方形 letterbox（auto=False）。
    """
    import numpy as np
    boxed, r, pad = letterbox(img_bgr, (imgsz, imgsz), auto=bool(rect), stride=32)
    rgb = boxed[:, :, ::-1]
    blob = np.ascontiguousarray(rgb.transpose(2, 0, 1)[None]).astype(np.float32) / 255.0
    return blob, boxed.shape[:2]


def decode_yolo_output(out, lb_shape, orig_shape, conf=0.30, iou=0.7,
                       classes=(COCO_BIRD_CLASS,), max_det=300, return_all_classes=False):
    """YOLO 检测头输出 (B,84,N) → [{'conf','cls','box'}]（原图像素坐标）。

    语义对齐 ultralytics.non_max_suppression(multi_label=False, classes=..., max_det=300, iou=0.7)：
    argmax 单标签 → conf 阈值 → classes 过滤 → 按 conf 降序 → 按类偏移的贪心 NMS → scale_boxes 回原图。
    独立成函数是为了让 OpenVINO 等其它 runtime 复用同一份后处理（P1 可选实验）。
    """
    import numpy as np
    pred = np.asarray(out)
    if pred.ndim == 3:
        pred = pred[0].T                      # (B, 4+nc, N) → (N, 4+nc)
    if pred.shape[-1] < 5:
        raise RuntimeError("无法识别的 YOLO 输出形状: %r" % (tuple(np.asarray(out).shape),))
    boxes_xywh = pred[:, :4]
    cls_scores = pred[:, 4:]
    confs = cls_scores.max(axis=1)
    cls_ids = cls_scores.argmax(axis=1)
    sel = confs > conf
    if not return_all_classes and classes is not None:
        sel &= np.isin(cls_ids, list(classes))
    boxes_xywh, confs, cls_ids = boxes_xywh[sel], confs[sel], cls_ids[sel]
    if boxes_xywh.shape[0] == 0:
        return []
    xyxy = np.empty_like(boxes_xywh)
    xyxy[:, 0] = boxes_xywh[:, 0] - boxes_xywh[:, 2] / 2
    xyxy[:, 1] = boxes_xywh[:, 1] - boxes_xywh[:, 3] / 2
    xyxy[:, 2] = boxes_xywh[:, 0] + boxes_xywh[:, 2] / 2
    xyxy[:, 3] = boxes_xywh[:, 1] + boxes_xywh[:, 3] / 2
    order = np.argsort(-confs, kind="stable")[:30000]
    xyxy, confs, cls_ids = xyxy[order], confs[order], cls_ids[order]
    # ultralytics 的 NMS 是 class-aware：给每类的框加 cls*max_wh(7680) 的坐标偏移，
    # 不同类的高 IoU 框互不抑制（只保留 bird 一类时结果与旧版完全一致）。
    nms_boxes = xyxy + (cls_ids[:, None].astype(np.float32) * 7680.0)
    keep = _nms_xyxy(nms_boxes, confs, iou)[:max_det]
    xyxy, confs, cls_ids = xyxy[keep], confs[keep], cls_ids[keep]
    xyxy = scale_boxes(xyxy, lb_shape, orig_shape)
    return [{"conf": float(c), "cls": int(k), "box": [float(v) for v in b]}
            for b, c, k in zip(xyxy, confs, cls_ids)]


class YoloOnnx:
    """YOLO11 检测 ONNX Runtime 后端（CPU）。

    只复现 birddb 需要的推理语义：单张 BGR 图、letterbox、argmax 单标签、
    conf 阈值、按类过滤、NMS（iou=0.7，max_det=300）、xyxy 回映到原图。

    重要：ultralytics 8.4 的 predict 默认 rect=True，单张图走
    LetterBox(auto=True) 的最小矩形（stride 对齐）letterbox：
        5760x3840 原图 + imgsz=1280 → 实际输入 1280x864（不是 1280x1280）。
    所以导出的 ONNX 必须是动态空间维（dynamic=True），本类 detect 默认 rect=True；
    否则会像静态方图导出那样漏掉低置信度鸟框（已实测，见 P1 报告）。
    与 birddb.py 里 `YOLO(pt).predict(img, imgsz=..., conf=..., device='cpu')` + 只留
    "bird" 类的流程一致；tests / onnx_benchmark.py 里逐框对拍。
    """

    DEFAULT_IMGSZ = 1280

    def __init__(self, model_path=None, threads=None):
        self.path = model_path or YOLO_ONNX_1280
        self.session = make_session(self.path, threads=threads)
        ins, outs = _session_io(self.session)
        self.input_name = ins[0][0]
        self.output_name = outs[0][0]
        shape = ins[0][1]
        self.static_hw = (shape[2], shape[3]) if all(isinstance(v, int) for v in shape[2:4]) else None
        self.dynamic = self.static_hw is None
        self.default_imgsz = self.DEFAULT_IMGSZ
        self.threads = threads

    def preprocess(self, img_bgr, imgsz, rect=True):
        if not self.dynamic:
            if rect:
                raise ValueError("ONNX 模型是静态 %s 输入；rect=True 会产生变尺寸输入，"
                                 "请导出 dynamic=True 的 ONNX" % (self.static_hw,))
            if (imgsz, imgsz) != self.static_hw:
                raise ValueError("ONNX 模型输入尺寸是 %s，不能按 imgsz=%s 推理"
                                 % (self.static_hw, imgsz))
        return preprocess_yolo(img_bgr, imgsz, rect=rect)

    def detect(self, img_bgr, imgsz=None, conf=0.30, iou=0.7, classes=(COCO_BIRD_CLASS,),
               max_det=300, rect=True, return_all_classes=False):
        """返回 [{'conf': float, 'cls': int, 'box': [x1,y1,x2,y2]}]（原图像素坐标）。"""
        imgsz = int(imgsz or self.default_imgsz)
        blob, lb_shape = self.preprocess(img_bgr, imgsz, rect=rect)
        out = self.session.run([self.output_name], {self.input_name: blob})[0]
        return decode_yolo_output(out, lb_shape, img_bgr.shape[:2], conf=conf, iou=iou,
                                  classes=classes, max_det=max_det,
                                  return_all_classes=return_all_classes)


# --------------------------------------------------------------------------- #
# BirdTrace / TOPIQ
# --------------------------------------------------------------------------- #

class _OnnxNchwModel:
    """公共基类：NCHW float32 输入、单输出。子类定义默认路径。"""

    default_path = None

    def __init__(self, model_path=None, threads=None):
        self.path = model_path or self.default_path
        self.session = make_session(self.path, threads=threads)
        ins, outs = _session_io(self.session)
        self.input_name = ins[0][0]
        self.output_name = outs[0][0]
        self.input_shape = ins[0][1]
        self.output_shape = outs[0][1]
        self.dynamic = not all(isinstance(d, int) for d in self.input_shape)
        self.threads = threads

    def _run(self, x):
        import numpy as np
        x = np.asarray(x, dtype=np.float32)
        if x.ndim == 3:
            x = x[None]
        x = np.ascontiguousarray(x)
        return self.session.run([self.output_name], {self.input_name: x})[0]


class BirdTraceOnnx(_OnnxNchwModel):
    """BirdTrace FastViT-MA36：输入 (B,3,384,384) 已 ImageNet 归一化，输出 (B,10480) logits。"""
    default_path = BIRDTRACE_ONNX

    def logits(self, x):
        out = self._run(x)
        import numpy as np
        return np.asarray(out, dtype=np.float32)


class TopiqOnnx(_OnnxNchwModel):
    """TOPIQ CFANet：输入 (B,3,384,384) RGB 0~1（模型内部做 ImageNet 归一化），输出 (B,1) MOS。"""
    default_path = TOPIQ_ONNX

    def score_nchw(self, x):
        import numpy as np
        out = np.asarray(self._run(x), dtype=np.float32)
        return out.reshape(-1)

    def score_pil(self, pil):
        """与 topiq_score.score_one 完全相同的预处理：uint8 RGB → float32/255 → NCHW。"""
        import numpy as np
        t = np.asarray(pil).astype(np.float32) / 255.0
        x = np.ascontiguousarray(t.transpose(2, 0, 1)[None])
        return float(self.score_nchw(x)[0])


# --------------------------------------------------------------------------- #
# 自检 CLI
# --------------------------------------------------------------------------- #

def describe(path):
    """不加载权重的 ONNX 元数据（用 onnx 包读 protobuf）。"""
    import onnx
    import onnxruntime as ort
    m = onnx.load(path, load_external_data=False)
    g = m.graph
    opset = [(o.domain or "ai.onnx", o.version) for o in m.opset_import]
    size = os.path.getsize(path)
    return {
        "path": path,
        "bytes": size,
        "opset": opset,
        "ir_version": m.ir_version,
        "producer": (m.producer_name, m.producer_version),
        "inputs": [{"name": i.name, "shape": [d.dim_value if d.dim_value else d.dim_param
                                              for d in i.type.tensor_type.shape.dim],
                    "dtype": i.type.tensor_type.elem_type} for i in g.input],
        "outputs": [{"name": o.name, "shape": [d.dim_value if d.dim_value else d.dim_param
                                               for d in o.type.tensor_type.shape.dim],
                     "dtype": o.type.tensor_type.elem_type} for o in g.output],
        "nodes": len(g.node),
        "ort_version": ort.__version__,
    }


def info(paths=None):
    import json
    out = {}
    for p in (paths or [YOLO_ONNX_1280, YOLO_ONNX_640, BIRDTRACE_ONNX, TOPIQ_ONNX]):
        key = os.path.basename(p)
        if os.path.isfile(p):
            out[key] = describe(p)
        else:
            out[key] = {"path": p, "missing": True}
    return out


if __name__ == "__main__":
    import json
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "info":
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(info(), ensure_ascii=False, indent=2))
    else:
        print(__doc__)
