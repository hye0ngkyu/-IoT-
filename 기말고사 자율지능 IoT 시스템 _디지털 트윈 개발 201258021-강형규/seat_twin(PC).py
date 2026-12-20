"""
[PC] 판단 모듈 + Minecraft 디지털 트윈
Mobius subscription(MQTT 알림) 수신 -> 부재 시간으로 3단계 상태 판정
-> 상태가 바뀔 때만 좌석 블록 색 변경(mcpi) + 판정 결과를 Mobius(seat_state)에 기록

실행:  python seat_twin.py                 (T1=10초, T2=60초)
       python seat_twin.py --t1 5 --t2 20  (시연용으로 짧게)
"""
import argparse, json
from datetime import datetime

import requests
import paho.mqtt.client as mqtt

# ========= Mobius / MQTT 설정 (내 서버 값으로 수정) =========
MOBIUS_HOST = "127.0.0.1"
HTTP_PORT = 7579
CSE_BASE = "Mobius"
CSE_ID = "Mobius2"
MQTT_HOST = MOBIUS_HOST
MQTT_PORT = 1883
AE_NAME = "test"                 # conf.js의 AE 이름과 동일
AE_ID = f"S{AE_NAME}"
CNT_STATUS = "seat_status"         # 디바이스가 올리는 컨테이너
CNT_STATE = "seat_state"           # 판정 결과를 기록하는 컨테이너
SUB_RN = "sub_seat"
CLIENT_ID = "seat_twin"

# ========= Minecraft 좌석 설정 =========
# 수업 노트북(Section 4)의 set_pos_offset 방식: 게임 안에서 F3으로 확인한 내 좌표를 넣으면 보정값이 자동 계산됨
PLAYER_NAME = "khk6126"      # Tab 키로 확인
CALIB_GAME_POS = (82, 68, -838)            # 지금 내 캐릭터가 서 있는 게임 좌표 (F3 화면)
X_OFFSET = Y_OFFSET = Z_OFFSET = 0

def set_pos_offset(x, y, z, player_name):
    global X_OFFSET, Y_OFFSET, Z_OFFSET
    eid = mc.getPlayerEntityId(player_name)
    p = mc.entity.getTilePos(eid)
    X_OFFSET, Y_OFFSET, Z_OFFSET = p.x - x, p.y - y, p.z - z
    print(f"Set Offsets: X={X_OFFSET} Y={Y_OFFSET} Z={Z_OFFSET}")

def correct_pos(x, y, z):
    return x + X_OFFSET, y + Y_OFFSET, z + Z_OFFSET

SEATS = {1: (82, 68, -835)}              # 좌석번호 -> 게임 좌표 (좌석 블록을 놓을 위치로 수정)
BLOCK = {                                # (블록ID, data) 양털
    "사용 중": (35, 5),                  # 초록
    "잠시 비움": (35, 4),                # 노랑
    "장시간 비움": (35, 14),             # 빨강
}

T1, T2 = 10, 60
prev_state = {}
mc = None


def decide(face_count, last_seen, ts, t1=None, t2=None):
    """논문 식(1): 부재 시간 = ts - last_seen (둘 다 디바이스 시계 기준)"""
    t1 = T1 if t1 is None else t1
    t2 = T2 if t2 is None else t2
    if face_count > 0:
        return "사용 중", 0.0
    absent = (datetime.fromisoformat(ts) - datetime.fromisoformat(last_seen)).total_seconds()
    if absent >= t2:
        return "장시간 비움", absent
    if absent >= t1:
        return "잠시 비움", absent
    return "사용 중", absent


def ensure_subscription():
    url = f"http://{MOBIUS_HOST}:{HTTP_PORT}/{CSE_BASE}/{AE_NAME}/{CNT_STATUS}"
    headers = {"Accept": "application/json", "X-M2M-RI": "ri-sub", "X-M2M-Origin": AE_ID,
               "Content-Type": "application/vnd.onem2m-res+json; ty=23"}
    payload = {"m2m:sub": {"rn": SUB_RN, "enc": {"net": [3]},
                           "nu": [f"mqtt://{MQTT_HOST}/{AE_ID}?ct=json"], "exc": 0}}
    r = requests.post(url, headers=headers, json=payload, timeout=5)
    print("[SUB]", {201: "created", 409: "already exists -> OK"}.get(r.status_code, f"{r.status_code} {r.text}"))


def record_state(seat, state, absent):
    """판정 결과를 Mobius seat_state에 cin으로 기록 (피드백/다른 앱 조회용)"""
    url = f"http://{MOBIUS_HOST}:{HTTP_PORT}/{CSE_BASE}/{AE_NAME}/{CNT_STATE}"
    headers = {"Accept": "application/json", "X-M2M-RI": "ri-state", "X-M2M-Origin": AE_ID,
               "Content-Type": "application/vnd.onem2m-res+json; ty=4"}
    con = json.dumps({"seat": seat, "state": state, "absent_sec": round(absent, 1)}, ensure_ascii=False)
    try:
        requests.post(url, headers=headers, json={"m2m:cin": {"con": con}}, timeout=5)
    except requests.RequestException as e:
        print(f"[STATE-ERROR] {e}")


def on_message(client, userdata, msg):
    try:
        sgn = json.loads(msg.payload.decode())["pc"]["m2m:sgn"]
        if "nev" not in sgn:                       # 구독 검증 메시지 등은 무시
            return
        con = sgn["nev"]["rep"]["m2m:cin"]["con"]
        d = json.loads(con) if isinstance(con, str) else con
        seat = int(d["seat"])
        state, absent = decide(int(d["face_count"]), d["last_seen"], d["ts"])
        print(f"[NOTI] seat={seat} face_count={d['face_count']} absent={absent:.0f}s -> {state}")

        if prev_state.get(seat) != state:          # 상태가 바뀔 때만 갱신
            bid, data = BLOCK[state]
            x, y, z = correct_pos(*SEATS[seat])
            mc.setBlock(x, y, z, bid, data)
            mc.postToChat(f"[seat {seat}] {prev_state.get(seat, '-')} -> {state}")
            record_state(seat, state, absent)
            prev_state[seat] = state
            print(f"[MC] seat {seat}: {state} -> setBlock({x},{y},{z},{bid},{data})")
    except Exception as e:
        print(f"[ERROR] {e}")


def main():
    global T1, T2, mc
    ap = argparse.ArgumentParser()
    ap.add_argument("--t1", type=float, default=10)
    ap.add_argument("--t2", type=float, default=60)
    a = ap.parse_args()
    T1, T2 = a.t1, a.t2
    print(f"T1={T1}s, T2={T2}s")

    from mcpi.minecraft import Minecraft
    mc = Minecraft.create()                         # 같은 PC면 기본값, 아니면 ("주소", 4711)
    set_pos_offset(*CALIB_GAME_POS, "khk6126")
    ensure_subscription()

    try:    # paho-mqtt 2.x
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID, clean_session=True)
    except AttributeError:   # paho-mqtt 1.x
        client = mqtt.Client(client_id=CLIENT_ID, clean_session=True)
    client.on_message = on_message
    client.connect(MQTT_HOST, MQTT_PORT, 60)
    topic = f"/oneM2M/req/{CSE_ID}/{AE_ID}/json"
    client.subscribe(topic, qos=0)
    print(f"[MQTT] Subscribed: {topic}")
    client.loop_forever()


if __name__ == "__main__":
    main()
