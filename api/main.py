import uuid as uuidlib

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session as OrmSession

from api.db import get_session
from api.models import Guideline, MatchLog

app = FastAPI(title="guidelines-catalog")


class GuidelineIn(BaseModel):
    # Reject unknown fields rather than dropping them: an upstream rename should fail
    # the request, not silently store a guideline with no drug codes.
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    procedure_codes: str = Field(min_length=1)
    content: str = Field(min_length=1)


class DeleteBatch(BaseModel):
    uuids: list[uuidlib.UUID]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/guidelines/count")
def count(db: OrmSession = Depends(get_session)):
    n = db.scalar(select(func.count()).select_from(Guideline))
    return {"count": n}


@app.get("/guidelines/uuids")
def uuids(db: OrmSession = Depends(get_session)):
    rows = db.execute(select(Guideline.uuid)).scalars().all()
    archived = db.scalar(
        select(func.count())
        .select_from(Guideline)
        .where(Guideline.is_archived.is_(True))
    )
    return {"uuids": [str(u) for u in rows], "archived": archived}


@app.get("/guidelines/candidates")
def candidates(code: str, db: OrmSession = Depends(get_session)):
    sql = text(
        "SELECT uuid, name, procedure_codes FROM guideline "
        "WHERE is_archived = false "
        "AND ',' || procedure_codes || ',' LIKE '%,' || :code || ',%'"
    )
    rows = db.execute(sql, {"code": code}).all()
    for r in rows:
        db.add(MatchLog(guideline_uuid=r.uuid, code=code))
    db.commit()
    return {
        "candidates": [
            {"uuid": str(r.uuid), "name": r.name, "procedure_codes": r.procedure_codes}
            for r in rows
        ]
    }


@app.get("/guidelines/{uuid}")
def get_guideline(uuid: uuidlib.UUID, db: OrmSession = Depends(get_session)):
    g = db.get(Guideline, uuid)
    if g is None:
        raise HTTPException(status_code=404, detail="no guideline with that uuid")
    return {
        "uuid": str(g.uuid),
        "name": g.name,
        "procedure_codes": g.procedure_codes,
        "content": g.content,
        "is_archived": g.is_archived,
        "created_at": g.created_at,
    }


@app.post("/guidelines/batch", status_code=201)
def create_batch(items: list[GuidelineIn], db: OrmSession = Depends(get_session)):
    created = []
    for item in items:
        g = Guideline(
            uuid=uuidlib.uuid4(),
            name=item.name,
            procedure_codes=item.procedure_codes,
            content=item.content,
        )
        db.add(g)
        created.append(g.uuid)
    db.commit()
    return {"created": len(created), "uuids": [str(u) for u in created]}


@app.delete("/guidelines/batch")
def delete_batch(body: DeleteBatch, db: OrmSession = Depends(get_session)):
    if not body.uuids:
        return {"deleted": 0}
    n = (
        db.query(Guideline)
        .filter(Guideline.uuid.in_(body.uuids))
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"deleted": n}
