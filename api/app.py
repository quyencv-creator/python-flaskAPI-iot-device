import json
import os
from datetime import datetime, timedelta, timezone

from flask import Flask, abort, jsonify, request, send_from_directory
from flask_sqlalchemy import SQLAlchemy
import paho.mqtt.publish as mqtt_publish

db = SQLAlchemy()
MQTT_HOST = os.environ.get("MQTT_HOST", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
TOPIC_PREFIX = os.environ.get("TOPIC_PREFIX", "home")
OFFLINE_AFTER = timedelta(seconds=int(os.environ.get("OFFLINE_AFTER", "30")))


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class Device(db.Model):
    __tablename__ = "devices"
    id = db.Column(db.String(64), primary_key=True)
    type = db.Column(db.String(32), nullable=False, default="esp32")
    name = db.Column(db.String(128))
    location = db.Column(db.String(128))
    last_seen = db.Column(db.DateTime(timezone=True))
    status = db.Column(db.String(16), default="offline")  # từ MQTT Last Will


class Reading(db.Model):
    __tablename__ = "readings"
    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.String(64), db.ForeignKey("devices.id"), nullable=False, index=True)
    temperature = db.Column(db.Float)
    humidity = db.Column(db.Float)
    created_at = db.Column(db.DateTime(timezone=True), default=now, index=True)

    def to_dict(self):
        return {"id": self.id, "device_id": self.device_id, "temperature": self.temperature,
                "humidity": self.humidity, "created_at": iso(self.created_at)}


class Actuator(db.Model):
    __tablename__ = "actuators"
    id = db.Column(db.String(96), primary_key=True)  # "<device_id>:<key>"
    device_id = db.Column(db.String(64), db.ForeignKey("devices.id"), nullable=False, index=True)
    key = db.Column(db.String(32), nullable=False)
    name = db.Column(db.String(128))
    kind = db.Column(db.String(32), default="relay")
    desired_state = db.Column(db.Boolean, default=False, nullable=False)
    reported_state = db.Column(db.Boolean)
    updated_at = db.Column(db.DateTime(timezone=True), default=now)

    def to_dict(self):
        return {"id": self.id, "device_id": self.device_id, "key": self.key, "name": self.name,
                "kind": self.kind, "desired_state": self.desired_state,
                "reported_state": self.reported_state,
                "pending": self.reported_state != self.desired_state,
                "updated_at": iso(self.updated_at)}


def touch_device(device_id, dtype=None):
    dev = db.session.get(Device, device_id)
    if dev is None:
        dev = Device(id=device_id, type=dtype or "esp32", name=device_id)
        db.session.add(dev)
    if dtype:
        dev.type = dtype
    dev.last_seen = now()
    return dev


def create_app():
    app = Flask(__name__, static_folder="static")
    app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///iot.db")
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
    db.init_app(app)
    with app.app_context():
        db.create_all()

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/health")
    def health():
        db.session.execute(db.text("SELECT 1"))
        return {"status": "ok"}

    # ---------- Dashboard-facing ----------
    @app.get("/api/devices")
    def list_devices():
        out = []
        for d in Device.query.order_by(Device.id).all():
            last = Reading.query.filter_by(device_id=d.id).order_by(Reading.created_at.desc()).first()
            ls = d.last_seen.replace(tzinfo=d.last_seen.tzinfo or timezone.utc) if d.last_seen else None
            out.append({"id": d.id, "type": d.type, "name": d.name, "location": d.location,
                        "last_seen": iso(ls),
                        "status": d.status,
                        "online": d.status == "online" and bool(ls and now() - ls < OFFLINE_AFTER),
                        "latest": last.to_dict() if last else None})
        return jsonify(out)

    @app.get("/api/readings")
    def list_readings():
        q = Reading.query
        if request.args.get("device_id"):
            q = q.filter_by(device_id=request.args["device_id"])
        limit = min(int(request.args.get("limit", 60)), 1000)
        rows = q.order_by(Reading.created_at.desc()).limit(limit).all()
        return jsonify([r.to_dict() for r in reversed(rows)])

    @app.get("/api/actuators")
    def list_actuators():
        return jsonify([a.to_dict() for a in Actuator.query.order_by(Actuator.id).all()])

    @app.put("/api/actuators/<path:aid>")
    def set_actuator(aid):
        act = db.session.get(Actuator, aid) or abort(404)
        data = request.get_json(silent=True) or {}
        if "state" not in data:
            return {"error": "state is required"}, 400
        act.desired_state = bool(data["state"])
        act.updated_at = now()
        db.session.commit()
        # retained: thiết bị kết nối lại vẫn nhận được lệnh cuối cùng
        mqtt_publish.single(f"{TOPIC_PREFIX}/{act.device_id}/{act.key}/set",
                            payload="ON" if act.desired_state else "OFF", qos=1, retain=True,
                            hostname=MQTT_HOST, port=MQTT_PORT, client_id="")
        return act.to_dict()

    return app


app = create_app()
