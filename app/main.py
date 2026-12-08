import os
import socket
import time
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

APP_VERSION = os.getenv("APP_VERSION", "1.0.0")
DEPLOYED_BY = os.getenv("DEPLOYED_BY", "Salsa-UNDIKNAS")
START_TIME = time.time()

app = FastAPI(title="Campus Room Booking API", version=APP_VERSION)

rooms_db = [
    {"room_code": "LAB-TI-01", "room_name": "Laboratorium Cloud & DevOps",
     "capacity": 40, "status": "AVAILABLE"},
    {"room_code": "LAB-TI-02", "room_name": "Laboratorium Keamanan Siber",
     "capacity": 35, "status": "AVAILABLE"},
    {"room_code": "R-SIDANG-A", "room_name": "Ruang Sidang Tugas Akhir",
     "capacity": 20, "status": "BOOKED"},
    {"room_code": "LAB-AI-03", "room_name": "Laboratorium Kecerdasan Buatan",
     "capacity": 30, "status": "AVAILABLE"},
]
bookings_db = []


class BookingRequest(BaseModel):
    room_code: str
    borrower_name: str
    purpose: str


@app.get("/")
def root():
    return {
        "service": "Campus Room Booking & Availability API",
        "version": APP_VERSION,
        "deployed_by": DEPLOYED_BY,
        "docs_url": "/docs",
        "health_url": "/healthz",
    }


@app.get("/healthz")
def health_check():
    # Simulasi kegagalan untuk pengujian Auto-Rollback pada Tahap 5
    if os.getenv("SIMULATE_BROKEN_RELEASE", "false").lower() == "true":
        raise HTTPException(status_code=503, detail="Simulated critical failure on new release")
    return {
        "status": "healthy",
        "http_code": 200,
        "version": APP_VERSION,
        "deployed_by": DEPLOYED_BY,
        "container_id": socket.gethostname(),
        "uptime_seconds": round(time.time() - START_TIME, 2),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/rooms")
def list_rooms():
    return {"total": len(rooms_db), "rooms": rooms_db}


@app.post("/api/bookings", status_code=201)
def create_booking(req: BookingRequest):
    room = next((r for r in rooms_db if r["room_code"] == req.room_code), None)
    if room is None:
        raise HTTPException(status_code=404, detail="Room not found")
    if room["status"] != "AVAILABLE":
        raise HTTPException(status_code=409, detail="Room is not available")
    booking = {"booking_id": len(bookings_db) + 1, **req.model_dump()}
    bookings_db.append(booking)
    room["status"] = "BOOKED"
    return booking