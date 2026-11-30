# Kiến trúc – Mini Smart Home / Trạm quan trắc thời tiết

## Tổng quan

```
 ESP32 / Arduino (sim)            Mosquitto broker              Flask
 ┌──────────────┐  telemetry  ┌───────────────────┐  subscribe ┌──────────────┐     ┌────────────┐
 │ esp32-*      │────────────▶│                   │───────────▶│ ingest worker│────▶│ PostgreSQL │
 │ arduino-*    │  state/     │   mqtt :1883      │            └──────────────┘     └─────▲──────┘
 │              │  status/LWT │                   │  publish   ┌──────────────┐           │
 │              │◀────────────│                   │◀───────────│ api :5000    │───────────┘
 └──────────────┘  .../set    └───────────────────┘   .../set  └──────▲───────┘
                                                                      │ REST (poll 3s)
                                                              Trình duyệt / điện thoại
```

Thiết bị **chỉ nói MQTT**. Web/điện thoại **chỉ nói REST**. Flask là cầu nối.

## Thành phần

| Container | Công nghệ | Vai trò |
|---|---|---|
| `mqtt` | Eclipse Mosquitto 2 | Broker MQTT |
| `ingest` | Python + paho-mqtt + SQLAlchemy (`api/mqtt_ingest.py`) | Subscribe topic thiết bị, ghi DB |
| `api` | Flask 3 + Gunicorn (`api/app.py`) | REST cho dashboard, publish lệnh `set`, phục vụ dashboard |
| `db` | PostgreSQL 16 | Lưu thiết bị, số đo, công tắc |
| `esp32-*`, `arduino-*` | `simulator/device.py` + paho-mqtt | Giả lập cảm biến DHT22 + relay |

## MQTT topics (prefix `home`)

| Topic | Hướng | Payload | Retained | QoS |
|---|---|---|---|---|
| `home/<dev>/telemetry` | thiết bị → server | `{"temperature":..,"humidity":..}` | không | 1 |
| `home/<dev>/config` | thiết bị → server | `{type,name,location,actuators[]}` | có | 1 |
| `home/<dev>/status` | thiết bị → server | `online` / `offline` (Last Will) | có | 1 |
| `home/<dev>/<act>/state` | thiết bị → server | `ON` / `OFF` – trạng thái thật | có | 1 |
| `home/<dev>/<act>/set` | server → thiết bị | `ON` / `OFF` – lệnh | có | 1 |

- `set` là retained ⇒ thiết bị khởi động lại vẫn nhận lệnh cuối cùng.
- Last Will ⇒ thiết bị rớt mạng, sau ~1.5×keepalive broker tự phát `offline`.
- Ingest dùng `clean_session=False` + client id cố định ⇒ không mất tin QoS1 khi worker restart.

## Mô hình dữ liệu

- **devices**: `id`, `type`, `name`, `location`, `status` (online/offline), `last_seen`
- **readings**: `id`, `device_id`, `temperature`, `humidity`, `created_at`
- **actuators**: `id` (`<dev>:<key>`), `device_id`, `key`, `name`, `kind`, `desired_state`, `reported_state`, `updated_at`

Mô hình *desired / reported* (device shadow): dashboard đặt `desired_state` → API publish `set` → thiết bị bật relay → publish `state` → ingest ghi `reported_state`. Khác nhau ⇒ UI hiện "đang chờ".

## REST API (cho dashboard)

| Method | Path | Mô tả |
|---|---|---|
| GET | `/api/devices` | Thiết bị + số đo mới nhất + online |
| GET | `/api/readings?device_id=&limit=` | Lịch sử số đo |
| GET | `/api/actuators` | Danh sách công tắc |
| PUT | `/api/actuators/<id>` | `{state: true/false}` → publish MQTT |
| GET | `/health` | Healthcheck |

## Quyết định chính

- **MQTT cho thiết bị, REST cho người dùng**: MQTT nhẹ, giữ kết nối, đẩy lệnh tức thì, có QoS/LWT/retained — chuẩn của IoT (ESP32 dùng `PubSubClient`).
- **Ingest tách container riêng**: API scale độc lập, worker giữ 1 kết nối subscribe duy nhất (không trùng tin khi chạy nhiều worker gunicorn).
- **Dashboard poll REST 3s**: đơn giản; có thể nâng cấp SSE/WebSocket hoặc MQTT-over-WebSocket.
- **`db.create_all()`** khi khởi động, chưa dùng Alembic (đổi schema ⇒ `docker compose down -v`).

## Hạn chế / việc tiếp theo

- Broker đang `allow_anonymous` — production cần username/password hoặc TLS + client cert.
- Chưa có đăng nhập cho dashboard.
- Dữ liệu time-series lớn nên cân nhắc TimescaleDB / InfluxDB.

## Chạy

```bash
docker compose up --build
# mở http://localhost:5000 (trên điện thoại: http://<IP-máy>:5000)
# xem MQTT: docker compose exec mqtt mosquitto_sub -t 'home/#' -v
```
