from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import assistant, auth
from .errors import UserError
from .web import page

private = APIRouter(dependencies=[Depends(auth.current_user)])


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=10_000)


class Question(BaseModel):
    question: str = Field(max_length=2000)
    history: list[Message] = Field(default=[], max_length=40)


@private.get("/asystent", response_class=HTMLResponse)
def assistant_page(request: Request, user=Depends(auth.current_user)):
    return page(
        request, "assistant.html", user=user, ready=assistant.ready(), max_question=assistant.MAX_QUESTION,
        max_history=assistant.MAX_HISTORY,
    )


@private.post("/asystent/pytanie")
def ask(data: Question, user=Depends(auth.current_user)):
    try:
        return {"answer": assistant.answer(user, data.question, [m.model_dump() for m in data.history])}
    except UserError as error:
        return JSONResponse({"error": str(error)}, status_code=400)
