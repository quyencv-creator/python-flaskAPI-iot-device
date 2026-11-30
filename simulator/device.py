"""Giả lập ESP32 / Arduino nói chuyện qua MQTT (giống PubSubClient trên ESP32).

Biến môi trường:
  MQTT_HOST, MQTT_PORT, TOPIC_PREFIX, DEVICE_ID, DEVICE_TYPE (esp32|arduino), LOCATION,
  INTERVAL (giây gửi số đo), ACTUATORS ("light:Đèn,fan:Quạt"), BASE_TEMP, BASE_HUM
"""
import json
import math
import os
import random
import time

import paho.mqtt.client as mqtt

HOST = os.environ.get("MQTT_HOST", "localhost")
PORT = int(os.environ.get("MQTT_PORT", "1883"))
PREFIX = os.environ.get("TOPIC_PREFIX", "home")
DEVICE_ID = os.environ.get("DEVICE_ID", "esp32-01")
DEVICE_TYPE = os.environ.get("DEVICE_TYPE", "esp32")
LOCATION = os.environ.get("LOCATION", "Phòng khách")
INTERVAL = float(os.environ.get("INTERVAL", "5"))
BASE_T = float(os.environ.get("BASE_TEMP", "28"))
BASE_H = float(os.environ.get("BASE_HUM", "65"))
ACTUATORS = [
    {"key": k, "name": n, "kind": k if k in ("light", "fan", "ac") else "relay"}
    for k, n in (p.split(":", 1) for p in os.environ.get("ACTUATORS", "light:Đèn").split(",") if p)
]

BASE = f"{PREFIX}/{DEVICE_ID}"
state = {a["key"]: False for a in ACTUATORS}  # tương đương chân GPIO của relay


def log(msg):
    print(f"[{DEVICE_TYPE}:{DEVICE_ID}] {msg}", flush=True)


def read_sensor(t0):
    """Giả lập DHT22: dao động sin + nhiễu; quạt/điều hoà bật thì mát hơn."""
    phase = (time.time() - t0) / 300
    cooling = (1.5 if state.get("fan") else 0) + (4 if state.get("ac") else 0)
    temp = BASE_T + 2 * math.sin(phase) - cooling + random.uniform(-0.3, 0.3)
    hum = BASE_H + 8 * math.cos(phase) + random.uniform(-1.5, 1.5)
    return round(temp, 2), round(max(0, min(100, hum)), 1)


def on_connect(client, userdata, flags, reason_code, properties):
    log(f"kết nối broker: {reason_code}")
    client.publish(f"{BASE}/status", "online", qos=1, retain=True)
    client.publish(f"{BASE}/config", json.dumps(
        {"type": DEVICE_TYPE, "name": DEVICE_ID, "location": LOCATION, "actuators": ACTUATORS},
        ensure_ascii=False), qos=1, retain=True)
    for key, on in state.items():
        client.publish(f"{BASE}/{key}/state", "ON" if on else "OFF", qos=1, retain=True)
    client.subscribe(f"{BASE}/+/set", qos=1)  # nhận lệnh bật/tắt (retained => có ngay lệnh cuối)


def on_message(client, userdata, msg):
    key = msg.topic.split("/")[-2]
    if key not in state:
        return
    on = msg.payload.decode().strip().upper() == "ON"
    state[key] = on  # digitalWrite(RELAY_PIN, on)
    log(f"{key} -> {'BẬT' if on else 'TẮT'}")
    client.publish(f"{BASE}/{key}/state", "ON" if on else "OFF", qos=1, retain=True)


def main():
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    # Last Will: broker tự đánh dấu offline khi thiết bị mất kết nối đột ngột
    client.will_set(f"{BASE}/status", "offline", qos=1, retain=True)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 30)
    while True:
        try:
            client.connect(HOST, PORT, keepalive=15)
            break
        except OSError as e:
            log(f"chờ broker... ({e})")
            time.sleep(2)
    client.loop_start()

    t0 = time.time()
    while True:
        if client.is_connected():
            t, h = read_sensor(t0)
            client.publish(f"{BASE}/telemetry", json.dumps({"temperature": t, "humidity": h}), qos=1)
            log(f"gửi T={t}°C H={h}%")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
