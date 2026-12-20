"""
[라즈베리파이 5] 얼굴 검출 AIoT 디바이스
카메라 -> MediaPipe Face Detector -> face_count / last_seen -> nCube Thyme TAS(3105) -> Mobius(seat_status)

실행:  python seat_face_device.py            (카메라)
       python seat_face_device.py --show     (미리보기 창)
       python seat_face_device.py --fake     (카메라 없이 시나리오 데이터 전송, 연결 테스트용)
"""
import argparse, json, os, socket, time, urllib.request
from datetime import datetime

TAS_HOST, TAS_PORT = "127.0.0.1", 3105      # nCube Thyme TAS
CTNAME = "seat_status"                      # conf.js의 컨테이너 이름과 동일해야 함
SEAT_ID = 1
MODEL_PATH = "blaze_face_short_range.tflite"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/"
             "blaze_face_short_range/float16/1/blaze_face_short_range.tflite")


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


class TasClient:
    """nCube TAS 소켓 전송 (기존 sendCIN 구조와 동일: {'ctname','con'} + '<EOF>')"""
    def __init__(self):
        self.sock = None

    def _connect(self):
        while True:
            try:
                self.sock = socket.create_connection((TAS_HOST, TAS_PORT), timeout=5)
                print(f"[TAS] connected {TAS_HOST}:{TAS_PORT}")
                return
            except OSError as e:
                print(f"[TAS] 연결 실패({e}), 2초 후 재시도 - node thyme.js 실행 확인")
                time.sleep(2)

    def send_cin(self, ctname, con_dict):
        msg = json.dumps({"ctname": ctname, "con": json.dumps(con_dict, ensure_ascii=False)}) + "<EOF>"
        for _ in range(2):
            if self.sock is None:
                self._connect()
            try:
                self.sock.sendall(msg.encode("utf-8"))
                return
            except OSError:
                self.sock = None


def fake_face_count(t0):
    """--fake: 15초 착석 -> 80초 이탈 -> 10초 착석 반복"""
    s = (time.time() - t0) % 105
    return 1 if (s < 15 or s >= 95) else 0


def build_detector():
    import mediapipe as mp
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision
    if not os.path.exists(MODEL_PATH):
        print("[MODEL] 모델 다운로드 중...")
        urllib.request.urlretrieve(MODEL_URL, MODEL_PATH)
    opts = vision.FaceDetectorOptions(
        base_options=mpp.BaseOptions(model_asset_path=MODEL_PATH),
        running_mode=vision.RunningMode.VIDEO,
        min_detection_confidence=0.5)
    return mp, vision.FaceDetector.create_from_options(opts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--interval", type=float, default=1.0, help="전송 주기(초)")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--fake", action="store_true")
    a = ap.parse_args()

    tas = TasClient()
    last_seen = now_iso()          # 시작 시각을 초기 last_seen으로 사용
    t0 = time.time()
    last_sent = 0.0

    if a.fake:
        while True:
            fc = fake_face_count(t0)
            if fc > 0:
                last_seen = now_iso()
            tas.send_cin(CTNAME, {"seat": SEAT_ID, "face_count": fc, "last_seen": last_seen, "ts": now_iso()})
            print(f"[FAKE] face_count={fc} last_seen={last_seen}")
            time.sleep(a.interval)

    import cv2
    mp, detector = build_detector()
    cap = cv2.VideoCapture(a.camera)
    if not cap.isOpened():
        raise SystemExit("카메라를 열 수 없습니다 (--camera 번호 확인)")

    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        res = detector.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb),
                                        int(time.time() * 1000))
        fc = len(res.detections)
        if fc > 0:
            last_seen = now_iso()

        if a.show:
            for d in res.detections:
                b = d.bounding_box
                cv2.rectangle(frame, (b.origin_x, b.origin_y),
                              (b.origin_x + b.width, b.origin_y + b.height), (0, 255, 0), 2)
            cv2.putText(frame, f"face_count={fc}", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
            cv2.imshow("seat camera", frame)
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

        if time.time() - last_sent >= a.interval:
            payload = {"seat": SEAT_ID, "face_count": fc, "last_seen": last_seen, "ts": now_iso()}
            tas.send_cin(CTNAME, payload)
            print(f"[SEND] {payload}")
            last_sent = time.time()


if __name__ == "__main__":
    main()
