"""Getting to know the owner, on the You page (2.0.3): the questions and answers, the small card on the JARVIS
screen, and their teams. Keys for the score services are added at the PC only and never sent back."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..container import container
from ..services.about_you import AboutError
from ..services.sports import SportsError
from .deps import current_user

router = APIRouter()


def _about():
    about = container.get("about_you")
    if about is None:
        raise HTTPException(503, "Getting to know you isn't running.")
    return about


def _sports():
    sports = container.get("sports")
    if sports is None:
        raise HTTPException(503, "Scores aren't running.")
    return sports


async def _call(work):
    try:
        return await work
    except (AboutError, SportsError) as exc:
        raise HTTPException(400, str(exc))


class Answer(BaseModel):
    key: str
    text: str = Field(max_length=2000)


class MoreAnswer(BaseModel):
    question: str = Field(max_length=300)
    text: str = Field("", max_length=2000)


class Text(BaseModel):
    text: str = Field("", max_length=2000)


class AboutSettings(BaseModel):
    share_online: Optional[bool] = None
    now_and_then: Optional[bool] = None


class CardAnswer(BaseModel):
    answer: str


class TeamName(BaseModel):
    name: str = Field(max_length=80)


class Alerts(BaseModel):
    level: str


class ServiceKey(BaseModel):
    key: str = Field(max_length=200)


@router.get("/about-you", tags=["about you"])
async def overview(user: Dict[str, Any] = Depends(current_user)):
    return await _about().overview()


@router.get("/about-you/often-open", tags=["about you"])
async def often_open(user: Dict[str, Any] = Depends(current_user)):
    """Apps they really use, as suggestions for "what do you open first?"."""
    return {"apps": await _about().often_open()}


@router.post("/about-you/answers", tags=["about you"])
async def answer(payload: Answer, user: Dict[str, Any] = Depends(current_user)):
    done = await _call(_about().answer(payload.key, payload.text))
    return {**done, "about": await _about().overview()}


@router.post("/about-you/answers/{key}/skip", tags=["about you"])
async def skip(key: str, user: Dict[str, Any] = Depends(current_user)):
    await _call(_about().skip(key))
    return {"about": await _about().overview()}


@router.delete("/about-you/answers/{key}", tags=["about you"])
async def forget(key: str, user: Dict[str, Any] = Depends(current_user)):
    says = await _call(_about().forget(key))
    return {"message": says, "about": await _about().overview()}


@router.delete("/about-you", tags=["about you"])
async def forget_all(user: Dict[str, Any] = Depends(current_user)):
    return {"message": await _call(_about().forget_all()), "about": await _about().overview()}


@router.post("/about-you/more", tags=["about you"])
async def another(user: Dict[str, Any] = Depends(current_user)):
    """A follow-up question (the local model thinks of one, or it comes from a list)."""
    return {"question": await _call(_about().more())}


@router.post("/about-you/more/answer", tags=["about you"])
async def answer_more(payload: MoreAnswer, user: Dict[str, Any] = Depends(current_user)):
    says = await _call(_about().answer_more(payload.question, payload.text))
    return {"message": says, "about": await _about().overview()}


@router.post("/about-you/more/pass", tags=["about you"])
async def pass_more(payload: MoreAnswer, user: Dict[str, Any] = Depends(current_user)):
    await _call(_about().pass_more(payload.question))
    return {"about": await _about().overview()}


@router.patch("/about-you/more/{more_id}", tags=["about you"])
async def change_more(more_id: str, payload: Text, user: Dict[str, Any] = Depends(current_user)):
    await _call(_about().change_more(more_id, payload.text))
    return {"about": await _about().overview()}


@router.put("/about-you/settings", tags=["about you"])
async def configure(payload: AboutSettings, user: Dict[str, Any] = Depends(current_user)):
    await _call(_about().configure(payload.share_online, payload.now_and_then))
    return {"about": await _about().overview()}


@router.post("/about-you/open-now", tags=["about you"])
async def open_now(user: Dict[str, Any] = Depends(current_user)):
    """Open what they open first, now, on the PC (through the tool runner, so permissions apply)."""
    result = await container.get("registry").dispatch("start_my_day", {"brief": False})
    if not result.ok:
        raise HTTPException(400, result.message)
    return {"message": result.message}


@router.get("/about-you/card", tags=["about you"])
async def card(user: Dict[str, Any] = Depends(current_user)):
    return await _about().card()


@router.post("/about-you/card", tags=["about you"])
async def answer_card(payload: CardAnswer, user: Dict[str, Any] = Depends(current_user)):
    await _call(_about().answer_card(payload.answer))
    return {"ok": True}


# -- their teams ---------------------------------------------------------------------------------
@router.get("/sports", tags=["sports"])
async def sports(fresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    return await _sports().overview(fresh)


@router.post("/sports/teams", tags=["sports"])
async def follow(payload: TeamName, user: Dict[str, Any] = Depends(current_user)):
    team = await _call(_sports().follow(payload.name))
    return {"message": f"Following {team.name}.", "sports": await _sports().overview()}


@router.delete("/sports/teams", tags=["sports"])
async def unfollow(key: str, user: Dict[str, Any] = Depends(current_user)):
    team = await _call(_sports().unfollow(key))
    return {"message": f"Not following {team.name} any more.", "sports": await _sports().overview()}


@router.put("/sports/alerts", tags=["sports"])
async def alerts(payload: Alerts, user: Dict[str, Any] = Depends(current_user)):
    await _call(_sports().set_alerts(payload.level))
    return await _sports().overview()


@router.post("/sports/keys/{service}", tags=["sports"])
async def save_key(service: str, payload: ServiceKey, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(403, "A key can only be added at the PC itself (open JARVIS at http://localhost there).")
    if not payload.key.strip():
        raise HTTPException(400, "Paste the key first.")
    await _call(_sports().set_key(service, payload.key))
    await _audit("sports.key_saved", service, request)
    return await _sports().overview()


@router.delete("/sports/keys/{service}", tags=["sports"])
async def remove_key(service: str, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Taking a key away works from anywhere."""
    await _call(_sports().set_key(service, ""))
    await _audit("sports.key_removed", service, request)
    return await _sports().overview()


async def _audit(event: str, service: str, request: Request) -> None:
    audit = container.get("audit")
    if audit is not None:
        await audit.record(event, subject=service, ip=request.client.host if request.client else "")
