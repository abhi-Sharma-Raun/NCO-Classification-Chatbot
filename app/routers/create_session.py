from fastapi import APIRouter, status, HTTPException, Depends
import uuid
from .. import models, schemas, utils
from ..database import get_db
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select


router = APIRouter(
    tags = ["Create and validate Session"]
)

@router.post("/create-new-session", status_code=status.HTTP_201_CREATED, response_model=schemas.Session)
async def create_session(db: AsyncSession=Depends(get_db)):
    
    thread_id=uuid.uuid4()
    new_session=models.ChatSession(
        thread_id=thread_id,
        is_active=True
    )     
    try:
        db.add(new_session)
        await db.commit()
        await db.refresh(new_session)
    except Exception as e:
        await db.rollback()
        print("database connection problem:", e)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())
   
    response={"session_id": str(new_session.session_id), "thread_id": str(new_session.thread_id)}
    return response


@router.post("/validate-SessionId-ThreadId", status_code=status.HTTP_200_OK)
async def validate_session_id_thread_id(session_id: str, thread_id: str, db: AsyncSession=Depends(get_db)):
    
    uuid_session_id = utils.parse_uuid(session_id)
    uuid_thread_id = utils.parse_uuid(thread_id)

    if uuid_session_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_SESSION_ID_ERROR.model_dump())
    if uuid_thread_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_THREAD_ID_ERROR.model_dump())
    
    try:
        stmt = select(models.ChatSession).where(models.ChatSession.session_id == uuid_session_id)
        result = await db.execute(stmt)
        session = result.scalar_one_or_none()
    except Exception as e:
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=schemas.INVALID_SESSION_ID_ERROR.model_dump())
    if session.thread_id != uuid_thread_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_THREAD_ID_ERROR.model_dump())
    return {"message": "VALID_SESSION"}  