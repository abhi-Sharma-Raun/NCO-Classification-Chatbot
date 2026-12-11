from fastapi import APIRouter, status, HTTPException, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime
from zoneinfo import ZoneInfo
import traceback
from ..src import graph
from .. import models, schemas, utils, auth
from ..src.utils import generate_initial_state
from ..database import get_db



router=APIRouter(
    tags=["Start the chat"]
)


@router.put("/start", status_code=status.HTTP_200_OK, response_model=schemas.ChatResponse)
async def start_chat(input_details: schemas.Chat_input_schema, db: AsyncSession=Depends(get_db), session_id: str = Depends(auth.get_session_id)):
    
    session_id=session_id
    thread_id=input_details.thread_id
    user_msg=input_details.user_message
    
    uuid_session_id = utils.parse_uuid(session_id)
    uuid_thread_id = utils.parse_uuid(thread_id)
    
    if uuid_session_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_SESSION_ID_ERROR.model_dump())
    if uuid_thread_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_THREAD_ID_ERROR.model_dump())
    
    try:
        stmt_read = select(models.ChatSession).where(models.ChatSession.session_id == uuid_session_id).with_for_update()
        read_session_exe = await db.execute(stmt_read)
        read_session = read_session_exe.scalar_one_or_none()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())

    if not read_session:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=schemas.INVALID_SESSION_ID_ERROR.model_dump())
    if read_session.thread_id!=uuid_thread_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=schemas.INVALID_THREAD_ID_ERROR.model_dump())
    if not read_session.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=schemas.CLOSED_THREAD_ERROR.model_dump())
    
    read_session.thread_last_used_at=datetime.now(ZoneInfo("UTC"))
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())
    

    config={"configurable": {"thread_id": thread_id}}   
    try:
        checkpoints = await graph.checkpointer.aget_tuple(config)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.CHECKPOINTER_DATABASE_ERROR.model_dump(),)
    if checkpoints is not None:                  # If the thread already exists in checkpoints means it has been used before so that thread can't be used for start invoke in graph
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=schemas.START_THREAD_EXISTS_ERROR.model_dump())
    
    try:
        initial_state = generate_initial_state(user_msg)
        result = await utils.invoke_graph(initial_state, config)      
    except Exception as e:
        if isinstance(e, schemas.AppError):
            if e.status_code in (429, 503):
                raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=schemas.TOKEN_EXCEEDED_ERROR.model_dump())
            elif e.status_code==500:
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.CHECKPOINTER_DATABASE_ERROR.model_dump())
        else:
            traceback.print_exc()
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.GRAPH_EXECUTION_ERROR.model_dump())     
        
    final_result=None  
    curr_status = None 
    if "__interrupt__" in result:
        final_result=result['__interrupt__'][0].value
        curr_status="MORE_INFO"
    else:   # when MATCH_FOUND   
        try:    
            stmt_update = select(models.ChatSession).where(models.ChatSession.session_id == uuid_session_id).with_for_update()
            result_update = await db.execute(stmt_update)
            update_session = result_update.scalar_one_or_none()
        except Exception as e:
            print(e)
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())
        
        if update_session is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=schemas.INVALID_SESSION_ID_ERROR.model_dump())
        if not update_session.is_active:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=schemas.CLOSED_THREAD_ERROR.model_dump())

        final_result=result['messages'][-1].content
        curr_status="MATCH_FOUND"
        
        update_session.is_active=False
        update_session.thread_closed_at=datetime.now(ZoneInfo("UTC"))
        try:
            await db.commit()
        except Exception as e:
            print(e)
            await db.rollback()
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.USER_DATABASE_ERROR.model_dump())
        
        try:
            checkpoints = await graph.checkpointer.aget_tuple(config)
            if checkpoints is not None:    # If the thread exists then only delete it
                await graph.checkpointer.adelete_thread(thread_id)        
               
        except Exception as e:
            print(e)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=schemas.CHECKPOINTER_DATABASE_ERROR.model_dump())
    return {"result": final_result, "status": curr_status}