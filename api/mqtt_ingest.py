"""MQTT ingest worker: subscribe các topic của thiết bị và ghi vào PostgreSQL.

Topics (prefix mặc định "home"):
  home/<device>/telemetry        JSON {temperature, humidity}          thiết bị -> server
  home/<device>/config           JSON {type, location, actuators[]}    retained, thiết bị khai báo
  home/<device>/status           "online" | "offline" (Last Will)      retained
  home/<device>/<actuator>/state "ON" | "OFF"                          retained, trạng thái thật
  home/<device>/<actuator>/set   "ON" | "OFF"                          server -> thiết bị (do app.py publish)
"""
import json
import time

import paho.mqtt.client as mqtt

from app import (MQTT_HOST, MQTT_PORT, TOPIC_PREFIX, Actuator, Device, Reading,
                 app, db, now, touch_device)


def log(msg):
    print(f"[ingest] {msg}", flush=True)


def handle(topic, payload):
    parts = topic.split("/")
    if len(parts) < 3 or parts[0] != TOPIC_PREFIX:
        return
    device_id, kind = parts[1], parts[2]

    if len(parts) == 3 and kind == "telemetry":
        data = json.loads(payload)
        touch_device(device_id)
        db.session.add(Reading(device_id=device_id, temperature=float(data["temperature"]),
                               humidity=float(data["humidity"])))

    elif len(parts) == 3 and kind == "config":
        data = json.loads(payload)
        dev = touch_device(device_id, data.get("type"))
        dev.location = data.get("location", dev.location)
        dev.name = data.get("name", dev.name)
        for it in data.get("actuators", []):
            aid = f"{device_id}:{it['key']}"
            if db.session.get(Actuator, aid) is None:
                db.session.add(Actuator(id=aid, device_id=device_id, key=it["key"],
                                        name=it.get("name", it["key"]),
                                        kind=it.get("kind", "relay"), desired_state=False))

    elif len(parts) == 3 and kind == "status":
        dev = touch_device(device_id)
        dev.status = payload.strip()

    elif len(parts) == 4 and parts[3] == "state":
        act = db.session.get(Actuator, f"{device_id}:{kind}")
        if act is None:
            return
        act.reported_state = payload.strip().upper() == "ON"
        act.updated_at = now()
        touch_device(device_id)
    else:
        return
    db.session.commit()


def on_connect(client, userdata, flags, reason_code, properties):
    log(f"kết nối broker: {reason_code}")
    client.subscribe(f"{TOPIC_PREFIX}/+/telemetry", qos=1)
    client.subscribe(f"{TOPIC_PREFIX}/+/config", qos=1)
    client.subscribe(f"{TOPIC_PREFIX}/+/status", qos=1)
    client.subscribe(f"{TOPIC_PREFIX}/+/+/state", qos=1)


def on_message(client, userdata, msg):
    with app.app_context():
        try:
            handle(msg.topic, msg.payload.decode())
        except Exception as e:  # payload lỗi không được làm chết worker
            db.session.rollback()
            log(f"bỏ qua {msg.topic}: {e!r}")


def main():
    # clean_session=False + client_id cố định: broker giữ tin QoS1 khi worker restart
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="flask-ingest",
                         clean_session=False)
    client.on_connect = on_connect
    client.on_message = on_message
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as e:
            log(f"chờ broker... ({e})")
            time.sleep(2)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
