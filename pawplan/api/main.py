from pawplan.tools.search_limits import MAX_RESULTS
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from typing import Any, Literal

from pydantic import BaseModel, Field

from pawplan.agent.catalog import CatalogPosition
from pawplan.agent.loop import run_agent
from pawplan.database.db import db_stats, init_database
from pawplan.database.locations import get_location, search_locations
from pawplan.database.landmarks import distance_reference
from pawplan.database.membership import mall_restaurants
from pawplan.database import pet_health as pet_health_db
from pawplan.tools.directions import Directions, destination_for
from pawplan.tools.nearby import find_nearby
from pawplan.tools.explore import chat_places, explore_browse, explore_catalog, explore_map_points, focused_points
from pawplan.tools.search_knowledge import search_knowledge
from pawplan.tools.search_parks import search_parks
from pawplan.tools.search_places import search_places
from pawplan.tools.search_restaurants import search_restaurants

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_database()
    yield


app = FastAPI(title="PawPlan HK API", version="0.3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_static_dir = ROOT / "static"
if _static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")


class NearbyContext(BaseModel):
    center_id: str = Field(min_length=1, max_length=200)
    radius_km: float = Field(gt=0, le=100)
    query: str = Field(default='', max_length=4000)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = ""
    position: CatalogPosition | None = None
    nearby: NearbyContext | None = None


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list)
    selected_place_id: str | None = Field(default=None, min_length=1, max_length=200)


class ChatResponse(BaseModel):
    reply: str
    mode: str
    tool_trace: list
    places: list[dict] = Field(default_factory=list)
    directions: Directions | None = None
    nearby: dict | None = None
    selected_place_id: str | None = None


class SearchRequest(BaseModel):
    district: str
    cuisine: str | None = None
    limit: int = Field(default=MAX_RESULTS, ge=1, le=MAX_RESULTS)


class KnowledgeRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    limit: int = Field(default=3, ge=1, le=5)


class ParkSearchRequest(BaseModel):
    district: str
    park_type: str | None = None
    require_dog_latrine: bool = False
    limit: int = Field(default=MAX_RESULTS, ge=1, le=MAX_RESULTS)


class PlaceSearchRequest(BaseModel):
    district: str
    place_type: str | None = None
    limit: int = Field(default=5, ge=1, le=5)


@app.get("/api/health")
def health():
    stats = db_stats()
    geo = None
    try:
        from pawplan.ingestion.geocode import coverage_report

        geo = coverage_report()
    except Exception:
        geo = None
    return {
        "status": "ok",
        "scope": (
            "midterm: knowledge Q&A + domain filter + "
            "place search (parks / FEHD dog-permitted / GoPaw malls·vets·groomers) + "
            "optional cuisine filter. Unconfirmed cuisine is not recommended; "
            "the agent asks whether to search dog-permitted restaurants instead."
        ),
        "deepseek_configured": bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()),
        "database": stats,
        "geocode": geo,
        "capabilities": {
            "knowledge_qa": True,
            "domain_filter": True,
            "park_search": True,
            "restaurant_permission_search": True,
            "mall_vet_groomer_search": True,
            "cuisine_filter": True,
            "cuisine_recommendation": False,
            "pet_health_dashboard": True,
            "pet_memory_library": True,
            "pet_health_observe_basic": True,
        },
    }


@app.post("/api/chat", response_model=ChatResponse)
def chat(body: ChatRequest):
    history = [item.model_dump(exclude_none=True) for item in body.history]
    selected_id = body.selected_place_id
    if selected_id is not None:
        selected = get_location(selected_id)
        if selected is None:
            raise HTTPException(404, 'selected_place_not_found')
        selected_id = selected['place_id']
    result = run_agent(body.message.strip(), history=history, selected_place_id=selected_id)
    return ChatResponse(
        reply=result["reply"],
        mode=result["mode"],
        tool_trace=result.get("tool_trace") or [],
        places=chat_places(result),
        directions=result.get("directions"),
        nearby=result.get("nearby"),
        selected_place_id=result.get("selected_place_id", selected_id),
    )


@app.post("/api/knowledge")
def knowledge(body: KnowledgeRequest):
    return search_knowledge(body.query, body.limit)


@app.post("/api/parks")
def parks(body: ParkSearchRequest):
    return search_parks(
        body.district,
        body.park_type,
        body.require_dog_latrine,
        body.limit,
    )


@app.post("/api/places")
def places(body: PlaceSearchRequest):
    return search_places(body.district, body.place_type, body.limit)


@app.post("/api/search")
def search(body: SearchRequest):
    return search_restaurants(body.district, body.limit, cuisine=body.cuisine)


@app.get("/api/locations")
def api_locations(q: str = '', category: str | None = None, district: str | None = None,
                  limit: int = 20, offset: int = 0, bbox: str | None = None,
                  center_id: str | None = None, radius_km: float | None = None, semantic: bool = False):
    if not 1 <= limit <= 800 or offset < 0:
        raise HTTPException(422, 'limit must be 1..800 and offset non-negative')
    bounds = None
    if bbox:
        import math
        try:
            bounds = tuple(float(v) for v in bbox.split(','))
            if len(bounds) != 4 or not all(math.isfinite(v) for v in bounds):
                raise ValueError
            south, west, north, east = bounds
            if not (-90 <= south <= north <= 90 and -180 <= west <= east <= 180):
                raise ValueError
        except ValueError:
            raise HTTPException(422, 'bbox must be south,west,north,east')
    options = {}
    if center_id is not None:
        center = get_location(center_id)
        if not center:
            raise HTTPException(404, 'place_not_found')
        reference = distance_reference(center)
        if reference is None:
            raise HTTPException(422, 'missing_center_coordinates')
        options.update(origin=(reference['latitude'], reference['longitude']), exclude_id=center['place_id'])
        if radius_km is None:
            radius_km = 3
    result = search_locations(q, category, district, limit, offset, bounds,
                              radius_km=radius_km, semantic=semantic, **options)
    if result.get('error'):
        raise HTTPException(422, result['error'])
    return result


@app.get("/api/locations/{place_id}/restaurants")
def api_mall_restaurants(place_id: str):
    result = mall_restaurants(place_id)
    if result['status'] == 'invalid_mall':
        raise HTTPException(404, 'mall_not_found')
    return result


@app.get("/api/locations/{place_id}")
def api_location(place_id: str):
    place = get_location(place_id)
    if place is None:
        raise HTTPException(404, 'place_not_found')
    return place


@app.get("/api/locations/{place_id}/nearby")
def api_nearby(place_id: str, category: str | None = None, radius_km: float = 3,
               limit: int = 8, q: str = '', district: str | None = None):
    result = find_nearby(place_id, category, radius_km, limit, q, district)
    if result.get('error'):
        raise HTTPException(404 if result['error'] == 'place_not_found' else 422, result['error'])
    return result


@app.get("/api/locations/{place_id}/directions", response_model=Directions)
def api_directions(place_id: str):
    return destination_for(api_location(place_id))


@app.get("/api/explore/catalog")
def api_explore_catalog():
    return explore_catalog()


@app.get("/api/explore/browse")
def api_explore_browse(
    category: str,
    district: str | None = None,
    limit: int = 24,
    offset: int = 0,
):
    return explore_browse(category, district=district, limit=limit, offset=offset)


@app.get("/api/explore/map")
def api_explore_map(
    category: str = "all",
    district: str | None = None,
    limit: int | None = None,
    q: str | None = None,
    compact: bool = False,
    ids: str | None = None,
    center_id: str | None = None,
):
    if center_id is not None and ids is None:
        raise HTTPException(422, 'missing_place_ids')
    if ids is not None:
        requested = [pid.strip() for pid in ids.split(',')]
        if len(requested) > 80 or any(not pid or len(pid) > 200 for pid in requested):
            raise HTTPException(422, 'invalid_place_ids')
        result = focused_points(requested, center_id)
        if result.get('error'):
            raise HTTPException(404 if result['error'] == 'place_not_found' else 422, result['error'])
        return result
    result = explore_map_points(category, district=district, limit=limit, q=q)
    if compact:
        # The full directory needs only the fields displayed in the map and detail sheet.
        fields = ('place_id', 'name_zh', 'name_en', 'category', 'place_type', 'district',
                  'phone', 'phone_source_url', 'branch_url',
                  'address', 'map_latitude', 'map_longitude', 'precision', 'building',
                  'coordinate_source', 'source_url', 'source_detail_url', 'source_note', 'evidence_tier')
        result.pop('places')
        result['points'] = [{k: p[k] for k in fields if k in p} for p in result['points']]
    return result


@app.get("/")
def index():
    return FileResponse(
        ROOT / "main_page.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@app.get("/explore")
def explore_page():
    return FileResponse(
        ROOT / "explore.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@app.get("/health-dashboard")
def health_dashboard_page():
    return FileResponse(
        ROOT / "health.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


# ---- Pet health profile / memory library (after-midterm Module 2 + basic 3) ----


class PetUpsertRequest(BaseModel):
    pet_id: str | None = None
    name: str = Field(..., min_length=1, max_length=80)
    species: str = "dog"
    breed: str | None = None
    sex: str | None = None
    birth_date: str | None = None
    age_years: float | None = None
    neutered: bool = False
    avatar_url: str | None = None
    notes: str | None = None
    is_example: bool = False


class DailyRecordRequest(BaseModel):
    pet_id: str
    record_date: str | None = None
    weight_kg: float | None = None
    food_g: float | None = None
    food_note: str | None = None
    exercise_min: float | None = None
    exercise_note: str | None = None
    notes: str | None = None


class MemoryRequest(BaseModel):
    pet_id: str
    memory_type: str = "note"
    title: str | None = None
    body: str | None = None
    image_path: str | None = None
    event_date: str | None = None
    tags: list[str] | str | None = None


class ObserveRequest(BaseModel):
    pet_id: str
    question: str = Field(..., min_length=1, max_length=2000)
    image_path: str | None = None


@app.get("/api/pets")
def api_list_pets():
    return {"pets": pet_health_db.list_pets()}


@app.get("/api/pets/{pet_id}/dashboard")
def api_pet_dashboard(pet_id: str):
    try:
        return pet_health_db.dashboard_for_pet(pet_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/pets")
def api_upsert_pet(body: PetUpsertRequest):
    return pet_health_db.upsert_pet(body.model_dump())


@app.post("/api/pets/records")
def api_upsert_record(body: DailyRecordRequest):
    try:
        return pet_health_db.upsert_daily_record(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/pets/{pet_id}/memories")
def api_list_memories(pet_id: str, limit: int = 50):
    return {"memories": pet_health_db.list_memories(pet_id, limit=limit)}


@app.post("/api/pets/memories")
def api_add_memory(body: MemoryRequest):
    try:
        return pet_health_db.add_memory(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/pets/observe")
async def api_observe(
    pet_id: str = Form(...),
    question: str = Form(...),
    image: UploadFile | None = File(None),
):
    image_path = None
    if image is not None and image.filename:
        data = await image.read()
        if len(data) > 8 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="image too large (max 8MB)")
        image_path = pet_health_db.save_upload(image.filename, data)
    try:
        return pet_health_db.observe_health(pet_id, question, image_path=image_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/pets/observe/json")
def api_observe_json(body: ObserveRequest):
    try:
        return pet_health_db.observe_health(
            body.pet_id, body.question, image_path=body.image_path
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/pets/uploads/{filename}")
def api_pet_upload(filename: str):
    safe = Path(filename).name
    path = pet_health_db.UPLOAD_DIR / safe
    if not path.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(path)


if __name__ == "__main__":
    import uvicorn # Listen from HTTP requests, and handle them to FastAPI.

    uvicorn.run("pawplan.api.main:app", host="127.0.0.1", port=8000, reload=True)
