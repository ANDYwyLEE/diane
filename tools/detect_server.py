"""noa's detector (YOLOv9c trained on COCO's 80 classes and this site's own: tractor, fox, badger, roe deer, wild
boar, donkey, rabbit, raccoon, animal) as a small server for Diane: one JPEG path per line on standard input, one
JSON line of detections on standard output. It runs under noa's Python (Ultralytics, torch with CUDA), so Diane's
own environment needs neither.

    detect_server.py MODEL [--imgsz N] [--conf C] [--device D]
"""
import argparse
import json
import sys
import time


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--imgsz", type=int, default=0, help="0: the model's own")
    ap.add_argument("--conf", type=float, default=0.20)
    ap.add_argument("--device", default="0")
    a = ap.parse_args()
    from ultralytics import YOLO
    model = YOLO(a.model)
    imgsz = a.imgsz or int((model.overrides.get("imgsz") or 640) if not isinstance(model.overrides.get("imgsz"), (list, tuple)) else model.overrides["imgsz"][0])
    names = model.names
    print(json.dumps({"ready": True, "imgsz": imgsz, "classes": len(names)}), flush=True)
    for line in sys.stdin:
        path = line.strip()
        if not path:
            continue
        t = time.monotonic()
        try:
            r = model.predict(path, imgsz=imgsz, conf=a.conf, device=a.device, verbose=False)[0]
            h, w = r.orig_shape
            out = []
            for box, cls, conf in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist(), r.boxes.conf.tolist()):
                x0, y0, x1, y1 = box
                out.append({"name": str(names[int(cls)]).lower(), "conf": round(float(conf), 3),
                            "box": [round(x0 / w, 4), round(y0 / h, 4), round((x1 - x0) / w, 4), round((y1 - y0) / h, 4)]})
            print(json.dumps({"ok": True, "detections": out, "ms": int((time.monotonic() - t) * 1000)}), flush=True)
        except Exception as e:  # one bad picture must not end the server
            print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}), flush=True)


if __name__ == "__main__":
    main()
